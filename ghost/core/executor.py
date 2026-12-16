"""Sequential, in-memory execution of an already ordered plan."""

import logging
import time
from collections.abc import Callable
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool

from ghost.core.budget import RequestBudget
from ghost.core.models import (
    DocumentArtifact,
    ExcelArtifact,
    ApprovalRequest, ApprovalStatus, Count, ExecutionError, ExecutionPlan,
    ExecutionEvent, FailureReason, LogEntry, OutputRef, Record, RecoveryDecision,
    Task, TaskStatus, Text, VerificationResult, VerificationStatus, utc_now,
)
from ghost.core.recovery import RecoveryPolicy
from ghost.core.state import AgentState
from ghost.core.verifier import ResultVerifier
from ghost.tools.research import ResearchReport, identity, research_attempts
from ghost.tools.registry import ApprovalChallenge, Outcome, ToolRegistry, resolve_reference

logger = logging.getLogger(__name__)


class ResearchSupplement(Record):
    """Trusted caller's objective-specific exception for a nonessential lookup."""

    objective: Text
    required_query: Text
    optional_query: Text
    minimum_hosts: int = Field(default=2, strict=True, ge=2)
    exports: frozenset[Literal["excel", "word", "pdf"]] = Field(min_length=1)


class ExecutionPolicy(Record):
    supplement: ResearchSupplement | None = None
    max_tasks: int = Field(default=10, strict=True, gt=0)
    max_invocations: Count = 10
    max_seconds: float = Field(default=120, strict=True, gt=0, allow_inf_nan=False)
    max_api_requests: Count | None = None
    continue_independent: StrictBool = False


@dataclass(frozen=True)
class ExecutionSummary:
    state: AgentState = field(repr=False)
    results: dict[UUID, Outcome] = field(repr=False)
    events: tuple[ExecutionEvent, ...]
    api_requests: int

    @property
    def status(self) -> TaskStatus:
        return self.state.status

    @property
    def executed(self) -> tuple[UUID, ...]:
        return tuple(key for key, item in self.results.items() if item.result.success)

    @property
    def verified(self) -> tuple[UUID, ...]:
        return tuple(v.task_id for v in self.state.verifications if v.passed)

    @property
    def unverified(self) -> tuple[UUID, ...]:
        return tuple(key for key in self.executed if key not in self.verified)

    @property
    def inconclusive(self) -> tuple[UUID, ...]:
        return tuple(v.task_id for v in self.state.verifications
                     if v.status == VerificationStatus.INCONCLUSIVE)

    @property
    def recovered(self) -> tuple[UUID, ...]:
        return tuple(key for key in self.verified if key in self.state.recovery_counts)

    @property
    def recovery_required(self) -> tuple[UUID, ...]:
        return tuple(e.task_id for e in self.events
                     if e.recovery_decision == RecoveryDecision.REQUIRED)

    def _ids(self, status: TaskStatus) -> tuple[UUID, ...]:
        return tuple(t.id for t in self.state.plan.tasks if t.status == status)

    @property
    def completed(self) -> tuple[UUID, ...]:
        return self._ids(TaskStatus.COMPLETED)

    @property
    def failed(self) -> tuple[UUID, ...]:
        return self._ids(TaskStatus.FAILED)

    @property
    def blocked(self) -> tuple[UUID, ...]:
        return self._ids(TaskStatus.BLOCKED)

    @property
    def pending_approvals(self) -> tuple[UUID, ...]:
        return self._ids(TaskStatus.AWAITING_APPROVAL)


@dataclass
class _Run:
    state: AgentState
    deadline: float
    budget: RequestBudget
    results: dict[UUID, Outcome] = field(default_factory=dict)
    challenge: ApprovalChallenge | None = None
    stopped: bool = False
    requests: int = 0

    def summary(self) -> ExecutionSummary:
        return ExecutionSummary(
            deepcopy(self.state), deepcopy(self.results),
            tuple(self.state.execution_events), self.requests,
        )


_LOGS = {
    TaskStatus.RUNNING: "task_started",
    TaskStatus.COMPLETED: "task_completed",
    TaskStatus.FAILED: "task_failed",
    TaskStatus.BLOCKED: "task_blocked",
    TaskStatus.AWAITING_APPROVAL: "approval_requested",
}


class TaskExecutor:
    """Start once per execution ID. Resume only a private pending snapshot."""

    def __init__(
        self, registry: ToolRegistry, *, policy: ExecutionPolicy | None = None,
        on_event: Callable[[ExecutionEvent], None] | None = None,
        budget: RequestBudget | None = None,
        recovery: RecoveryPolicy | None = None,
        stepwise: bool = False,
    ) -> None:
        self._registry = registry
        self._policy = policy or ExecutionPolicy()
        self._on_event = on_event
        self._budget = budget
        self._recovery = recovery or RecoveryPolicy()
        self._verifier = ResultVerifier(registry)
        self._seen: set[UUID] = set()
        self._paused: dict[UUID, _Run] = {}
        self._stepwise = stepwise
        self._ready: dict[UUID, _Run] = {}
        self._lock = Lock()

    def execute(
        self, state: AgentState, plan: ExecutionPlan | None = None
    ) -> ExecutionSummary:
        state = AgentState.model_validate(state)
        if plan is not None:
            if state.plan is not None and state.plan != plan:
                raise ValueError("Plan mismatch.")
            state = state.updated(plan=plan)
        if not state.plan or len(state.plan.tasks) > self._policy.max_tasks:
            raise ValueError("Missing or oversized execution plan.")
        if (
            state.status != TaskStatus.PENDING or state.tool_invocations
            or state.current_task_id or state.final_result
            or state.verifications or state.execution_events or state.recovery_counts
            or any(t.status != TaskStatus.PENDING for t in state.plan.tasks)
        ):
            raise ValueError("Expected a fresh pending execution.")
        with self._lock:
            if state.execution_id in self._seen:
                raise ValueError("Execution already started.")
            self._seen.add(state.execution_id)
        run = _Run(
            state, time.monotonic() + self._policy.max_seconds,
            self._budget or RequestBudget(self._policy.max_api_requests or 0),
        )
        return self._drive(run)

    def resume(self, execution_id: UUID, request_id: UUID) -> ExecutionSummary:
        """Request review once. IDs locate a proposal and confer no authority."""
        with self._lock:
            run = self._paused.get(execution_id)
            if not run or run.challenge.invocation.id != request_id:
                raise ValueError("Unknown or consumed approval request.")
            del self._paused[execution_id]
        return self._drive(run)

    def advance(self, execution_id: UUID, *, stop: bool = False) -> ExecutionSummary:
        """Consume one continuation. A limit stop only marks remaining tasks."""
        with self._lock:
            run = self._ready.pop(execution_id, None)
        if run is None:
            raise ValueError("No runnable continuation.")
        return self._drive(run, stop=stop)

    def _resolve(self, run: _Run, task: Task) -> dict:
        args = {}
        for name, value in task.arguments.items():
            if isinstance(value, OutputRef):
                source = run.results.get(value.task_id)
                if (
                    value.task_id not in task.dependencies or not source
                    or not source.result.success or source.output is None
                ):
                    raise ValueError("Invalid reference.")
                spec = self._registry.lookup(source.invocation.tool)
                value = resolve_reference(spec, source.output, task.capability, name, value.field)
            args[name] = value
        return args

    def _transition(
        self, run: _Run, task: Task, status: TaskStatus, *,
        error: FailureReason | None = None, duration: int = 0,
        proof: VerificationResult | None = None,
        decision: RecoveryDecision = RecoveryDecision.NONE, **changes,
    ) -> None:
        state = run.state
        tasks = tuple(
            t.model_copy(update={"status": status}) if t.id == task.id else t
            for t in state.plan.tasks
        )
        waiting = status == TaskStatus.AWAITING_APPROVAL
        active = waiting or status == TaskStatus.RUNNING
        now = utc_now()
        recovering = decision in (RecoveryDecision.RETRY, RecoveryDecision.CORRECT)
        counts = dict(state.recovery_counts)
        counters = dict(state.retry_counts)
        if recovering:
            counts[task.id] = counts.get(task.id, 0) + 1
            counters["execution"] += 1
        elif error and decision == RecoveryDecision.NONE:
            decision = (
                RecoveryDecision.REQUIRED if error == "invalid_reference"
                else RecoveryDecision.STOP
            )
        if proof is None and status in (TaskStatus.BLOCKED, TaskStatus.FAILED):
            proof = VerificationResult(
                task_id=task.id, passed=False, reason=error,
                status=VerificationStatus.NOT_APPLICABLE,
            )
        event = ExecutionEvent(
            employee_id=state.employee_id,
            execution_id=state.execution_id, task_id=task.id,
            tool=None if error == "unknown_tool" else task.capability,
            status=status, timestamp=now, duration_ms=duration, error=error,
            verification_status=(
                proof.status if proof else VerificationStatus.NOT_APPLICABLE
            ),
            failure_category=self._recovery.classify(error) if error else None,
            recovery_attempt=counts.get(task.id, 0), recovery_decision=decision,
        )
        log = LogEntry(
            employee_id=state.employee_id,
            event="retry_scheduled" if recovering else _LOGS[status],
            task_id=task.id, timestamp=now,
        )
        errors = list(state.errors)
        if error:
            category = {
                "approval_required": "permission", "limit": "quota",
                "invalid_input": "validation", "invalid_reference": "validation",
                "timeout": "timeout", "quota": "quota",
                "authentication": "permission", "permission_denied": "permission",
                "invalid_output": "validation", "wrong_value": "validation",
            }.get(error, "tool")
            errors.append(ExecutionError(
                task_id=task.id, category=category, retryable=recovering,
            ))
            if not recovering:
                if self._policy.supplement and task.capability == "web_research":
                    if not self._optional_failure(run, task, error):
                        run.stopped = True
                elif not self._policy.continue_independent:
                    run.stopped = True
        run.state = state.updated(
            plan=ExecutionPlan(tasks=tasks),
            completed_task_ids=[
                t.id for t in tasks if t.status == TaskStatus.COMPLETED
            ],
            current_task_id=task.id if active else None,
            status=TaskStatus.AWAITING_APPROVAL if waiting else TaskStatus.RUNNING,
            logs=[*state.logs, log], errors=errors, **changes,
            retry_counts=counters, recovery_counts=counts,
            execution_events=[*state.execution_events, event],
            verifications=(
                [*state.verifications, proof] if proof else state.verifications
            ),
        )
        if self._on_event:
            try:
                self._on_event(event)
            except Exception:
                logger.warning("Execution event callback failed.")

    def _optional_failure(self, run: _Run, task: Task, error: FailureReason) -> bool:
        """Allow only independent local exports backed by a completed report."""
        rule = self._policy.supplement
        if (not rule or rule.objective != run.state.objective.text
                or rule.required_query == rule.optional_query
                or task.capability != "web_research" or task.requires_approval
                or task.arguments != {"query": rule.optional_query}
                or error not in {"timeout", "temporary", "empty_output"}):
            return False
        tasks = run.state.plan.tasks
        pending = [t for t in tasks if t.id != task.id and t.status == TaskStatus.PENDING]
        local = {spec.name for spec in self._registry.discover(available=True)
                 if spec.side_effect == "local"}
        if {t.capability for t in pending} != rule.exports or not rule.exports <= local:
            return False
        verified = {v.task_id for v in run.state.verifications if v.passed}
        primary = [t for t in tasks if t.id in verified and t.capability == "web_research"
                   and t.arguments == {"query": rule.required_query}]
        if len(primary) != 1:
            return False
        source_id = primary[0].id
        report = run.results[source_id].output
        if not isinstance(report, ResearchReport) or report.status != "corroborated":
            return False
        cited = {f.source_id for f in report.findings}
        hosts = {identity(s.url)[0] for s in report.sources if s.id in cited}
        ref = OutputRef(task_id=source_id, field="report")
        return len(hosts) >= rule.minimum_hosts and all(
            t.arguments.get("research") == ref and source_id in t.dependencies
            and set(t.dependencies) <= verified
            for t in pending
        )

    def _drive(self, run: _Run, *, stop: bool = False) -> ExecutionSummary:
        for task in run.state.plan.tasks:
            if task.status not in (TaskStatus.PENDING, TaskStatus.AWAITING_APPROVAL):
                continue
            verified = {v.task_id for v in run.state.verifications if v.passed}
            if not set(task.dependencies).issubset(verified):
                self._transition(run, task, TaskStatus.BLOCKED, error="dependency")
            elif stop:
                self._transition(run, task, TaskStatus.BLOCKED, error="limit")
            elif run.stopped:
                self._transition(run, task, TaskStatus.BLOCKED, error="policy")
            elif (
                len(run.state.tool_results) >= self._policy.max_invocations
                or time.monotonic() >= run.deadline
            ):
                if run.challenge:
                    self._registry.discard_review(run.challenge)
                    run.challenge = None
                    run.state = run.state.updated(
                        status=TaskStatus.RUNNING, approval_request=None,
                        approval_status=ApprovalStatus.NOT_REQUESTED,
                    )
                self._transition(run, task, TaskStatus.BLOCKED, error="limit")
            else:
                with research_attempts() if task.capability == "web_research" else nullcontext():
                    self._step(run, task)
                if run.challenge:
                    with self._lock:
                        self._paused[run.state.execution_id] = run
                    return run.summary()
            if self._stepwise and not stop and any(
                item.status == TaskStatus.PENDING for item in run.state.plan.tasks
            ):
                with self._lock:
                    self._ready[run.state.execution_id] = run
                return run.summary()
        statuses = {task.status for task in run.state.plan.tasks}
        final = TaskStatus.COMPLETED
        if TaskStatus.FAILED in statuses:
            final = TaskStatus.FAILED
        elif TaskStatus.BLOCKED in statuses:
            final = TaskStatus.BLOCKED
        run.state = run.state.updated(status=final)
        return run.summary()

    def _step(self, run: _Run, task: Task) -> None:
        try:
            spec = self._registry.lookup(task.capability)
        except LookupError:
            self._transition(run, task, TaskStatus.FAILED, error="unknown_tool")
            return
        if not spec.available:
            self._transition(run, task, TaskStatus.FAILED, error="unavailable")
            return
        try:
            args = self._resolve(run, task)
        except (KeyError, ValueError):
            self._transition(run, task, TaskStatus.FAILED, error="invalid_reference")
            return
        context = {"execution_id": run.state.execution_id, "task_id": task.id}
        review = spec.requires_approval or task.requires_approval
        if review and not run.challenge:
            try:
                challenge = self._registry.prepare_review(spec.name, args, **context)
            except (ValueError, TypeError, ArithmeticError):
                self._transition(run, task, TaskStatus.FAILED, error="invalid_input")
                return
            run.challenge = challenge
            call = challenge.invocation
            request = ApprovalRequest(
                id=call.id, invocation_id=call.id, action=spec.name,
                target=str(task.id), content_ref=call.input_ref,
                requested_at=call.requested_at,
            )
            self._transition(
                run, task, TaskStatus.AWAITING_APPROVAL,
                tool_invocations=[*run.state.tool_invocations, call],
                approval_request=request, approval_decision=None,
                approval_status=ApprovalStatus.PENDING,
            )
            return

        self._transition(run, task, TaskStatus.RUNNING)
        for attempt in range(self._recovery.max_per_task + 1):
            outcome, changes = self._invoke(run, task, args, review)
            proof = self._verifier.verify(
                task, args, outcome, execution_id=run.state.execution_id,
                dependencies={v.task_id: v for v in run.state.verifications},
                prior=run.results,
            )
            duration = outcome.result.duration_ms or 0
            if proof.passed:
                if isinstance(outcome.output, (ExcelArtifact, DocumentArtifact)):
                    changes["artifacts"] = [*run.state.artifacts, outcome.output]
                self._transition(
                    run, task, TaskStatus.COMPLETED, proof=proof, duration=duration,
                    decision=(
                        RecoveryDecision.RECOVERED if attempt else RecoveryDecision.NONE
                    ),
                    **changes,
                )
                return
            reason = proof.reason
            response = self._recovery.decide(
                reason, spec, args, reviewed=review, attempts=attempt,
                total=sum(run.state.recovery_counts.values()),
                client_limit=outcome.result.client_attempt_limit,
            )
            decision = response.decision
            blocked = (
                reason in ("limit", "approval_required")
                or proof.status == VerificationStatus.INCONCLUSIVE
            )
            if response.arguments is not None:
                delay = (
                    0 if decision == RecoveryDecision.CORRECT else min(2 ** attempt, 4)
                )
                cap = self._policy.max_api_requests
                no_quota = spec.side_effect == "provider_request" and (
                    not run.budget.remaining
                    or (cap is not None and run.requests >= cap)
                )
                if (
                    no_quota
                    or len(run.state.tool_results) >= self._policy.max_invocations
                    or time.monotonic() + delay >= run.deadline
                ):
                    decision = RecoveryDecision.EXHAUSTED
                    blocked = True
                else:
                    self._transition(
                        run, task, TaskStatus.RUNNING, proof=proof, duration=duration,
                        error=reason, decision=decision, **changes,
                    )
                    if delay:
                        time.sleep(delay)
                    args = response.arguments
                    continue
            self._transition(
                run, task, TaskStatus.BLOCKED if blocked else TaskStatus.FAILED,
                proof=proof, error=reason, decision=decision,
                duration=duration, **changes,
            )
            return

    def _invoke(
        self, run: _Run, task: Task, args: dict, review: bool
    ) -> tuple[Outcome, dict]:
        # Read-only composite tools may need a second, distinct provider call.
        spec = self._registry.lookup(task.capability)
        calls = spec.request_limit if spec.side_effect == "provider_request" and not review else 1
        limit = self._policy.max_api_requests
        with run.budget.scope(
            deadline=run.deadline, single=calls == 1,
            allowance=calls if limit is None else min(calls, limit - run.requests),
        ) as scope:
            outcome = self._registry.invoke(
                task.capability, args, execution_id=run.state.execution_id,
                task_id=task.id, require_approval=review,
                challenge=run.challenge, employee_id=run.state.employee_id,
            )
            run.requests += scope.requests + int(scope.prepaid)
        run.results[task.id] = outcome
        changes = {}
        if run.challenge:
            run.challenge = None
            decision = outcome.decision
            changes.update(
                tool_results=[*run.state.tool_results, outcome.result],
                approval_decision=decision,
                approval_request=run.state.approval_request if decision else None,
                approval_status=(
                    decision.decision if decision else ApprovalStatus.NOT_REQUESTED
                ),
            )
        else:
            run.state = outcome.record(run.state)
        return outcome, changes
