"""Validated records for GHOST executions. No provider clients or credentials."""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _safe_text(value: str) -> str:
    """Reject common credential formats. Free text is still private data."""
    if re.search(
        r"(?i)\b(?:bearer\s+\S+|(?:api[_ -]?key|password|authorization|"
        r"(?:access[_ -]?|refresh[_ -]?|auth[_ -]?)?token|secret)\s*[:=]|"
        r"AIza[\w-]{20,}|(?:ghp_|github_pat_|sk-|tvly-)[\w-]{10,}|"
        r"eyJ[\w-]+\.[\w-]+\.[\w-]+|https?://[^/\s]+@)|"
        r"-----BEGIN .*PRIVATE KEY|(?:API_KEY|TOKEN|PASSWORD|SECRET)\s*=",
        value,
    ):
        raise ValueError("Remove credential material before submitting text.")
    return value


Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
    AfterValidator(_safe_text),
]
Timestamp = Annotated[AwareDatetime, AfterValidator(lambda t: t.astimezone(UTC))]
Count = Annotated[int, Field(strict=True, ge=0)]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True,
        revalidate_instances="always",
    )


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    AWAITING_APPROVAL = "awaiting_approval"


class ApprovalStatus(StrEnum):
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"


class UserObjective(Record):
    text: Text = Field(repr=False)
    user_id: UUID | None = None


ArgumentName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Scalar = (
    Annotated[int, Field(strict=True)]
    | Annotated[float, Field(strict=True, allow_inf_nan=False)]
    | Annotated[bool, Field(strict=True)]
    | Text
)


class OutputRef(Record):
    task_id: UUID
    field: ArgumentName


def _public_arguments(arguments: dict) -> dict:
    for name in arguments:
        if re.search(
            r"api_?key|password|secret|token|authorization|credential|private_key",
            name,
        ):
            raise ValueError("Credentials cannot be supplied in plan arguments.")
    return arguments


class OutputChecks(Record):
    """Explicit machine-readable requirements. Prose is never evaluated as code."""

    required_fields: tuple[ArgumentName, ...] = ()
    expected_values: dict[ArgumentName, Scalar] = Field(
        default_factory=dict, repr=False, max_length=32
    )
    required_json_fields: tuple[ArgumentName, ...] = ()
    min_text_length: Count | None = None
    semantic_review: bool = Field(default=False, strict=True)

    _safe_values = field_validator("expected_values")(_public_arguments)


EmployeeId = Literal[
    "research_analyst", "data_analyst", "document_specialist", "executive_assistant",
]


class Task(Record):
    employee_id: EmployeeId | None = None
    checks: OutputChecks = Field(default_factory=OutputChecks)
    id: UUID = Field(default_factory=uuid4)
    description: Text
    status: TaskStatus = TaskStatus.PENDING
    capability: ArgumentName | None = None
    arguments: dict[ArgumentName, Scalar | OutputRef] = Field(
        default_factory=dict, repr=False, max_length=32
    )
    dependencies: tuple[UUID, ...] = ()
    expected_output: Text | None = None
    completion_criteria: Text | None = None
    requires_approval: bool = Field(default=True, strict=True)

    _safe_arguments = field_validator("arguments")(_public_arguments)


class ExecutionPlan(Record):
    tasks: tuple[Task, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_dependencies(self) -> Self:
        if len({task.id for task in self.tasks}) != len(self.tasks):
            raise ValueError("Duplicate task identifier.")
        earlier: set[UUID] = set()
        for task in self.tasks:
            deps = set(task.dependencies)
            if len(deps) != len(task.dependencies) or not deps.issubset(earlier):
                raise ValueError("Dependencies must be distinct earlier tasks.")
            earlier.add(task.id)
        return self


class ToolInvocation(Record):
    execution_id: UUID | None = None
    id: UUID = Field(default_factory=uuid4)
    task_id: UUID
    tool: Annotated[Text, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    input_ref: UUID
    requested_at: Timestamp = Field(default_factory=utc_now)


ToolError = Literal[
    "unknown_tool", "unavailable", "invalid_input", "approval_required",
    "invalid_output", "provider_error", "execution_failed", "timeout", "limit",
    "empty_output", "invalid_extraction", "invalid_evidence",
    "temporary", "authentication", "permission_denied", "quota",
]
FailureReason = Literal[
    ToolError, "dependency", "policy", "invalid_reference", "wrong_value",
    "missing_field", "incomplete", "semantic_review",
    "unsupported_check", "mismatched_result",
]


ResearchRejection = Literal[
    "malformed_json", "extraction_schema_mismatch", "invalid_source_url",
    "unexpected_source_id", "duplicate_source", "duplicate_snippet", "unsafe_source",
    "irrelevant_source", "source_validation_failed", "unknown_citation",
    "duplicate_citation", "quote_not_in_source", "irrelevant_quote", "unsafe_quote",
    "answer_span_mismatch", "missing_answer", "report_validation_failed",
]


class ToolResult(Record):
    invocation_id: UUID
    success: bool = Field(strict=True)
    output_ref: UUID | None = None
    finished_at: Timestamp = Field(default_factory=utc_now)
    duration_ms: Count | None = None
    error: ToolError | None = None
    research_rejection: ResearchRejection | None = None
    client_attempt_limit: int | None = Field(default=None, strict=True, ge=1, le=3)

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if self.success and self.error is not None:
            raise ValueError("Successful results cannot contain an error.")
        return self

    @property
    def status(self) -> TaskStatus:
        if self.error == "approval_required":
            return TaskStatus.BLOCKED
        return TaskStatus.COMPLETED if self.success else TaskStatus.FAILED


class ExecutionError(Record):
    task_id: UUID | None = None
    category: Literal[
        "validation", "timeout", "quota", "permission", "tool", "internal"
    ]
    retryable: bool = Field(default=False, strict=True)
    occurred_at: Timestamp = Field(default_factory=utc_now)


class VerificationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    NOT_APPLICABLE = "not_applicable"


class FailureCategory(StrEnum):
    TEMPORARY = "temporary"
    INVALID_ARGUMENTS = "invalid_arguments"
    OUTPUT = "output_validation"
    UNSUPPORTED = "unsupported"
    AUTHENTICATION = "authentication"
    QUOTA = "quota"
    APPROVAL = "approval"
    PERMANENT = "permanent"
    SEMANTIC = "semantic"
    LIMIT = "limit"
    DEPENDENCY = "dependency"


class RecoveryDecision(StrEnum):
    NONE = "none"
    RETRY = "retry"
    CORRECT = "correct"
    REQUIRED = "recovery_required"
    STOP = "stop"
    EXHAUSTED = "exhausted"
    RECOVERED = "recovered"


class ExecutionEvent(Record):
    employee_id: EmployeeId | None = None
    execution_id: UUID
    task_id: UUID
    tool: ArgumentName | None
    status: TaskStatus
    timestamp: Timestamp
    duration_ms: Count
    error: FailureReason | None
    verification_status: VerificationStatus
    failure_category: FailureCategory | None
    recovery_attempt: Count
    recovery_decision: RecoveryDecision


class VerificationResult(Record):
    status: VerificationStatus
    reason: FailureReason | None = None
    invocation_id: UUID | None = None
    task_id: UUID
    passed: bool = Field(strict=True)
    evidence_refs: tuple[UUID, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def legacy_status(cls, data):
        if isinstance(data, dict) and "status" not in data and "passed" in data:
            return {**data, "status": "passed" if data["passed"] else "failed"}
        return data

    @model_validator(mode="after")
    def require_evidence(self) -> Self:
        if self.passed != (self.status == VerificationStatus.PASSED):
            raise ValueError("Verification status mismatch.")
        if self.passed and (not self.evidence_refs or self.reason is not None):
            raise ValueError("Successful verification requires evidence.")
        return self


class Artifact(Record):
    """Metadata only. Storage must resolve IDs and enforce ownership separately."""

    id: UUID = Field(default_factory=uuid4)
    task_id: UUID
    filename: Annotated[
        Text, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.(xlsx|docx|pdf)$")
    ]
    size_bytes: Count
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$", repr=False)
    created_at: Timestamp = Field(default_factory=utc_now)


class DocumentArtifact(Artifact):
    relative_path: Text
    file_type: Literal["docx", "pdf"]
    page_count: int | None = Field(default=None, strict=True, gt=0)
    verification: Literal["passed"] = "passed"


class ExcelArtifact(Artifact):
    relative_path: Text
    file_type: Literal["xlsx"] = "xlsx"
    worksheet_count: int = Field(strict=True, ge=1, le=10)
    verification: Literal["passed"] = "passed"


class ApprovalRequest(Record):
    id: UUID = Field(default_factory=uuid4)
    invocation_id: UUID
    action: Text
    target: Text
    content_ref: UUID
    requested_at: Timestamp = Field(default_factory=utc_now)


class ApprovalDecision(Record):
    request_id: UUID
    decided_by: UUID
    decision: Literal[ApprovalStatus.APPROVED, ApprovalStatus.DENIED]
    decided_at: Timestamp = Field(default_factory=utc_now)


class FinalResult(Record):
    status: Literal[TaskStatus.COMPLETED, TaskStatus.FAILED]
    summary: Text
    artifact_ids: tuple[UUID, ...] = ()


class LogEntry(Record):
    """Dashboard events deliberately have no free-form message field."""

    employee_id: EmployeeId | None = None
    event: Literal[
        "execution_created", "task_started", "task_completed", "task_failed",
        "retry_scheduled", "approval_requested", "verification_failed",
        "execution_finished", "task_blocked",
    ]
    task_id: UUID | None = None
    timestamp: Timestamp = Field(default_factory=utc_now)
