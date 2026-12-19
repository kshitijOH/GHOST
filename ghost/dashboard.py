"""Session-local bridge between Streamlit callbacks and the compiled workflow."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from os import environ
from threading import RLock
from time import monotonic
from uuid import UUID, uuid4, uuid5

from ghost.agents.employees import employee, select_employee
from ghost.auth import AuthSession

from ghost.core.budget import LimitReached, RequestBudget
from ghost.hosting import hosted
from ghost.memory.quota import DailyLimitReached, DailyUsage, daily_usage, reserve
from ghost.core.executor import ExecutionPolicy
from ghost.core.llm_client import GeminiClient, ProviderAttempt
from ghost.core.models import (
    ApprovalDecision, ApprovalStatus,
    DocumentArtifact, ExcelArtifact, ExecutionEvent, ExecutionPlan, Task, TaskStatus, UserObjective,
)
from ghost.core.planner import TaskPlanner
from ghost.core.tavily_client import TavilySearchClient
from ghost.core.workflow import GhostWorkflow, WorkflowResult
from ghost.integrations.google_approval import SCHEMAS, GoogleReviews, Preview
from ghost.integrations.google_actions import GmailSend, SheetExport
from ghost.integrations.google_gmail import GMAIL, Gmail
from ghost.integrations.google_sheets import SHEETS, Sheets
from ghost.integrations.google_oauth import GoogleSession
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
        self._daily: DailyUsage | None = None
        self.limit_notice = ""
        self._auth = auth
        self._actor = auth.verify()
        if self._actor is None:
            raise PermissionError("Sign in required.")
        self.google = GoogleSession(auth, self._actor)
        if hosted():
            self._gemini = RequestBudget(4, reserve=lambda: self._reserve("gemini"))
            self._tavily = RequestBudget(2, reserve=lambda: self._reserve("tavily"))
        else:
            self._gemini, self._tavily = budgets or self.new_budgets()
        self._client = GeminiClient(outbound_budget=self._gemini)
        self.configured = self._client.is_configured()
        self.duration = 0.0
        self._decision: tuple[ApprovalChallenge, ApprovalDecision, UUID | None] | None = None
        self._reviews: GoogleReviews | None = None
        self.review_notice = ""
        self._search = TavilySearchClient(outbound_budget=self._tavily)
        self.registry = build_registry(
            self._client, search=self._search, excel=True, documents=True, reviewer=self._review,
        )
        self.gmail = Gmail(self.google)
        self.registry.register(GMAIL, self.gmail.send, enabled=self.gmail.available)
        self.sheets = Sheets(self.google)
        self.registry.register(SHEETS, self.sheets.export, enabled=self.sheets.available)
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

    def daily_snapshot(self, *, refresh: bool = False) -> DailyUsage | None:
        if not hosted() or not self._actor or not self._auth.active_for(self._actor):
            self._daily = None
            return None
        if refresh or not self._daily or self._daily.day != datetime.now(UTC).date():
            self._daily = daily_usage(self._actor)
        return self._daily

    def _reserve(self, provider: str) -> None:
        claim = self._claim
        if (not claim or claim.owner != self._actor or claim.execution != self.submission_id
                or not self._auth.active_for(claim.owner)):
            self.limit_notice = "Reservation blocked. Check your sign-in and assignment."
            raise LimitReached("No authenticated execution.")
        self._daily = None
        try:
            reserve(claim, provider)
        except DailyLimitReached:
            snapshot = self.daily_snapshot(refresh=True)
            scope = snapshot.exhausted(provider) if snapshot else None
            label = f"{scope} " if scope else ""
            self.limit_notice = f"{provider.title()} daily {label}quota exhausted."
            raise
        except LimitReached:
            self.limit_notice = (
                f"{provider.title()} reservation failed. Database confirmation unavailable. "
                "The provider request was blocked."
            )
            raise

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
            self.google.clear()
            self._reviews = None
            self.review_notice = ""
            self._daily = None
            self.limit_notice = ""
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
                self._claim = self.recorded_id = self._reviews = None
                self.review_notice = self.limit_notice = ""
                self.saved.clear()
                self.save_attempts.clear()
                self._bind_request()
                self.assignment = self.issue = None
                self.duration = 0.0
                self.submitted = False

    def submit_email(self, request_id: UUID, to: str, subject: str, body: str,
                     artifact_id: UUID | None = None) -> None:
        try:
            action = GmailSend(to=to, subject=subject, body=body, artifact_id=artifact_id)
            args = action.model_dump(mode="json", exclude_none=True)
            args["to"] = ",".join(action.to)
            task = Task(description="Send reviewed plain-text email via Gmail",
                        capability=GMAIL.name, arguments=args, requires_approval=True,
                        expected_output="Gmail acceptance", completion_criteria="Message ID returned")
        except ValueError:
            self.issue = "Check recipient addresses, subject and plain-text body."
            return
        self.submit(request_id, task.description, "executive_assistant", google_task=task)

    def submit_sheet(self, request_id: UUID, title: str, tab: str, rows: str,
                     destination: str | None = None) -> None:
        try:
            action = SheetExport(new_title=None if destination else title,
                                 spreadsheet_id=destination, tab=tab, rows=rows)
            if destination and destination not in self.sheets.destinations():
                raise ValueError
            args = action.model_dump(exclude_none=True)
            args["rows"] = json.dumps(action.rows, ensure_ascii=False, separators=(",", ":"))
            task = Task(description="Export reviewed table to Google Sheets",
                        capability=SHEETS.name, arguments=args, requires_approval=True,
                        expected_output="Verified spreadsheet", completion_criteria="Cells match")
        except (ValueError, RecursionError):
            self.issue = "Check the file, tab and rectangular JSON table."
            return
        self.submit(request_id, task.description, "data_analyst", google_task=task)

    def submit(
        self, request_id: UUID, text: str, selection: str, *,
        google_task: Task | None = None,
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
            if google_task and (google_task.capability not in SCHEMAS
                                or not self.registry.lookup(google_task.capability).available):
                self.issue = "Check Google connection and action limits."
                return
            if not google_task:
                # Every generated plan needs Gemini. Only research-only employees
                # necessarily need Tavily. Never infer other tools from keywords.
                required = ["gemini"]
                if profile.allowed_tools == {"web_research"}:
                    required.append("tavily")
                snapshot = self.daily_snapshot(refresh=True) if hosted() else None
                if hosted() and snapshot is None:
                    self.issue = "Daily allowance unavailable. Planning was not started."
                    return
                for provider in required:
                    scope = snapshot.exhausted(provider) if snapshot else None
                    if scope:
                        self.issue = f"{provider.title()} daily {scope} quota exhausted. Planning was not started."
                        return
                    budget = self._gemini if provider == "gemini" else self._tavily
                    if not budget.remaining:
                        self.issue = f"{provider.title()} session request limit reached."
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
            self._reviews = GoogleReviews(
                self._auth, self.google, self._claim, self._attachment, self.sheets.title,
            )

        start = monotonic()
        try:
            self.assignment = self._workflow.run(
                objective, employee_id=profile.id, execution_id=request_id,
                on_plan=on_plan, on_event=on_event,
                **({"plan": ExecutionPlan(tasks=(google_task,))} if google_task else {}),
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

    def _attachment(self, artifact_id: UUID) -> tuple[FileInfo, bytes]:
        # The resume callback already holds the dashboard lock, possibly on
        # another thread. Resolve only committed files in the owner's snapshot.
        row, = (file for item in self.history or () for file in item.files
                if file.artifact_id == artifact_id and file.owner_id == self._actor
                and file.execution_id == item.assignment.execution_id)
        if not self.storage_enabled or not self._transfers_left:
            raise ValueError("Private file unavailable.")
        self._transfers_left -= 1
        content = transfer(self._auth, row)
        if content is None:
            raise ValueError("Private file unavailable.")
        return row, content

    def _bound_google_action(self, proposal: ApprovalChallenge) -> bool:
        call, claim = proposal.invocation, self._claim
        if not claim or not self._reviews or call.tool not in SCHEMAS:
            return False
        spec = self.registry.lookup(call.tool)
        state = self.assignment.state
        return (spec.available and spec.side_effect == "external_write" and spec.requires_approval
                and spec.input_schema is SCHEMAS[call.tool]
                and claim.owner == self._actor == state.objective.user_id
                and claim.execution == call.execution_id == self.submission_id
                and claim.employee == state.employee_id
                and call.tool in employee(claim.employee).allowed_tools
                and state.plan is not None and any(
                    task.id == call.task_id and task.capability == call.tool
                    and task.employee_id == claim.employee for task in state.plan.tasks))

    def google_preview(self, proposal: ApprovalChallenge) -> Preview | None:
        with self._lock:
            if proposal == self.pending() and self._bound_google_action(proposal):
                return self._reviews.prepare(proposal)
            return None

    def _review(self, proposal: ApprovalChallenge) -> ApprovalDecision | None:
        pending, self._decision = self._decision, None
        if not pending or pending[0] != proposal:
            return None
        _, decision, ticket = pending
        if decision.decision == ApprovalStatus.APPROVED and proposal.invocation.tool in SCHEMAS:
            permit = None
            if ticket and self._bound_google_action(proposal):
                permit = self._reviews.consume(proposal, ticket, self._claim)
            if not permit:
                self.review_notice = "Review expired or changed. No Google action was authorized."
                return None
            if proposal.invocation.tool == SHEETS.name:
                self.sheets.arm(permit[0].account, proposal)
            elif proposal.invocation.tool == GMAIL.name:
                self.gmail.arm(*permit)
        return decision

    def decide(self, execution_id: UUID, request_id: UUID, approve: bool, *,
               ticket: UUID | None = None, cancel: bool = False) -> None:
        """Consume one button decision during this exact graph continuation."""
        with self._lock:
            if not self._authorised():
                return
            proposal = self.pending()
            if (not proposal or type(approve) is not bool or execution_id != self.submission_id
                    or proposal.invocation.id != request_id):
                return
            tool = proposal.invocation.tool
            external = self.registry.lookup(tool).side_effect == "external_write"
            if approve and (external or tool in SCHEMAS):
                if not ticket or not self._bound_google_action(proposal):
                    return
            if cancel and approve:
                return
            if not approve and self._reviews:
                self._reviews.discard()
            self.review_notice = "Review cancelled. No action authorized." if cancel else ""
            self._decision = (proposal, ApprovalDecision(
                request_id=request_id, decided_by=self._actor,
                decision=ApprovalStatus.APPROVED if approve else ApprovalStatus.DENIED,
            ), ticket)
            start = monotonic()
            # Retire the button before entering the graph, even on a Streamlit interruption.
            self.issue = (
                "Decision outcome unconfirmed. Check affected work. "
                "This approval cannot be replayed."
            )
            try:
                self.assignment = self._workflow.resume(execution_id, request_id)
                self.issue = None
                if approve and external and not self.review_notice:
                    summary = self.assignment.summary
                    task = proposal.invocation.task_id
                    if not summary or task not in summary.verified:
                        self.review_notice = (
                            "External outcome unconfirmed. Check the destination before doing "
                            "anything else. No automatic retry."
                        )
            except Exception:
                pass  # Keep the safe warning. Never redispatch an uncertain decision.
            finally:
                self.sheets.disarm()
                self.gmail.disarm()
                if self._reviews:
                    self._reviews.discard()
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
