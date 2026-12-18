"""Session-local bridge between Streamlit callbacks and the compiled workflow."""

from collections.abc import Callable
from os import environ
from threading import RLock
from time import monotonic
from uuid import UUID, uuid4, uuid5

from ghost.agents.employees import select_employee
from ghost.auth import AuthSession

from ghost.core.budget import RequestBudget
from ghost.core.executor import ExecutionPolicy
from ghost.core.llm_client import GeminiClient, ProviderAttempt
from ghost.core.models import (
    ApprovalDecision, ApprovalStatus,
    DocumentArtifact, ExcelArtifact, ExecutionEvent, ExecutionPlan, TaskStatus, UserObjective,
)
from ghost.core.planner import TaskPlanner
from ghost.core.tavily_client import TavilySearchClient
from ghost.core.workflow import GhostWorkflow, WorkflowResult
from ghost.memory.recent import FileInfo, HistoryItem
from ghost.memory.storage import PRIVATE_MAX_BYTES, transfer
from ghost.memory.history import Claim, HistoryWriter
from ghost.tools.artifacts import read_verified
from ghost.tools.builtin import build_registry
from ghost.tools.registry import ApprovalChallenge
from scripts.demo_executor import calculator_plan


OBJECTIVE_LIMIT = UserObjective.model_json_schema()["properties"]["text"]["maxLength"]


class DashboardSession:
    """Keep local checks, assignment requests and provider allowances session-local."""

    @staticmethod
    def new_budgets() -> tuple[RequestBudget, RequestBudget]:
        return RequestBudget(4), RequestBudget(2)

    def __init__(self, auth: AuthSession,
                 budgets: tuple[RequestBudget, RequestBudget] | None = None, *,
                 writer: HistoryWriter | None = None,
                 request_refs: tuple[str, ...] = ()) -> None:
        self.history: tuple[HistoryItem, ...] | None = None
        self.history_error = False
        self._writer = writer
        self._claim: Claim | None = None
        self._auth = auth
        self._actor = auth.verify()
        if self._actor is None:
            raise PermissionError("Sign in required.")
        self._gemini, self._tavily = budgets or self.new_budgets()
        self._client = GeminiClient(outbound_budget=self._gemini)
        self.configured = self._client.is_configured()
        self.duration = 0.0
        self._decision: tuple[ApprovalChallenge, ApprovalDecision] | None = None
        self._search = TavilySearchClient(outbound_budget=self._tavily)
        self.registry = build_registry(
            self._client, search=self._search, excel=True, documents=True, reviewer=self._review,
        )
        self._workflow = GhostWorkflow(
            self.registry, planner=TaskPlanner(self._client, retry_temporary=True),
            policy=ExecutionPolicy(max_api_requests=self._gemini.remaining + self._tavily.remaining),
        )
        self.submitted = False
        self.assignment: WorkflowResult | None = None
        self.issue: str | None = None
        self._lock = RLock()
        self.storage_enabled = environ.get("GHOST_STORAGE_ENABLED") == "1"
        self.recorded_id: UUID | None = None
        self.saved: set[UUID] = set()
        self.save_attempts: dict[UUID, int] = {}
        self._transfers_left = 20
        self._request_id = uuid4()
        self.started = False
        self.result: WorkflowResult | None = None
        self._bind_request(request_refs)

    def _bind_request(self, refs: tuple[str, ...] = ()) -> None:
        """A browser nonce identifies a request. Only verified auth determines its owner."""
        self.request_ref: str | None = str(uuid4())
        if refs:
            try:
                raw, = refs
                nonce = UUID(raw)
                if nonce.version != 4 or str(nonce) != raw:
                    raise ValueError
                self.request_ref = raw
            except ValueError:
                self.request_ref = None
        self.submission_id = uuid5(self._actor, self.request_ref or str(uuid4()))
        if not refs:
            return
        # A negative lookup is advisory. Only a fresh INSERT can authorize dispatch.
        claimed = (self._auth.assignment_exists(self._actor, self.submission_id)
                   if self.request_ref else None)
        if claimed is not False:
            self.submitted = True
            self.issue = (
                "Already submitted. Check Assignment history for the recorded outcome. "
                if claimed else "Could not verify this request. Execution is blocked. "
            ) + "No work or approvals were restored. Choose New assignment only for separate work."

    @property
    def history_enabled(self) -> bool:
        return self._writer is not None

    def belongs_to(self, auth: AuthSession, owner: UUID | None) -> bool:
        return (owner is not None and auth is self._auth and owner == self._actor and all(
            not result or not result.state or result.state.objective.user_id == owner
            for result in (self.assignment, self.result)
        ))

    def _authorised(self) -> bool:
        return self._actor is not None and self.belongs_to(self._auth, self._auth.verify())

    def refresh_history(self) -> None:
        with self._lock:
            self.history = None
            rows = self._auth.recent_history() if self._actor else None
            self.history_error = rows is None or any(
                row.assignment.owner_id != self._actor for row in rows
            )
            if not self.history_error:
                self.history = rows

    def clear(self) -> None:
        """Invalidate retained button and download callbacks and release private state."""
        with self._lock:
            self._auth.invalidate()
            self._actor = self.history = None
            self.history_error = False
            self._claim = self._writer = self.recorded_id = None
            self.storage_enabled = False
            self.saved.clear()
            self.save_attempts.clear()
            self.assignment = self.result = self.issue = self._decision = None
            self._workflow = self.registry = None
            self._client.close()

    def run_local_check(self) -> None:
        """Consume the request before dispatch, including on interruption or failure."""
        with self._lock:
            if self.started or not self._authorised():
                return
            self.started = True

        local = GhostWorkflow(build_registry(), policy=ExecutionPolicy(max_api_requests=0))
        self.result = local.run(
            UserObjective(text="Calculate the sum of 12500 and 18750, then double it.",
                          user_id=self._actor),
            plan=calculator_plan(), employee_id="auto", execution_id=self._request_id,
        )

    @property
    def can_reset(self) -> bool:
        return self.submitted and (
            self.issue is not None
            or (self.assignment is not None and self.assignment.status != "awaiting_approval")
        )

    def new_assignment(self, request_id: UUID) -> None:
        """Only an explicit new assignment can rearm a consumed callback."""
        with self._lock:
            if request_id == self.submission_id and self.can_reset and self._authorised():
                self._claim = self.recorded_id = None
                self.saved.clear()
                self.save_attempts.clear()
                self._bind_request()
                self.assignment = self.issue = None
                self.duration = 0.0
                self.submitted = False

    def submit(
        self, request_id: UUID, text: str, selection: str, *,
        on_plan: Callable[[ExecutionPlan], None] | None = None,
        on_event: Callable[[ExecutionEvent], None] | None = None,
    ) -> None:
        with self._lock:
            if request_id != self.submission_id or self.submitted or not self._authorised():
                return
            try:
                objective = UserObjective(text=text, user_id=self._actor)
                profile = select_employee(objective.text, selection)
            except (ValueError, TypeError):
                self.issue = (
                    f"Choose a listed employee and enter 1–{OBJECTIVE_LIMIT:,} characters "
                    "without credentials."
                )
                return
            if not self.configured or not self.registry.catalogue(employee_id=profile.id):
                self.issue = "This employee is unavailable. Check local provider configuration."
                return
            if not self._gemini.remaining:
                self.issue = "The session request limit has been reached."
                return
            self.issue = None
            self.submitted = True
            if not self._auth.claim_assignment(self._actor, request_id, profile.id):
                self.issue = (
                    "Could not confirm a new assignment record. Execution was blocked. "
                    "Check your connection and existing submissions before starting new work."
                )
                return

            self._claim = Claim(self._actor, request_id, profile.id)

        start = monotonic()
        try:
            self.assignment = self._workflow.run(
                objective, employee_id=profile.id, execution_id=request_id,
                on_plan=on_plan, on_event=on_event,
            )
        except Exception:
            # Provider exceptions may contain private input or HTTP details.
            self.issue = (
                "Execution interrupted. Some work may have completed. Check Assignment history "
                "and any affected files before starting separate work. No automatic retry."
            )
        finally:
            self.duration += monotonic() - start
            self._client.close()
        self._record_terminal()

    def _record_terminal(self) -> None:
        run = self.assignment
        if not self._writer or not run or run.status == "awaiting_approval":
            return
        if not self._claim or not self._writer.record(self._auth, self._claim, run, self.duration):
            self.issue = "Execution history could not be confirmed. Do not rerun work to save it."
        else:
            self.recorded_id = run.execution_id

    @property
    def providers(self):
        status = self._client.last_error
        if not status and self._client.last_stats:
            status = "success"
        return (("Gemini", self._gemini, status),
                ("Tavily", self._tavily, self._search.last_status))

    @property
    def gemini_attempts(self) -> tuple[ProviderAttempt, ...]:
        return tuple(self._client.attempt_log)

    @property
    def tokens(self) -> dict[str, int]:
        return self._client.reported_tokens.copy()

    def pending(self) -> ApprovalChallenge | None:
        result = self.assignment
        if (self.issue or not self.submitted or not result or result.status != "awaiting_approval"
                or result.execution_id != self.submission_id or not result.state
                or result.state.execution_id != self.submission_id
                or result.state.approval_status != ApprovalStatus.PENDING):
            return None
        request = result.state.approval_request
        proposal = self.registry.pending_review(request.id) if request else None
        if proposal:
            call = proposal.invocation
            if (call.execution_id == self.submission_id and call.id == request.invocation_id
                    and call.input_ref == request.content_ref and call.tool == request.action
                    and str(call.task_id) == request.target):
                return proposal
        return None

    def _review(self, proposal: ApprovalChallenge) -> ApprovalDecision | None:
        pending, self._decision = self._decision, None
        return pending[1] if pending and pending[0] == proposal else None

    def decide(self, execution_id: UUID, request_id: UUID, approve: bool) -> None:
        """Consume one button decision during this exact graph continuation."""
        with self._lock:
            if not self._authorised():
                return
            proposal = self.pending()
            if (not proposal or type(approve) is not bool or execution_id != self.submission_id
                    or proposal.invocation.id != request_id):
                return
            if approve and self.registry.lookup(proposal.invocation.tool).side_effect == "external_write":
                return  # No external write preview or authorisation in this dashboard.
            self._decision = (proposal, ApprovalDecision(
                request_id=request_id, decided_by=self._actor,
                decision=ApprovalStatus.APPROVED if approve else ApprovalStatus.DENIED,
            ))
            start = monotonic()
            # Retire the button before entering the graph, even on a Streamlit interruption.
            self.issue = (
                "Decision outcome unconfirmed. Check affected work. "
                "This approval cannot be replayed."
            )
            try:
                self.assignment = self._workflow.resume(execution_id, request_id)
                self.issue = None
            except Exception:
                pass  # Keep the safe warning. Never redispatch an uncertain decision.
            finally:
                self._decision = None
                self.duration += monotonic() - start
                self._client.close()
            self._record_terminal()

    def download(self, execution_id: UUID, artifact_id: UUID) -> bytes:
        """Resolve opaque IDs against this session only, including deferred clicks."""
        with self._lock:
            result = self.assignment
            if (not self._authorised() or not self.submitted or execution_id != self.submission_id
                    or not result or result.execution_id != execution_id
                    or not result.state or result.state.execution_id != execution_id
                    or not result.summary or not result.state.plan):
                raise ValueError("Download unavailable.")
            state = result.state
            item = next((a for a in state.artifacts if a.id == artifact_id), None)
            if not isinstance(item, (DocumentArtifact, ExcelArtifact)):
                raise ValueError("Download unavailable.")
            task = next((t for t in state.plan.tasks if t.id == item.task_id), None)
            outcome = result.summary.results.get(item.task_id)
            tool = {"xlsx": "excel", "docx": "word", "pdf": "pdf"}.get(item.file_type)
            if (not task or task.status != TaskStatus.COMPLETED or task.capability != tool
                    or not outcome or outcome.output != item or not outcome.result.success
                    or outcome.invocation.execution_id != execution_id
                    or outcome.invocation.task_id != task.id or outcome.invocation.tool != tool
                    or outcome.result.invocation_id != outcome.invocation.id
                    or item.verification != "passed" or not any(
                        v.passed and v.task_id == task.id and v.invocation_id == outcome.invocation.id
                        and outcome.result.output_ref in v.evidence_refs
                        for v in state.verifications)):
                raise ValueError("Download unavailable.")
            try:
                return read_verified(item)
            except (OSError, ValueError):
                raise ValueError("Download unavailable.") from None

    @property
    def transfers_remaining(self) -> int:
        return self._transfers_left

    def save_copy(self, execution: UUID, artifact: UUID) -> None:
        """Explicit upload only after the restricted writer confirmed this execution."""
        with self._lock:
            attempts = self.save_attempts.get(artifact, 0)
            if (not self.storage_enabled or not self._actor or self.recorded_id != execution
                    or artifact in self.saved or attempts >= 2 or not self._transfers_left):
                return
            try:
                content = self.download(execution, artifact)
            except ValueError:
                return
            item = next(a for a in self.assignment.state.artifacts if a.id == artifact)
            if item.size_bytes > PRIVATE_MAX_BYTES:
                return
            row = FileInfo(owner_id=self._actor, execution_id=execution, artifact_id=item.id,
                           task_id=item.task_id, sha256=item.sha256, file_type=item.file_type,
                           size_bytes=item.size_bytes, verification=item.verification)
            self.save_attempts[artifact] = attempts + 1
            self._transfers_left -= 1
            if transfer(self._auth, row, upload=content, retry=bool(attempts)) is not None:
                self.saved.add(artifact)

    def retrieve(self, row: FileInfo) -> bytes | None:
        with self._lock:
            if (not self.storage_enabled or not self._transfers_left or not self._actor
                    or row.size_bytes > PRIVATE_MAX_BYTES
                    or row.owner_id != self._actor or not any(
                        item.assignment.execution_id == row.execution_id and row in item.files
                        for item in self.history or ())):
                return None
            self._transfers_left -= 1
            return transfer(self._auth, row)
