"""LangGraph orchestration for one objective per private in-memory thread."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from threading import Lock
from typing import Literal, TypedDict
from uuid import UUID, uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from ghost.agents.employees import employee
from ghost.core.budget import LimitReached, RequestBudget
from ghost.core.executor import ExecutionPolicy, ExecutionSummary, TaskExecutor
from ghost.core.llm_client import GeminiError
from ghost.core.models import (
    ExecutionError, ExecutionEvent, ExecutionPlan, FinalResult, TaskStatus,
    OutputRef, UserObjective,
)
from ghost.core.planner import (
    PlanningError, TaskPlanner, UnsupportedObjective, attach_plan,
)
from ghost.core.recovery import RecoveryPolicy
from ghost.core.state import AgentState, initialize_state
from ghost.tools.builtin import TextRequest
from ghost.tools.registry import ToolRegistry, permits_reference

Status = Literal[
    "completed", "partial", "failed", "blocked", "inconclusive", "awaiting_approval"
]
Source = Literal["supplied", "planner", "none"]


class _Frame(TypedDict, total=False):
    """Checkpoint only serialisable state. Never include clients or callbacks."""

    execution_id: str
    agent: str
    iterations: int
    source: Source
    route: str
    error: str
    status: Status
    request_id: str


@dataclass
class _Session:
    """Private runtime dependencies and outputs survive only in this process."""

    objective: str | UserObjective
    candidate: ExecutionPlan | None
    executor: TaskExecutor
    budget: RequestBudget
    employee_id: str | None = None
    summary: ExecutionSummary | None = None
    nodes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WorkflowResult:
    execution_id: UUID
    status: Status
    plan_source: Source
    iterations: int
    api_requests: int
    nodes: tuple[str, ...]
    error: str | None
    state: AgentState | None = field(repr=False)
    summary: ExecutionSummary | None = field(repr=False)

    @property
    def events(self) -> tuple[ExecutionEvent, ...]:
        return self.summary.events if self.summary else ()


def _route(frame: _Frame) -> str:
    return frame["route"]


def _emit(event: ExecutionEvent) -> None:
    get_stream_writer()(event)


class GhostWorkflow:
    """Call run with a planner or a supplied plan. Resume never accepts consent."""

    def __init__(
        self, registry: ToolRegistry, *, planner: TaskPlanner | None = None,
        policy: ExecutionPolicy | None = None, recovery: RecoveryPolicy | None = None,
        max_iterations: int = 10,
    ) -> None:
        if type(max_iterations) is not int or max_iterations < 1:
            raise ValueError("Expected a positive workflow iteration limit.")
        self._registry = registry
        self._planner = planner
        self._policy = policy or ExecutionPolicy()
        self._recovery = recovery or RecoveryPolicy()
        self._iterations = max_iterations
        # Each task can visit execute, coordinate, interrupt, resume and coordinate.
        self.recursion_limit = 6 * min(max_iterations, self._policy.max_tasks) + 10
        self._saver = InMemorySaver()
        self._lock = Lock()
        self._seen: set[UUID] = set()
        self._pending: dict[UUID, tuple[UUID, _Session]] = {}
        self._graph = self._compile()

    def _compile(self) -> CompiledStateGraph:
        graph = StateGraph(_Frame, context_schema=_Session)
        graph.add_node("validate_objective", self._objective)
        graph.add_node("plan", self._plan)
        graph.add_node("validate_plan", self._validate)
        graph.add_node("execute_task", self._execute)
        graph.add_node("coordinate", self._coordinate)
        graph.add_node("approval", self._approval)
        graph.add_node("resume_task", self._resume_task)
        graph.add_node("failure", self._failure)
        graph.add_node("finalise", self._finalise)
        graph.add_edge(START, "validate_objective")
        graph.add_conditional_edges(
            "validate_objective", _route, ["plan", "validate_plan", "failure"]
        )
        graph.add_conditional_edges("plan", _route, ["validate_plan", "failure"])
        graph.add_conditional_edges(
            "validate_plan", _route, ["execute_task", "failure"]
        )
        graph.add_edge("execute_task", "coordinate")
        graph.add_conditional_edges(
            "coordinate", _route, ["execute_task", "approval", "failure", "finalise"]
        )
        graph.add_edge("approval", "resume_task")
        graph.add_edge("resume_task", "coordinate")
        graph.add_edge("failure", "finalise")
        graph.add_edge("finalise", END)
        return graph.compile(checkpointer=self._saver)

    def mermaid(self) -> str:
        return self._graph.get_graph().draw_mermaid()

    def _objective(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        session = runtime.context
        try:
            state = initialize_state(session.objective, employee_id=session.employee_id)
            state = AgentState.model_validate(
                dict(state) | {"execution_id": UUID(frame["execution_id"])}
            )
        except (ValueError, TypeError):
            return {"route": "failure", "error": "invalid_objective"}
        supplied = session.candidate is not None
        return {
            "agent": state.snapshot(), "route": "validate_plan" if supplied else "plan",
            "source": "supplied" if supplied else "planner",
        }

    def _plan(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        session = runtime.context
        if self._planner is None:
            return {
                "route": "failure", "error": "planner_unavailable", "source": "none"
            }
        if not session.budget.remaining:
            return {"route": "failure", "error": "api_budget"}
        state = AgentState.model_validate_json(frame["agent"])
        try:
            with session.budget.scope():
                session.candidate = self._planner.create_plan(
                    state.objective, self._registry.catalogue(employee_id=state.employee_id),
                    **({"employee_id": state.employee_id} if state.employee_id else {}),
                )
        except LimitReached:
            result = {"route": "failure", "error": "api_budget"}
        except UnsupportedObjective:
            result = {"route": "failure", "error": "unsupported_objective"}
        except (PlanningError, ValueError, TypeError):
            result = {"route": "failure", "error": "invalid_plan"}
        except (GeminiError, TimeoutError, ConnectionError):
            result = {"route": "failure", "error": "planning_provider_error"}
        else:
            result = {"route": "validate_plan"}
        # Count transport retries and any schema repair against the same planning budget.
        if session.budget.used > 1:
            state = state.updated(retry_counts={
                **state.retry_counts, "planning": session.budget.used - 1,
            })
            result["agent"] = state.snapshot()
        return result

    def _validate(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        try:
            state = AgentState.model_validate_json(frame["agent"])
            plan = ExecutionPlan.model_validate(runtime.context.candidate)
            if len(plan.tasks) > self._policy.max_tasks:
                return {"route": "failure", "error": "task_limit"}
            shared = {}
            for task in plan.tasks:
                if task.status != TaskStatus.PENDING or not task.capability:
                    raise ValueError("Expected pending executable tasks.")
                spec = self._registry.lookup(task.capability)
                if not spec.available:
                    raise ValueError("Unavailable capability.")
                fields = spec.input_schema.model_fields
                required = {key for key, value in fields.items() if value.is_required()}
                names = set(task.arguments)
                if spec.input_schema is TextRequest:
                    for key, value in task.arguments.items():
                        if key == "figures":
                            raise ValueError("Only named references can supply figures.")
                        if TextRequest.is_metric(key):
                            if not isinstance(value, OutputRef) or value.field != "value":
                                raise ValueError("Metrics require calculator references.")
                            names.remove(key)
                if not required <= names <= fields.keys():
                    raise ValueError("Invalid tool argument names.")
                for name, value in task.arguments.items():
                    if (spec.name in {"excel", "word", "pdf"} and name in {"value", "research"}
                            and not isinstance(value, OutputRef)):
                        raise ValueError("Expected an artifact dependency.")
                    if isinstance(value, OutputRef) and (
                        value.task_id not in task.dependencies
                        or value.task_id not in shared
                        or not permits_reference(shared[value.task_id], spec.name, name, value.field)
                    ):
                        raise ValueError("Invalid output reference.")
                shared[task.id] = spec
            state = (
                attach_plan(state, plan) if frame["source"] == "planner"
                else state.updated(plan=plan)
            )
        except (ValueError, LookupError, TypeError):
            return {"route": "failure", "error": "invalid_plan"}
        return {"agent": state.snapshot(), "route": "execute_task"}

    def _execute(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        session = runtime.context
        state = AgentState.model_validate_json(frame["agent"])
        if frame["iterations"] == 0:
            summary = session.executor.execute(state)
        else:
            summary = session.executor.advance(state.execution_id)
        session.summary = summary
        return {
            "agent": summary.state.snapshot(), "iterations": frame["iterations"] + 1
        }

    def _coordinate(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        """Route the executor's verified transition. Never re-run verification."""
        session = runtime.context
        summary = session.summary
        state = summary.state
        if state.status == TaskStatus.AWAITING_APPROVAL:
            return {
                "route": "approval", "status": "awaiting_approval",
                "request_id": str(state.approval_request.id),
            }
        if state.status == TaskStatus.RUNNING:
            if frame["iterations"] < self._iterations:
                return {"route": "execute_task"}
            session.summary = session.executor.advance(state.execution_id, stop=True)
            return {
                "agent": session.summary.state.snapshot(), "route": "failure",
                "error": "iteration_limit",
            }
        if (
            state.status == TaskStatus.COMPLETED
            and len(summary.verified) == len(state.plan.tasks)
        ):
            return {"route": "finalise"}
        if summary.failed:
            error = "task_failed"
        elif summary.inconclusive:
            error = "inconclusive"
        else:
            error = "blocked"
        return {"route": "failure", "error": error}

    def _approval(self, frame: _Frame) -> dict:
        # LangGraph restarts this node on resume. All dispatch is in other nodes.
        token = interrupt({
            "execution_id": frame["execution_id"], "request_id": frame["request_id"]
        })
        if token != frame["request_id"]:
            raise ValueError("Approval request mismatch.")
        return {"request_id": token}

    def _resume_task(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        session = runtime.context
        session.summary = session.executor.resume(
            UUID(frame["execution_id"]), UUID(frame["request_id"])
        )
        return {"agent": session.summary.state.snapshot()}

    def _failure(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        summary = runtime.context.summary
        if summary is None:
            if "agent" not in frame:
                return {"status": "failed"}
            state = AgentState.model_validate_json(frame["agent"])
            category = {
                "api_budget": "quota", "planning_provider_error": "tool",
                "planner_unavailable": "tool",
            }.get(frame["error"], "validation")
            state = state.updated(
                status=TaskStatus.FAILED, errors=[ExecutionError(category=category)]
            )
            return {"status": "failed", "agent": state.snapshot()}
        if summary.verified:
            return {"status": "partial"}
        if summary.failed:
            return {"status": "failed"}
        return {"status": "inconclusive" if summary.inconclusive else "blocked"}

    def _finalise(self, frame: _Frame, runtime: Runtime[_Session]) -> dict:
        status = frame["status"] if frame.get("error") else "completed"
        if "agent" not in frame:
            return {"status": status}
        state = AgentState.model_validate_json(frame["agent"])
        if state.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            state = state.updated(final_result=FinalResult(
                status=state.status, summary=f"Workflow outcome {status}.",
                artifact_ids=tuple(a.id for a in state.artifacts),
            ))
        session = runtime.context
        if session.summary:
            session.summary = replace(session.summary, state=state)
        return {"status": status, "agent": state.snapshot()}

    def run(
        self, objective: str | UserObjective, *, plan: ExecutionPlan | None = None,
        execution_id: UUID | None = None, employee_id: str | None = None,
        on_event: Callable[[ExecutionEvent], None] | None = None,
        on_plan: Callable[[ExecutionPlan], None] | None = None,
    ) -> WorkflowResult:
        if employee_id is not None and employee_id != "auto":
            employee(employee_id)
        key = uuid4() if execution_id is None else execution_id
        if not isinstance(key, UUID):
            raise ValueError("Expected a UUID execution ID.")
        with self._lock:
            if key in self._seen:
                raise ValueError("Execution already started.")
            self._seen.add(key)
        budget = RequestBudget(self._policy.max_api_requests or 0)
        executor = TaskExecutor(
            self._registry, policy=self._policy, recovery=self._recovery,
            budget=budget, on_event=_emit, stepwise=True,
        )
        return self._stream(
            key, {"execution_id": str(key), "iterations": 0, "source": "none"},
            _Session(objective, plan, executor, budget, employee_id), on_event, on_plan,
        )

    def resume(
        self, execution_id: UUID, request_id: UUID, *,
        on_event: Callable[[ExecutionEvent], None] | None = None,
    ) -> WorkflowResult:
        with self._lock:
            pending = self._pending.get(execution_id)
            if pending is None or request_id != pending[0]:
                raise ValueError("Invalid or consumed approval request.")
            del self._pending[execution_id]
        return self._stream(
            execution_id, Command(resume=str(request_id)), pending[1], on_event
        )

    @tracing_context(enabled=False)
    def _stream(
        self, key: UUID, initial: _Frame | Command, session: _Session,
        on_event: Callable[[ExecutionEvent], None] | None,
        on_plan: Callable[[ExecutionPlan], None] | None = None,
    ) -> WorkflowResult:
        config = {
            "configurable": {"thread_id": str(key)},
            "recursion_limit": self.recursion_limit,
        }
        for mode, chunk in self._graph.stream(
            initial, config, context=session, stream_mode=["updates", "custom"]
        ):
            if mode == "custom" and on_event:
                try:
                    on_event(chunk)
                except Exception:
                    # An observer cannot cause a tool replay.
                    on_event = None
            elif mode == "updates":
                session.nodes.extend(chunk.keys())
                update = chunk.get("validate_plan")
                if on_plan and update and update.get("route") == "execute_task":
                    # Parse a separate snapshot so observers cannot edit the active plan.
                    try:
                        plan = AgentState.model_validate_json(update["agent"]).plan
                        if plan is not None:
                            on_plan(plan)
                    except Exception:
                        on_plan = None
        snapshot = self._graph.get_state(config)
        frame = snapshot.values
        state = (
            AgentState.model_validate_json(frame["agent"]) if "agent" in frame else None
        )
        if snapshot.interrupts:
            with self._lock:
                self._pending[key] = (UUID(frame["request_id"]), session)
        else:
            self._saver.delete_thread(str(key))
        return WorkflowResult(
            key, frame["status"], frame["source"], frame["iterations"],
            session.budget.used, tuple(session.nodes), frame.get("error"),
            state, deepcopy(session.summary),
        )
