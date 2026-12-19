"""LangGraph-compatible state and validated JSON snapshot boundaries."""

from typing import Self, TypedDict
from uuid import UUID, uuid4

from pydantic import Field, ValidationInfo, field_validator, model_validator

from ghost.agents.employees import bind_plan, research_prohibited, select_employee

from ghost.core.models import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalStatus,
    Artifact,
    DocumentArtifact,
    ExcelArtifact,
    Count,
    EmployeeId,
    ExecutionError,
    ExecutionEvent,
    ExecutionPlan,
    FinalResult,
    LogEntry,
    Record,
    TaskStatus,
    Timestamp,
    ToolInvocation,
    ToolResult,
    UserObjective,
    VerificationResult,
    utc_now,
)


class RetryCounters(TypedDict):
    planning: Count
    execution: Count
    verification: Count


class AgentState(Record):
    """One execution snapshot. Validate replacements before passing them on."""

    execution_id: UUID = Field(default_factory=uuid4)
    employee_id: EmployeeId | None = None
    objective: UserObjective
    plan: ExecutionPlan | None = None
    current_task_id: UUID | None = None
    completed_task_ids: list[UUID] = Field(default_factory=list)
    tool_invocations: list[ToolInvocation] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    errors: list[ExecutionError] = Field(default_factory=list)
    retry_counts: RetryCounters = Field(
        default_factory=lambda: RetryCounters(planning=0, execution=0, verification=0)
    )
    logs: list[LogEntry] = Field(default_factory=list)
    artifacts: list[ExcelArtifact | DocumentArtifact | Artifact] = Field(default_factory=list)
    execution_events: list[ExecutionEvent] = Field(default_factory=list)
    recovery_counts: dict[UUID, Count] = Field(default_factory=dict)
    verifications: list[VerificationResult] = Field(default_factory=list)
    approval_request: ApprovalRequest | None = None
    approval_decision: ApprovalDecision | None = None
    approval_status: ApprovalStatus = ApprovalStatus.NOT_REQUESTED
    status: TaskStatus = TaskStatus.PENDING
    final_result: FinalResult | None = None
    created_at: Timestamp = Field(default_factory=utc_now)
    updated_at: Timestamp = Field(default_factory=utc_now)

    @field_validator("plan")
    @classmethod
    def check_employee(cls, plan: ExecutionPlan | None, info: ValidationInfo):
        return bind_plan(plan, info.data.get("employee_id")) if plan else None

    @model_validator(mode="after")
    def check_links(self) -> Self:
        if (self.plan and any(t.capability == "web_research" for t in self.plan.tasks)
                and research_prohibited(self.objective.text)):
            raise ValueError("This objective prohibits web research.")
        if any(item.employee_id != self.employee_id
               for item in (*self.logs, *self.execution_events)):
            raise ValueError("Execution employee mismatch.")
        if self.updated_at < self.created_at:
            raise ValueError("Update precedes creation.")
        tasks = {t.id: t.status for t in self.plan.tasks} if self.plan else {}
        completed = {k for k, v in tasks.items() if v == TaskStatus.COMPLETED}
        if (
            set(self.completed_task_ids) != completed
            or len(self.completed_task_ids) != len(completed)
        ):
            raise ValueError("Completed IDs must match completed tasks exactly.")
        if self.current_task_id is not None and (
            self.current_task_id not in tasks or self.current_task_id in completed
        ):
            raise ValueError("Current task must be an unfinished plan task.")
        for records in (self.tool_invocations, self.errors, self.logs,
                        self.artifacts, self.verifications):
            if any(r.task_id is not None and r.task_id not in tasks for r in records):
                raise ValueError("Unknown task reference.")
        if not self.recovery_counts.keys() <= tasks.keys():
            raise ValueError("Unknown recovery task.")
        if any(
            event.task_id not in tasks or event.execution_id != self.execution_id
            for event in self.execution_events
        ):
            raise ValueError("Event belongs to another task or execution.")
        calls = {call.id: call for call in self.tool_invocations}
        if any(
            call.execution_id is not None and call.execution_id != self.execution_id
            for call in self.tool_invocations
        ):
            raise ValueError("Invocation belongs to another execution.")
        results = {result.invocation_id for result in self.tool_results}
        if (
            len(calls) != len(self.tool_invocations)
            or len(results) != len(self.tool_results)
        ):
            raise ValueError("Duplicate invocation or result.")
        if not results.issubset(calls):
            raise ValueError("Unknown tool invocation.")
        outputs = {r.invocation_id: r for r in self.tool_results}
        for proof in self.verifications:
            if proof.invocation_id is None:
                continue
            call = calls.get(proof.invocation_id)
            result = outputs.get(proof.invocation_id)
            if not call or not result or proof.task_id != call.task_id:
                raise ValueError("Verification must refer to its task result.")
            if proof.passed and (
                not result.success or result.output_ref not in proof.evidence_refs
            ):
                raise ValueError("Successful verification requires matching output.")
        self._check_approval(calls)
        self._check_artifacts()
        return self

    def _check_approval(self, calls: dict[UUID, ToolInvocation]) -> None:
        request, decision = self.approval_request, self.approval_decision
        expected = ApprovalStatus.NOT_REQUESTED
        if request:
            call = calls.get(request.invocation_id)
            if not call or request.content_ref != call.input_ref:
                raise ValueError("Approval must reference the proposed input.")
            expected = ApprovalStatus.PENDING
        if decision:
            if (
                not request
                or decision.request_id != request.id
                or decision.decided_at < request.requested_at
            ):
                raise ValueError("Decision does not match the approval request.")
            expected = decision.decision
        if (
            self.status == TaskStatus.AWAITING_APPROVAL
            and expected != ApprovalStatus.PENDING
        ):
            raise ValueError("Waiting for approval requires a pending request.")
        if self.approval_status != expected:
            raise ValueError("Inconsistent approval status.")

    def _check_artifacts(self) -> None:
        ids = {a.id for a in self.artifacts}
        if len(ids) != len(self.artifacts):
            raise ValueError("Duplicate artifact ID.")
        if self.final_result:
            if self.final_result.status != self.status:
                raise ValueError("Final status mismatch.")
            if not ids.issuperset(self.final_result.artifact_ids):
                raise ValueError("Unknown final artifact.")

    def updated(self, **changes: object) -> Self:
        """Apply related changes together, preserving the original execution."""
        if {"execution_id", "employee_id", "objective", "created_at", "updated_at"} & changes.keys():
            raise ValueError("Cannot override identity or timestamps.")
        values = dict(self)
        return type(self).model_validate({**values, **changes, "updated_at": utc_now()})

    def snapshot(self) -> str:
        """Revalidate in-place collection edits before exporting JSON."""
        return AgentState.model_validate(self).model_dump_json()


def initialize_state(
    objective: str | UserObjective, *, employee_id: str | None = None,
) -> AgentState:
    """Create a pending execution without credentials, tools or network access."""
    if isinstance(objective, str):
        objective = UserObjective(text=objective)
    objective = UserObjective.model_validate(objective)
    selected = select_employee(objective.text, employee_id) if employee_id is not None else None
    now = utc_now()
    return AgentState(objective=objective, employee_id=selected.id if selected else None,
                      created_at=now, updated_at=now)
