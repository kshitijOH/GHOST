"""Offline LangGraph tests. Only provider, reviewer and fault fixtures are mocked."""

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.genai import errors, types
from langgraph.graph.state import CompiledStateGraph
from pydantic import SecretStr

from ghost.config import Settings
from ghost.core import executor, llm_client
from ghost.core.executor import ExecutionPolicy
from ghost.core.models import ApprovalDecision, ExecutionPlan, OutputRef
from ghost.core.planner import TaskPlanner
from ghost.core.recovery import RecoveryPolicy
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import CALCULATOR, build_registry, calculate
from ghost.tools.registry import ToolRegistry
from scripts.demo_executor import calculator_plan


def single(**changes):
    first = calculator_plan().tasks[0]
    return ExecutionPlan(tasks=[first.model_copy(update=changes)])


def local(**kwargs):
    return GhostWorkflow(build_registry(), **kwargs)


def test_compiled_topology():
    graph = local()
    assert isinstance(graph._graph, CompiledStateGraph)
    assert "coordinate -.-> execute_task" in graph.mermaid()
    assert "approval --> resume_task" in graph.mermaid()
    assert "failure --> finalise" in graph.mermaid()


@pytest.mark.parametrize("invalid", ["", "  ", None, 42, "password=synthetic"])
def test_objective_fails_before_planner(invalid):
    planner = Mock()
    result = local(planner=planner).run(invalid)
    assert result.status == "failed" and result.error == "invalid_objective"
    assert result.nodes == ("validate_objective", "failure", "finalise")
    assert result.state is None and not result.events
    assert "synthetic" not in repr(result)
    planner.create_plan.assert_not_called()


def test_supplied_dependencies_stream_and_deduplication():
    planner = Mock()
    graph = local(planner=planner)
    plan = calculator_plan()
    events = []
    result = graph.run("Add and double", plan=plan, on_event=events.append)
    assert result.status == "completed" and result.plan_source == "supplied"
    assert result.nodes == (
        "validate_objective", "validate_plan", "execute_task", "coordinate",
        "execute_task", "coordinate", "finalise",
    )
    assert result.api_requests == 0 and result.iterations == 2
    assert result.summary.state == result.state
    assert result.summary.verified == tuple(t.id for t in plan.tasks)
    values = [item.output.value for item in result.summary.results.values()]
    assert values == [31250, 62500]
    assert tuple(events) == result.events == tuple(result.state.execution_events)
    assert [e.verification_status for e in events] == [
        "not_applicable", "passed", "not_applicable", "passed"
    ]
    assert result.state.final_result.status == "completed"
    with pytest.raises(ValueError):
        graph.run("Replay", execution_id=result.execution_id, plan=plan)
    planner.create_plan.assert_not_called()


@pytest.mark.parametrize("bad", [
    {}, {"tasks": []}, {"tasks": [{"description": "No tool"}]},
    single(capability="unregistered"), single(status="completed"),
    single(arguments={}), single(arguments={"untrusted": True}),
    {"tasks": [
        {"description": "Missing dependency", "dependencies": [str(uuid4())]},
    ]},
])
def test_invalid_plan(bad):
    result = local().run("Calculate", plan=bad)
    assert result.error == "invalid_plan"
    assert not result.events and result.state.status == "failed"
    assert result.nodes[-2:] == ("failure", "finalise")


def test_preflight_fails_before_any_tools():
    first, second = calculator_plan().tasks
    unknown = second.model_copy(update={"capability": "unknown"})
    plan = ExecutionPlan(tasks=[first, unknown])
    result = local().run("Calculate", plan=plan)
    assert not result.events and result.error == "invalid_plan"
    assert local(policy=ExecutionPolicy(max_tasks=1)).run(
        "Calculate", plan=calculator_plan()
    ).error == "task_limit"


def test_bad_division_failure_propagates():
    first, second = calculator_plan().tasks
    invalid = first.model_copy(update={
        "arguments": {"left": 3, "operation": "divide", "right": 0},
    })
    result = local().run("Divide", plan=ExecutionPlan(tasks=[invalid, second]))
    assert result.status == "failed" and result.nodes[-2:] == ("failure", "finalise")
    assert result.summary.failed == (first.id,)
    assert result.summary.blocked == (second.id,)
    assert second.id not in result.summary.results
    assert result.summary.recovery_required == (first.id,)


def test_iteration_limit_preserves_partial_outputs():
    graph = local(max_iterations=1)
    plan = calculator_plan()
    result = graph.run("Calculate", plan=plan)
    assert result.status == "partial" and result.error == "iteration_limit"
    assert result.iterations == 1 and result.nodes.count("execute_task") == 1
    assert result.summary.verified == (plan.tasks[0].id,)
    assert result.summary.blocked == (plan.tasks[1].id,)
    assert len(result.summary.results) == 1


def test_full_default_iteration_window():
    tasks = [single().tasks[0] for _ in range(10)]
    result = local().run("Calculate", plan=ExecutionPlan(tasks=tasks))
    assert result.status == "completed" and result.iterations == 10
    assert len(result.summary.verified) == 10


def test_invocation_cutoff_and_semantic_review():
    blocked = local(policy=ExecutionPolicy(max_invocations=0)).run("Add", plan=single())
    assert blocked.status == "blocked" and not blocked.summary.results
    result = local().run("Assess", plan=single(checks={"semantic_review": True}))
    assert result.status == "inconclusive" and result.summary.inconclusive
    assert not result.summary.verified


def controlled(handler, reviewer=None, **kwargs):
    registry = ToolRegistry(reviewer=reviewer)
    registry.register(CALCULATOR, handler)
    return GhostWorkflow(registry, **kwargs)


def test_wrong_result_blocks_next_task():
    handler = Mock(return_value={"value": 999})
    result = controlled(handler).run("Calculate", plan=calculator_plan())
    assert result.status == "failed" and result.summary.unverified
    assert result.events[1].error == "wrong_value"
    handler.assert_called_once()


def test_permanent_failure_not_repeated_or_leaked(caplog):
    handler = Mock(side_effect=RuntimeError("private failure"))
    result = controlled(handler).run("private objective", plan=single())
    assert result.status == "failed"
    assert "private" not in repr(result) + caplog.text + repr(result.events)
    handler.assert_called_once()


def test_recovery_not_multiplied_by_graph(monkeypatch):
    monkeypatch.setattr(executor.time, "sleep", Mock())
    handler = Mock(side_effect=ConnectionError())
    graph = controlled(handler, recovery=RecoveryPolicy(max_total=1))
    result = graph.run("Calculate", plan=calculator_plan())
    assert result.status == "failed" and handler.call_count == 2
    assert result.state.retry_counts["execution"] == 1
    assert result.events[-2].recovery_decision == "exhausted"
    assert result.summary.blocked


def test_correction_stays_in_executor():
    plan = single(arguments={"operation": "ADD", "left": 5, "right": 1})
    result = local().run("Add", plan=plan)
    assert result.iterations == 1 and len(result.state.tool_results) == 2
    assert result.summary.recovered == result.summary.verified == (plan.tasks[0].id,)


def review(challenge, choice="approved"):
    return ApprovalDecision(
        request_id=challenge.invocation.id, decision=choice, decided_by=uuid4()
    )


def test_controlled_local_interrupt_checkpoint_resume_and_replay():
    handler = Mock(side_effect=calculate)
    reviewer = Mock(side_effect=review)
    graph = controlled(handler, reviewer)
    first, second = calculator_plan().tasks
    second = second.model_copy(update={"requires_approval": True})
    initial = graph.run("Review double", plan=ExecutionPlan(tasks=[first, second]))
    assert initial.status == "awaiting_approval" and handler.call_count == 1
    reviewer.assert_not_called()
    key = initial.execution_id
    config = {"configurable": {"thread_id": str(key)}}
    assert graph._graph.get_state(config).interrupts
    request = initial.state.approval_request.id
    with pytest.raises(ValueError):
        graph.resume(uuid4(), request)
    with pytest.raises(ValueError):
        graph.resume(key, uuid4())
    with pytest.raises(TypeError):
        graph.resume(key, request, approved=True)
    initial.summary.state.plan.tasks[1].arguments["right"] = 9
    initial.state.plan.tasks[1].arguments["right"] = 12
    events = []
    result = graph.resume(key, request, on_event=events.append)
    assert result.status == "completed" and result.iterations == 2
    assert result.summary.results[second.id].output.value == 62500
    assert [event.status for event in events] == ["running", "completed"]
    assert result.summary.verified == (first.id, second.id)
    assert result.nodes.count("approval") == result.nodes.count("resume_task") == 1
    assert handler.call_count == 2 and reviewer.call_count == 1
    challenge = reviewer.call_args.args[0]
    assert challenge.invocation.execution_id == key
    assert json.loads(challenge.arguments_json)["left"] == 31250
    with pytest.raises(ValueError):
        graph.resume(key, request)
    assert not graph._graph.get_state(config).values


@pytest.mark.parametrize("reviewer", [
    None, lambda c: "approved", lambda c: review(c, "denied"),
    lambda c: review(c).model_copy(update={"request_id": uuid4()}),
])
def test_denied_or_forged_review(reviewer):
    handler = Mock()
    graph = controlled(handler, reviewer)
    paused = graph.run("Review", plan=single(requires_approval=True))
    done = graph.resume(paused.execution_id, paused.state.approval_request.id)
    assert done.status == "blocked" and done.events[-1].error == "approval_required"
    handler.assert_not_called()


def test_two_interrupts_require_distinct_decisions():
    handler = Mock(side_effect=calculate)
    graph = controlled(handler, review)
    tasks = [
        t.model_copy(update={"requires_approval": True}) for t in calculator_plan().tasks
    ]
    first = graph.run("Review", plan=ExecutionPlan(tasks=tasks))
    second = graph.resume(first.execution_id, first.state.approval_request.id)
    assert second.status == "awaiting_approval" and handler.call_count == 1
    with pytest.raises(ValueError):
        graph.resume(first.execution_id, first.state.approval_request.id)
    done = graph.resume(second.execution_id, second.state.approval_request.id)
    assert done.status == "completed" and handler.call_count == 2


def test_observer_cannot_trigger_side_effects_twice():
    handler = Mock(side_effect=calculate)
    observer = Mock(side_effect=ValueError("observer failed"))
    result = controlled(handler).run("Add", plan=single(), on_event=observer)
    assert result.status == "completed"
    handler.assert_called_once()


@pytest.fixture
def sdk(monkeypatch):
    settings = Settings(SecretStr("synthetic"), "gemini-test", None, None, None)
    monkeypatch.setattr(llm_client, "load_settings", lambda: settings)
    constructor = Mock()
    monkeypatch.setattr(llm_client.genai, "Client", constructor)
    return constructor.return_value.models.generate_content


def response(content):
    return types.GenerateContentResponse(
        candidates=[
            dict(content=dict(parts=[dict(text=content)]), finish_reason="STOP")
        ]
    )


def proposal(tool="calculator"):
    args = {"operation": "add", "left": 2, "right": 3}
    if tool == "gemini_text":
        args = {"prompt": "Example"}
    return response(json.dumps({"status": "ready", "tasks": [{
        "id": 1, "description": "Generate", "capability": tool,
        "arguments": [{"name": k, "value": v} for k, v in args.items()],
        "dependencies": [], "expected_output": "Output",
        "completion_criteria": "Correct", "requires_approval": False,
    }]}))


def planning_graph(limit):
    client = llm_client.GeminiClient()
    return GhostWorkflow(
        build_registry(client), planner=TaskPlanner(client),
        policy=ExecutionPolicy(max_api_requests=limit),
    )


def test_offline_mock_sdk_planning_real_calculator(sdk):
    sdk.return_value = proposal()
    result = planning_graph(1).run("Add 2 and 3")
    assert result.plan_source == "planner" and result.status == "completed"
    assert result.nodes[:3] == ("validate_objective", "plan", "validate_plan")
    assert result.api_requests == sdk.call_count == 1
    assert next(iter(result.summary.results.values())).output.value == 5


def test_offline_invalid_structured_plan(sdk):
    sdk.return_value = response("{}")
    result = planning_graph(5).run("Plan")
    assert result.error == "invalid_plan" and result.status == "failed"
    assert result.api_requests == sdk.call_count == 2
    assert "execute_task" not in result.nodes


def test_no_planning_budget(sdk):
    result = planning_graph(0).run("Plan")
    assert result.error == "api_budget" and result.api_requests == 0
    sdk.assert_not_called()


def test_shared_budget_limits_planner_repair(sdk):
    sdk.return_value = response("{}")
    result = planning_graph(1).run("Plan")
    assert result.error == "api_budget" and result.api_requests == sdk.call_count == 1


def test_planning_and_execution_share_allowance(sdk):
    sdk.return_value = proposal("gemini_text")
    result = planning_graph(1).run("Write")
    assert result.status == "blocked" and result.api_requests == sdk.call_count == 1
    assert result.events[-1].error == "limit"


def test_offline_provider_failure(sdk):
    sdk.side_effect = errors.APIError(401, {"message": "private"})
    result = planning_graph(3).run("Plan")
    assert result.error == "planning_provider_error" and not result.events
    sdk.assert_called_once()


def test_bad_reference_rejected_before_dispatch():
    first, second = calculator_plan().tasks
    second.arguments["left"] = OutputRef(task_id=first.id, field="private")
    result = local().run("Calculate", plan=ExecutionPlan(tasks=[first, second]))
    assert result.error == "invalid_plan" and result.iterations == 0


def test_expired_interrupt_does_not_reach_reviewer(monkeypatch):
    clock = Mock()
    clock.monotonic.return_value = 5
    monkeypatch.setattr(executor, "time", clock)
    handler, reviewer = Mock(), Mock()
    graph = controlled(handler, reviewer, policy=ExecutionPolicy(max_seconds=2))
    paused = graph.run("Local review", plan=single(requires_approval=True))
    clock.monotonic.return_value = 9
    result = graph.resume(paused.execution_id, paused.state.approval_request.id)
    assert result.status == "blocked" and result.events[-1].error == "limit"
    handler.assert_not_called()
    reviewer.assert_not_called()


def test_api_and_recovery_budgets_survive_graph_loop(sdk, monkeypatch):
    monkeypatch.setattr(executor.time, "sleep", Mock())
    sdk.side_effect = [proposal("gemini_text"), errors.APIError(503, {})]
    result = planning_graph(2).run("Generate")
    assert result.api_requests == sdk.call_count == 2
    assert result.status == "blocked"
    assert result.events[-1].recovery_decision == "exhausted"


def test_no_planner_and_no_plan():
    result = local().run("Calculate")
    assert result.error == "planner_unavailable" and result.plan_source == "none"


def test_observer_sees_live_progress_before_second_task():
    history = []

    def calculator(inputs):
        history.append(inputs.operation)
        return calculate(inputs)

    result = controlled(calculator).run(
        "Calculate", plan=calculator_plan(),
        on_event=lambda event: history.append(event.status.value),
    )
    assert result.status == "completed"
    assert history.index("completed") < history.index("multiply")


def test_planner_repair_count_retained(sdk):
    sdk.side_effect = [response("{}"), proposal()]
    result = planning_graph(2).run("Add 2 and 3")
    assert result.status == "completed"
    assert result.state.retry_counts["planning"] == 1
    assert result.api_requests == 2


def test_independent_continuation_is_partial():
    first = single(arguments={"operation": "divide", "left": 1, "right": 0})
    second = single()
    graph = local(policy=ExecutionPolicy(continue_independent=True))
    result = graph.run(
        "Two calculations", plan=ExecutionPlan(tasks=first.tasks + second.tasks)
    )
    assert result.status == "partial"
    assert result.summary.failed == (first.tasks[0].id,)
    assert result.summary.verified == (second.tasks[0].id,)
