"""Offline engine tests. Provider responses and human reviews are test doubles."""

import json
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.genai import errors, types
from pydantic import SecretStr, ValidationError

from ghost.config import Settings
from ghost.core import executor, llm_client
from ghost.core.budget import RequestBudget
from ghost.core.executor import ExecutionPolicy, TaskExecutor
from ghost.core.models import (
    ApprovalDecision, ExecutionPlan, OutputRef, Task, TaskStatus, utc_now,
)
from ghost.core.planner import TaskPlanner
from ghost.core.state import AgentState, initialize_state
from ghost.tools.builtin import CALCULATOR, build_registry, calculate
from ghost.tools.registry import ToolRegistry
from scripts.demo_executor import calculator_plan


def task(**changes):
    return Task(**({
        "description": "Add", "capability": "calculator", "requires_approval": False,
        "arguments": {"left": 1, "operation": "add", "right": 2},
    } | changes))


def state(*tasks):
    return initialize_state("Test objective").updated(plan=ExecutionPlan(tasks=tasks))


def test_one_task_events_and_duplicate_prevention():
    events = []
    engine = TaskExecutor(build_registry(), on_event=events.append)
    item = task()
    initial = state(item)
    summary = engine.execute(initial)
    assert summary.status == "completed" and summary.completed == (item.id,)
    assert not (summary.failed or summary.blocked or summary.pending_approvals)
    assert summary.results[item.id].output.value == 3
    assert summary.api_requests == 0
    assert summary.events == tuple(events)
    assert [e.status for e in events] == ["running", "completed"]
    assert all(e.duration_ms >= 0 and e.timestamp.tzinfo for e in events)
    assert all(e.execution_id == initial.execution_id and e.task_id == item.id
               and e.tool == "calculator" and e.error is None for e in events)
    assert AgentState.model_validate_json(summary.state.snapshot()) == summary.state
    assert initial.status == "pending" and not initial.tool_results
    with pytest.raises(ValueError):
        engine.execute(initial)
    with pytest.raises(ValueError):
        TaskExecutor(build_registry()).execute(summary.state)


def test_demo_actual_numeric_flow():
    plan = calculator_plan()
    first, second = plan.tasks
    assert second.arguments["left"] == OutputRef(task_id=first.id, field="value")
    engine = TaskExecutor(build_registry())
    result = engine.execute(initialize_state("Calculate"), plan)
    assert result.completed == (first.id, second.id)
    assert [o.output.value for o in result.results.values()] == [31250, 62500]
    assert all(type(o.output.value) is int for o in result.results.values())
    first.arguments["left"] = 0.25
    changed = engine.execute(initialize_state("Different inputs"), plan)
    assert changed.results[second.id].output.value == 37500.5
    assert result.state.plan.tasks[0].arguments["left"] == 12500


@pytest.mark.parametrize("kind", ["missing", "self", "cycle", "duplicate"])
def test_invalid_graph(kind):
    first, second = task(), task()
    bad = {
        "missing": (uuid4(),), "self": (first.id,),
        "cycle": (second.id,), "duplicate": (),
    }
    first = first.model_copy(update={"dependencies": bad[kind]})
    second = task(id=first.id if kind == "duplicate" else second.id, dependencies=[first.id])
    with pytest.raises(ValidationError):
        state(first, second)


@pytest.mark.parametrize("mode", ["unknown", "unrelated", "field", "private", "type"])
def test_references(mode):
    first, second = calculator_plan().tasks
    registry = build_registry()
    if mode == "private":
        registry = ToolRegistry()
        registry.register(CALCULATOR.model_copy(update={"shareable_fields": ()}), calculate)
    if mode == "unrelated":
        second = second.model_copy(update={"dependencies": ()})
    ref = OutputRef(
        task_id=uuid4() if mode == "unknown" else first.id,
        field="missing" if mode == "field" else "value",
    )
    second.arguments["operation" if mode == "type" else "left"] = ref
    summary = TaskExecutor(registry).execute(state(first, second))
    assert summary.failed == (second.id,)
    assert summary.events[-1].error == (
        "invalid_input" if mode == "type" else "invalid_reference"
    )


@pytest.mark.parametrize("continue_independent", [True, False])
def test_failure_policy(continue_independent):
    bad = task(arguments={"left": 1, "right": 0, "operation": "divide"})
    child = task(dependencies=[bad.id])
    independent = task()
    engine = TaskExecutor(
        build_registry(), policy=ExecutionPolicy(continue_independent=continue_independent)
    )
    summary = engine.execute(state(bad, child, independent))
    assert summary.status == "failed" and summary.failed == (bad.id,)
    assert child.id in summary.blocked and child.id not in summary.results
    assert summary.events[2].error == "dependency"
    assert (independent.id in summary.completed) == continue_independent
    assert summary.results[bad.id].output is None
    assert summary.state.errors[0].category == "validation"


@pytest.mark.parametrize("name, error", [
    ("unknown", "unknown_tool"), ("calculator", "unavailable"),
])
def test_unavailable(name, error):
    registry = ToolRegistry()
    handler = Mock()
    registry.register(CALCULATOR.model_copy(update={"available": False}), handler)
    summary = TaskExecutor(registry).execute(state(task(capability=name)))
    assert summary.events[-1].error == error
    handler.assert_not_called()


def guarded(reviewer=None, policy=None, **kwargs):
    registry = ToolRegistry(reviewer=reviewer)
    handler = Mock(side_effect=calculate)
    registry.register(CALCULATOR.model_copy(update={
        "side_effect": "external_write", "requires_approval": True,
    }), handler)
    return TaskExecutor(registry, policy=policy, **kwargs), handler


def approve(challenge):
    return ApprovalDecision(
        request_id=challenge.invocation.id, decided_by=uuid4(), decision="approved"
    )


def test_pause_bound_resume_and_replay():
    review = Mock(side_effect=approve)
    engine, handler = guarded(review)
    item = task()
    initial = state(item)
    paused = engine.execute(initial)
    assert paused.pending_approvals == (item.id,)
    assert paused.status == "awaiting_approval"
    assert paused.state.approval_status == "pending"
    assert not paused.results
    handler.assert_not_called()
    review.assert_not_called()
    request = paused.state.approval_request
    with pytest.raises(ValueError):
        engine.resume(uuid4(), request.id)
    with pytest.raises(ValueError):
        engine.resume(initial.execution_id, uuid4())
    with pytest.raises(ValueError):
        engine.execute(paused.state)
    paused.state.plan.tasks[0].arguments["left"] = 99
    with pytest.raises(TypeError):
        engine.resume(initial.execution_id, request.id, approved=True)
    done = engine.resume(initial.execution_id, request.id)
    assert done.status == "completed" and done.state.approval_status == "approved"
    assert done.results[item.id].output.value == 3
    assert len(done.state.tool_invocations) == len(done.state.tool_results) == 1
    challenge = review.call_args.args[0]
    assert challenge.invocation.execution_id == initial.execution_id
    assert challenge.invocation.task_id == item.id
    assert challenge.invocation.tool == "calculator"
    assert json.loads(challenge.arguments_json) == item.arguments
    with pytest.raises(ValueError):
        engine.resume(initial.execution_id, request.id)
    handler.assert_called_once()


@pytest.mark.parametrize("review", [
    None, lambda c: "approved", lambda c: {"decision": "approved"},
    lambda c: approve(c).model_copy(update={"decision": "denied"}),
    lambda c: approve(c).model_copy(update={"request_id": uuid4()}),
    lambda c: approve(c).model_copy(update={"decided_at": utc_now() - timedelta(days=1)}),
])
def test_reject_forged_denied_and_stale(review):
    engine, handler = guarded(review)
    first, second = calculator_plan().tasks
    paused = engine.execute(state(first, second)).state
    summary = engine.resume(paused.execution_id, paused.approval_request.id)
    assert summary.blocked == (first.id, second.id)
    assert not summary.pending_approvals
    assert summary.status == "blocked"
    handler.assert_not_called()


def test_second_approval_binds_resolved_value():
    reviewer = Mock(side_effect=approve)
    engine, handler = guarded(reviewer)
    initial = initialize_state("Calculate")
    first = engine.execute(initial, calculator_plan())
    second = engine.resume(initial.execution_id, first.state.approval_request.id)
    assert len(second.completed) == 1 and handler.call_count == 1
    done = engine.resume(initial.execution_id, second.state.approval_request.id)
    assert json.loads(reviewer.call_args.args[0].arguments_json)["left"] == 31250
    assert done.status == "completed" and handler.call_count == 2


def test_expired_review(monkeypatch):
    clock = Mock(return_value=10)
    monkeypatch.setattr(executor.time, "monotonic", clock)
    engine, handler = guarded(approve, policy=ExecutionPolicy(max_seconds=1))
    pause = engine.execute(state(task())).state
    clock.return_value = 12
    result = engine.resume(pause.execution_id, pause.approval_request.id)
    assert result.status == "blocked" and result.events[-1].error == "limit"
    handler.assert_not_called()


def test_limits():
    plan = calculator_plan()
    engine = TaskExecutor(build_registry(), policy=ExecutionPolicy(max_tasks=1))
    with pytest.raises(ValueError):
        engine.execute(initialize_state("Oversized"), plan)
    engine = TaskExecutor(build_registry(), policy=ExecutionPolicy(max_invocations=1))
    summary = engine.execute(initialize_state("Limit"), plan)
    assert summary.completed == (plan.tasks[0].id,)
    assert summary.blocked == (plan.tasks[1].id,)
    assert len(summary.results) == 1


def test_private_failure_and_event_callback(caplog):
    caplog.set_level("INFO")
    registry = ToolRegistry()
    registry.register(CALCULATOR, Mock(side_effect=ValueError("private-error")))
    engine = TaskExecutor(registry, on_event=Mock(side_effect=ValueError("private-data")))
    summary = engine.execute(state(task(description="private-task")))
    assert summary.events[-1].error == "execution_failed"
    assert "private" not in caplog.text + repr(summary)
    assert summary.status == TaskStatus.FAILED


def test_planner_compatibility():
    registry = build_registry()
    client = Mock()
    steps = []
    for i, left in [(1, 2), (2, {"task_id": 1, "field": "value"})]:
        steps.append({
            "id": i, "description": "Add", "capability": "calculator",
            "expected_output": "Sum", "completion_criteria": "Correct sum",
            "requires_approval": False, "dependencies": [] if i == 1 else [1],
            "arguments": [{"name": k, "value": v} for k, v in
                          dict(left=left, right=3, operation="add").items()],
        })
    client.generate_json.return_value = json.dumps({"status": "ready", "tasks": steps})
    plan = TaskPlanner(client).create_plan("Add twice", registry.catalogue())
    summary = TaskExecutor(registry).execute(initialize_state("Add twice"), plan)
    assert [result.output.value for result in summary.results.values()] == [5, 8]


@pytest.fixture
def sdk(monkeypatch):
    settings = Settings(SecretStr("synthetic"), "gemini-test", None, None, None)
    monkeypatch.setattr(llm_client, "load_settings", lambda: settings)
    constructor = Mock()
    monkeypatch.setattr(llm_client.genai, "Client", constructor)
    monkeypatch.setattr(llm_client.time, "sleep", Mock())
    return constructor.return_value.models.generate_content


def test_shared_budget_including_retries(sdk):
    sdk.side_effect = errors.APIError(503, {})
    budget = RequestBudget(2)
    client = llm_client.GeminiClient()
    engine = TaskExecutor(build_registry(client), budget=budget)
    text = task(capability="gemini_text", arguments={"prompt": "Example"})
    summary = engine.execute(state(text))
    assert summary.api_requests == sdk.call_count == budget.used == 2
    assert summary.status == "blocked"
    assert engine.execute(state(task(capability="gemini_text", arguments=text.arguments))).api_requests == 0
    assert sdk.call_count == 2


def test_zero_budget_and_shared_planning(sdk):
    client = llm_client.GeminiClient()
    text = task(capability="gemini_text", arguments={"prompt": "Example"})
    result = TaskExecutor(build_registry(client)).execute(state(text))
    assert result.api_requests == 0 and result.status == "blocked"
    sdk.assert_not_called()
    budget = RequestBudget(1)
    sdk.return_value = types.GenerateContentResponse(
        candidates=[dict(content=dict(parts=[dict(text="ok")]), finish_reason="STOP")]
    )
    with budget.scope():
        assert client.generate_text("Test") == "ok"
    result = TaskExecutor(build_registry(client), budget=budget).execute(state(text))
    assert result.api_requests == 0 and budget.used == sdk.call_count == 1


def test_shared_budget_cannot_override_run_cap(sdk):
    budget = RequestBudget(12)
    sdk.side_effect = errors.APIError(503, {})
    engine = TaskExecutor(
        build_registry(llm_client.GeminiClient()), budget=budget,
        policy=ExecutionPolicy(max_api_requests=1),
    )
    summary = engine.execute(state(task(
        capability="gemini_text", arguments={"prompt": "Example"}
    )))
    assert summary.api_requests == sdk.call_count == budget.used == 1


def test_approved_provider_never_retries(sdk):
    sdk.side_effect = errors.APIError(503, {})
    registry = ToolRegistry(reviewer=approve)
    client = llm_client.GeminiClient()
    spec = build_registry(client).lookup("gemini_text")
    registry.register(spec, lambda inputs: {"text": client.generate_text(inputs.prompt)})
    engine = TaskExecutor(registry, policy=ExecutionPolicy(max_api_requests=3))
    paused = engine.execute(state(task(
        capability="gemini_text", requires_approval=True, arguments={"prompt": "Test"}
    ))).state
    sdk.assert_not_called()
    result = engine.resume(paused.execution_id, paused.approval_request.id)
    assert result.status == "failed"
    assert result.api_requests == sdk.call_count == 1


@pytest.mark.parametrize("key", ["api_key", "auth_token", "credentials", "password"])
def test_no_credential_arguments(key):
    with pytest.raises(ValidationError):
        task(arguments={key: "synthetic"})


def test_legacy_does_not_invent_arguments():
    legacy = task(arguments={})
    result = TaskExecutor(build_registry()).execute(state(legacy))
    assert result.status == "failed"
    assert result.events[-1].error == "invalid_input"
