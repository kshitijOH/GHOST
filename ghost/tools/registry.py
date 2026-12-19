"""Trusted registration and synchronous, schema-checked dispatch."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool, model_validator

from ghost.agents.employees import employee
from ghost.core.budget import LimitReached, active_scope
from ghost.core.llm_client import GeminiError
from ghost.core.models import (
    ApprovalDecision,
    ApprovalStatus,
    Record,
    ResearchRejection,
    TaskStatus,
    Text,
    ToolInvocation,
    ToolResult,
    utc_now,
)
from ghost.core.planner import Capability
from ghost.core.state import AgentState
from ghost.core.tavily_client import SearchError

logger = logging.getLogger(__name__)
Name = Annotated[Text, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class ToolSpec(Record):
    """Metadata owned by trusted application code, never supplied by a plan."""

    name: Name
    description: Text
    category: Name
    input_schema: type[Record]
    output_schema: type[Record]
    available: StrictBool
    side_effect: Literal["local", "provider_request", "external_write"]
    requires_approval: StrictBool = True
    shareable_fields: tuple[Name, ...] = ()
    pass_task_id: StrictBool = False
    request_limit: Literal[1, 2] = 1
    request_timeout_ms: int | None = Field(default=None, strict=True, gt=0)

    @model_validator(mode="after")
    def check_policy(self) -> "ToolSpec":
        if not set(self.shareable_fields).issubset(self.output_schema.model_fields):
            raise ValueError("Unknown shared output field.")
        if self.side_effect == "external_write" and not self.requires_approval:
            raise ValueError("External writes always require human approval.")
        return self

    def capability(self) -> Capability:
        if not self.available:
            raise ValueError("Unavailable tools cannot be advertised.")
        return Capability(
            name=self.name, description=self.description,
            availability="implemented", consequential=self.requires_approval,
        )


@dataclass(frozen=True)
class ApprovalChallenge:
    """Private, immutable input for a trusted synchronous human reviewer."""

    invocation: ToolInvocation
    arguments_json: str = field(repr=False)


@dataclass(frozen=True)
class Outcome:
    invocation: ToolInvocation
    result: ToolResult
    output: Record | None = field(default=None, repr=False)

    decision: ApprovalDecision | None = None

    def record(self, state: AgentState) -> AgentState:
        """Append only metadata to the matching execution."""
        if self.invocation.execution_id != state.execution_id:
            raise ValueError("Wrong execution.")
        return state.updated(
            tool_invocations=[*state.tool_invocations, self.invocation],
            tool_results=[*state.tool_results, self.result],
        )


Reviewer = Callable[[ApprovalChallenge], ApprovalDecision | None]
Handler = Callable[..., object]


def permits_reference(source: ToolSpec, target: str, argument: str, field: str) -> bool:
    """Only document tools may consume a whole research report, never a nested field."""
    artifact = target in {"excel", "word", "pdf"}
    if source.name == "web_research":
        return artifact and (argument, field) == ("research", "report")
    if artifact:
        return source.name == "calculator" and argument == field == "value"
    return field in source.shareable_fields


def resolve_reference(source: ToolSpec, output: Record, target: str,
                      argument: str, field: str):
    if not permits_reference(source, target, argument, field):
        raise ValueError("Private field.")
    if source.name == "web_research":
        return output
    return output.model_dump(mode="python")[field]


class ResearchValidationError(ValueError):
    """A local failure code only. Never expose provider output in errors."""

    def __init__(self, code: Literal["invalid_extraction", "invalid_evidence"],
                 detail: ResearchRejection | None = None):
        self.detail = detail
        self.code = code
        super().__init__(code)


class ToolRegistry:
    """Register trusted callables at startup. No dynamic imports or tool retries."""

    def __init__(self, *, reviewer: Reviewer | None = None) -> None:
        self._entries: dict[str, tuple[ToolSpec, Handler]] = {}
        self._enabled: dict[str, Callable[[], bool]] = {}
        self._reviewer = reviewer
        self._pending: dict[UUID, ApprovalChallenge] = {}
        self._lock = Lock()

    def prepare_review(
        self, name: str, arguments: dict, *, execution_id: UUID, task_id: UUID,
    ) -> ApprovalChallenge:
        """Freeze a validated proposal. No reviewer or handler is invoked here."""
        spec = self.lookup(name)
        if not spec.available:
            raise ValueError("Unavailable tool.")
        inputs = spec.input_schema.model_validate(arguments, strict=True)
        call = ToolInvocation(
            execution_id=execution_id, task_id=task_id, tool=name, input_ref=uuid4()
        )
        challenge = ApprovalChallenge(call, inputs.model_dump_json())
        with self._lock:
            self._pending[call.id] = challenge
        return challenge

    def pending_review(self, request_id: UUID) -> ApprovalChallenge | None:
        """Inspect a frozen proposal without consuming or authorising it."""
        with self._lock:
            proposal = self._pending.get(request_id)
            if proposal:
                return ApprovalChallenge(proposal.invocation.model_copy(), proposal.arguments_json)
            return None

    def discard_review(self, challenge: ApprovalChallenge) -> None:
        with self._lock:
            if self._pending.get(challenge.invocation.id) is not challenge:
                raise ValueError("Invalid or consumed challenge.")
            del self._pending[challenge.invocation.id]

    def register(self, spec: ToolSpec, handler: Handler, *,
                 enabled: Callable[[], bool] | None = None) -> None:
        spec = ToolSpec.model_validate(spec)
        if spec.name in self._entries or not callable(handler):
            raise ValueError("Duplicate tool or invalid handler.")
        self._entries[spec.name] = (spec, handler)
        if enabled:
            self._enabled[spec.name] = enabled

    def lookup(self, name: str) -> ToolSpec:
        if name not in self._entries:
            raise LookupError("Unknown tool.")
        spec = self._entries[name][0]
        if name in self._enabled and not self._enabled[name]():
            return spec.model_copy(update={"available": False})
        return spec

    def discover(
        self, *, category: str | None = None, available: bool | None = None
    ) -> tuple[ToolSpec, ...]:
        return tuple(
            spec for spec in map(self.lookup, self._entries)
            if (category is None or category == spec.category)
            and (available is None or available is spec.available)
        )

    def catalogue(
        self, *, category: str | None = None, employee_id: str | None = None,
    ) -> tuple[Capability, ...]:
        profile = employee(employee_id) if employee_id is not None else None
        return tuple(
            spec.capability()
            for spec in self.discover(category=category, available=True)
            if not profile or spec.name in profile.allowed_tools
        )

    def _review(
        self, call: ToolInvocation, inputs: Record
    ) -> ApprovalDecision | None:
        if self._reviewer is None:
            return None
        try:
            challenge = ApprovalChallenge(call, inputs.model_dump_json())
            decision = self._reviewer(challenge)
            if (
                isinstance(decision, ApprovalDecision)
                and challenge.arguments_json == inputs.model_dump_json()
                and decision.request_id == call.id
                and call.requested_at <= decision.decided_at <= utc_now()
            ):
                return ApprovalDecision.model_validate(decision)
            return None
        except Exception:
            # An unavailable or broken review service cannot authorise a call.
            return None

    def invoke(
        self, name: str, arguments: dict, *, execution_id: UUID, task_id: UUID,
        require_approval: bool = False,
        challenge: ApprovalChallenge | None = None, employee_id: str | None = None,
    ) -> Outcome:
        """Dispatch one call. Only trusted callers supply execution context."""
        start = time.monotonic()
        call = ToolInvocation(
            execution_id=execution_id, task_id=task_id, tool=name, input_ref=uuid4()
        )
        if call.execution_id is None:
            raise ValueError("Execution ID required.")

        decision = None
        if challenge is not None:
            proposed = challenge.invocation
            if (proposed.execution_id, proposed.task_id, proposed.tool) != (
                execution_id, task_id, name
            ):
                raise ValueError("Challenge context mismatch.")
            self.discard_review(challenge)
            call = proposed

        def finish(
            error: str | None = None, output: Record | None = None,
            attempt_limit: int | None = None, research_rejection: ResearchRejection | None = None,
        ) -> Outcome:
            result = ToolResult(
                invocation_id=call.id, success=error is None, error=error,
                client_attempt_limit=attempt_limit, research_rejection=research_rejection,
                duration_ms=round((time.monotonic() - start) * 1000),
                output_ref=uuid4() if output is not None else None,
            )
            logger.info(
                "Invocation id=%s status=%s duration_ms=%d error=%s",
                call.id, result.status.value, result.duration_ms, error,
            )
            return Outcome(call, result, output, decision)

        if employee_id is not None and call.tool not in employee(employee_id).allowed_tools:
            return finish("permission_denied")
        if call.tool not in self._entries:
            return finish("unknown_tool")
        spec, handler = self.lookup(call.tool), self._entries[call.tool][1]
        if not spec.available:
            return finish("unavailable")
        if not isinstance(arguments, dict):
            return finish("invalid_input")
        try:
            inputs = spec.input_schema.model_validate(arguments, strict=True)
        except (ValueError, TypeError, ArithmeticError):
            return finish("invalid_input")
        if spec.requires_approval or require_approval or challenge is not None:
            if challenge and challenge.arguments_json != inputs.model_dump_json():
                return finish("approval_required")
            decision = self._review(call, inputs)
            if decision is None or decision.decision != ApprovalStatus.APPROVED:
                return finish("approval_required")
        try:
            scope = active_scope.get()
            if scope:
                scope.before_handler(spec.side_effect == "provider_request")
            raw = handler(inputs, call.task_id) if spec.pass_task_id else handler(inputs)
        except LimitReached:
            return finish("limit")
        except ResearchValidationError as exc:
            return finish(exc.code, research_rejection=exc.detail)
        except SearchError as exc:
            code = {
                "authentication": "authentication", "missing_key": "authentication",
                "forbidden": "permission_denied", "quota": "quota", "rate_limit": "quota",
                "timeout": "timeout", "network": "temporary", "service": "temporary",
                "empty": "empty_output", "malformed": "invalid_output",
            }.get(exc.code, "provider_error")
            return finish(code)
        except GeminiError as exc:
            return finish(exc.code, attempt_limit=exc.attempt_limit)
        except ConnectionError:
            return finish("temporary")
        except PermissionError:
            return finish("permission_denied")
        except TimeoutError:
            return finish("timeout")
        except Exception:
            # Plugin errors may contain sensitive inputs or provider payloads.
            return finish("execution_failed")
        try:
            output = spec.output_schema.model_validate(raw, strict=True)
        except (ValueError, TypeError, ArithmeticError):
            return finish("invalid_output")
        return finish(output=output)

    def invoke_task(self, state: AgentState, task_id: UUID, arguments: dict) -> Outcome:
        """Resolve one caller-selected planned task without running a workflow."""
        tasks = state.plan.tasks if state.plan else ()
        task = next((item for item in tasks if item.id == task_id), None)
        if not task or not task.capability:
            raise ValueError("Missing planned capability.")
        runnable = (TaskStatus.PENDING, TaskStatus.RUNNING)
        if state.status not in runnable or task.status not in runnable:
            raise ValueError("Execution or task is not runnable.")
        if not set(task.dependencies).issubset(state.completed_task_ids):
            raise ValueError("Task dependencies are incomplete.")
        return self.invoke(
            task.capability, arguments, execution_id=state.execution_id,
            task_id=task.id, require_approval=task.requires_approval, employee_id=state.employee_id,
        )
