"""Session-local bridge between Streamlit callbacks and the compiled workflow."""

from collections.abc import Callable
from threading import Lock
from time import monotonic
from uuid import UUID, uuid4

from ghost.agents.employees import select_employee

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
from ghost.tools.artifacts import read_verified
from ghost.tools.builtin import build_registry
from ghost.tools.registry import ApprovalChallenge
from scripts.demo_executor import calculator_plan


OBJECTIVE_LIMIT = UserObjective.model_json_schema()["properties"]["text"]["maxLength"]


class DashboardSession:
    """Keep local checks, assignment requests and provider allowances session-local."""

    def __init__(self) -> None:
        self._gemini = RequestBudget(4)
        self._tavily = RequestBudget(2)
        self._client = GeminiClient(outbound_budget=self._gemini)
        self.configured = self._client.is_configured()
        self.duration = 0.0
        self._actor = uuid4()
        self._decision: tuple[ApprovalChallenge, ApprovalDecision] | None = None
        self._search = TavilySearchClient(outbound_budget=self._tavily)
        self.registry = build_registry(
            self._client, search=self._search, excel=True, documents=True, reviewer=self._review,
        )
        self._workflow = GhostWorkflow(
            self.registry, planner=TaskPlanner(self._client, retry_temporary=True),
            policy=ExecutionPolicy(max_api_requests=self._gemini.remaining + self._tavily.remaining),
        )
        self.submission_id = uuid4()
        self.submitted = False
        self.assignment: WorkflowResult | None = None
        self.issue: str | None = None
        self._lock = Lock()
        self._request_id = uuid4()
        self.started = False
        self.result: WorkflowResult | None = None

    def run_local_check(self) -> None:
        """Consume the request before dispatch, including on interruption or failure."""
        with self._lock:
            if self.started:
                return
            self.started = True

        local = GhostWorkflow(build_registry(), policy=ExecutionPolicy(max_api_requests=0))
        self.result = local.run(
            "Calculate the sum of 12500 and 18750, then double it.",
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
            if request_id == self.submission_id and self.can_reset:
                self.submission_id = uuid4()
                self.assignment = self.issue = None
                self.duration = 0.0
                self.submitted = False

    def submit(
        self, request_id: UUID, text: str, selection: str, *,
        on_plan: Callable[[ExecutionPlan], None] | None = None,
        on_event: Callable[[ExecutionEvent], None] | None = None,
    ) -> None:
        with self._lock:
            if request_id != self.submission_id or self.submitted:
                return
            try:
                objective = UserObjective(text=text)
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

        start = monotonic()
        try:
            self.assignment = self._workflow.run(
                objective, employee_id=profile.id, execution_id=request_id,
                on_plan=on_plan, on_event=on_event,
            )
        except Exception:
            # Provider exceptions may contain private input or HTTP details.
            self.issue = "The assignment could not be completed. Check your configuration."
        finally:
            self.duration += monotonic() - start
            self._client.close()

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
            try:
                self.assignment = self._workflow.resume(execution_id, request_id)
            except Exception:
                self.issue = "Could not confirm the decision outcome. Check existing work before retrying."
            finally:
                self._decision = None
                self.duration += monotonic() - start
                self._client.close()

    def download(self, execution_id: UUID, artifact_id: UUID) -> bytes:
        """Resolve opaque IDs against this session only, including deferred clicks."""
        with self._lock:
            result = self.assignment
            if (not self.submitted or execution_id != self.submission_id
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
