"""Offline verification and recovery tests with controlled provider failures."""

from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.genai import errors, types
from pydantic import SecretStr, ValidationError

from ghost.config import Settings
from ghost.core import llm_client
from ghost.core.budget import RequestBudget
from ghost.core.executor import ExecutionPolicy, TaskExecutor
from ghost.core.models import (
    ApprovalDecision, ExecutionPlan, OutputChecks, OutputRef, Task, VerificationResult,
)
from ghost.core.recovery import RecoveryPolicy
from ghost.core.state import AgentState, initialize_state
from ghost.core.verifier import ResultVerifier
from ghost.tools.builtin import (
    CALCULATOR, TEXT_SPEC, CalculationResult, build_registry, calculate,
)
from ghost.tools.registry import ToolRegistry
from scripts.demo_executor import calculator_plan


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("ghost.core.executor.time.sleep", Mock())


def arithmetic(operation="add", left=2, right=3, **kwargs):
    return Task(
        description="Arithmetic", capability="calculator",
        arguments=dict(operation=operation, left=left, right=right),
        requires_approval=False, **kwargs,
    )


def text_task(**checks):
    return Task(
        description="Generate text", capability="gemini_text",
        arguments={"prompt": "private prompt"}, requires_approval=False,
        checks=OutputChecks(**checks),
    )


def run(*tasks, registry=None, **options):
    engine = TaskExecutor(registry or build_registry(), **options)
    return engine.execute(initialize_state("Offline test"), ExecutionPlan(tasks=tasks))


def injected(handler, spec=CALCULATOR, reviewer=None):
    registry = ToolRegistry(reviewer=reviewer)
    registry.register(spec, handler)
    return registry


@pytest.mark.parametrize("op,a,b", [
    ("add", 0.1, 0.2), ("subtract", 2**60, 1), ("multiply", -3, 0.5),
    ("divide", 2, 3), ("multiply", 1e-30, 1e-10),
])
def test_arithmetic_evidence(op, a, b):
    task = arithmetic(op, a, b)
    summary = run(task)
    proof, = summary.state.verifications
    assert proof.status == "passed" and proof.passed
    assert summary.executed == summary.verified == (task.id,)
    assert proof.evidence_refs == (summary.results[task.id].result.output_ref,)
    assert proof.invocation_id == summary.results[task.id].invocation.id
    with pytest.raises(ValidationError):
        summary.state.updated(verifications=[
            proof.model_copy(update={"evidence_refs": (uuid4(),)})
        ])


def test_wrong_arithmetic_never_flows_to_dependent_task():
    first, second = calculator_plan().tasks
    handler = Mock(return_value={"value": 31251})
    summary = run(first, second, registry=injected(handler))
    assert summary.executed == summary.failed == summary.unverified == (first.id,)
    assert summary.results[first.id].result.success
    assert summary.blocked == (second.id,) and not summary.verified
    assert summary.recovery_required == (first.id,)
    statuses = [v.status for v in summary.state.verifications]
    assert statuses == ["failed", "not_applicable"]
    assert summary.events[1].error == "wrong_value"
    assert summary.events[1].failure_category == "output_validation"
    handler.assert_called_once()


@pytest.mark.parametrize("bad", [None, {}, {"value": "5"}, {"value": float("inf")}])
def test_malformed_tool_output(bad):
    handler = Mock(return_value=bad)
    result = run(arithmetic(), registry=injected(handler))
    assert result.events[-1].error == "invalid_output"
    assert result.status == "failed" and not result.executed
    assert result.state.verifications[0].status == "failed"
    handler.assert_called_once()


def test_independent_revalidation_of_evidence():
    registry = build_registry()
    task = arithmetic()
    args = task.arguments
    result = registry.invoke("calculator", args, execution_id=uuid4(), task_id=task.id)
    verifier = ResultVerifier(registry)
    missing = replace(result, output=None)
    assert verifier.verify(task, args, missing).reason == "empty_output"
    malformed = CalculationResult.model_construct(value="5")
    bad = replace(result, output=malformed)
    assert verifier.verify(task, args, bad).reason == "invalid_output"
    wrong = verifier.verify(task, args, result, execution_id=uuid4())
    assert wrong.reason == "mismatched_result"
    dep = uuid4()
    dependent = task.model_copy(update={"dependencies": (dep,)})
    proof = VerificationResult(task_id=dep, passed=False)
    checked = verifier.verify(dependent, args, result, dependencies={dep: proof})
    assert checked.reason == "dependency"


@pytest.mark.parametrize("checks, value, status", [
    ({}, "some text", "inconclusive"),
    ({"required_fields": ["summary"]}, "some text", "failed"),
    ({"min_text_length": 5}, "abc", "failed"),
    ({"min_text_length": 5}, "abcde", "passed"),
    ({"expected_values": {"text": "exact"}}, "different", "failed"),
    ({"required_json_fields": ["a"]}, '{"b":1}', "failed"),
    ({"required_json_fields": ["a"]}, '{"a":" "}', "failed"),
    ({"required_json_fields": ["a"]}, '[]', "failed"),
    ({"required_json_fields": ["a"]}, '{"a":0}', "passed"),
    ({"semantic_review": True, "min_text_length": 3}, "abc", "inconclusive"),
    ({}, "  ", "failed"),
])
def test_text_checks_are_structural_only(checks, value, status):
    item = text_task(**checks)
    handler = Mock(return_value={"text": value})
    result = run(
        item, registry=injected(handler, TEXT_SPEC),
        policy=ExecutionPolicy(max_api_requests=3),
    )
    assert result.events[-1].verification_status == status
    if status == "inconclusive":
        assert result.inconclusive == result.unverified == (item.id,)
        assert result.recovery_required == result.blocked == (item.id,)
    assert result.api_requests == 1  # reserved by mock provider
    handler.assert_called_once()


def test_expected_value_and_semantic_guard():
    item = arithmetic(checks={"expected_values": {"value": 6}})
    result = run(item)
    assert result.executed == result.failed and result.events[-1].error == "wrong_value"
    other = arithmetic(checks={"semantic_review": True})
    dependent = arithmetic(
        left=OutputRef(task_id=other.id, field="value"), dependencies=(other.id,)
    )
    result = run(other, dependent)
    assert result.inconclusive == (other.id,)
    assert result.blocked == (other.id, dependent.id)
    assert dependent.id not in result.results


def test_offline_transient_fault_injection(caplog):
    """Test-only connection failure followed by the genuine local arithmetic handler."""
    caplog.set_level("INFO")
    calls = []

    def controlled_fault(inputs):
        calls.append(inputs)
        if len(calls) == 1:
            raise ConnectionError("private synthetic error")
        return calculate(inputs)

    events = []
    task = arithmetic()
    result = run(task, registry=injected(controlled_fault), on_event=events.append)
    assert len(calls) == 2 and calls[0] == calls[1]
    assert result.results[task.id].output.value == 5
    assert result.verified == result.recovered == (task.id,)
    assert result.state.recovery_counts == {task.id: 1}
    assert result.state.retry_counts["execution"] == 1
    assert [e.recovery_decision for e in events] == ["none", "retry", "recovered"]
    assert events[1].recovery_attempt == 1 and events[1].failure_category == "temporary"
    assert [p.status for p in result.state.verifications] == ["failed", "passed"]
    assert [r.success for r in result.state.tool_results] == [False, True]
    assert result.state.execution_events == events
    assert AgentState.model_validate_json(result.state.snapshot()) == result.state
    assert "private" not in caplog.text + result.state.snapshot()
    assert result.api_requests == 0


def test_case_only_correction_and_no_guessing():
    task = arithmetic("ADD")
    result = run(task)
    assert result.recovered == (task.id,)
    assert result.results[task.id].output.value == 5
    assert result.events[1].recovery_decision == "correct"
    assert result.state.plan.tasks[0].arguments["operation"] == "ADD"
    for bad in [arithmetic("plus"), arithmetic("DIVIDE", 9, 0), arithmetic("ADD", "2")]:
        failed = run(bad)
        assert failed.recovery_required == (bad.id,)
        assert not failed.state.recovery_counts
        assert len(failed.state.tool_results) == 1


@pytest.mark.parametrize("error, category", [
    (PermissionError(), "authentication"), (RuntimeError(), "permanent"),
])
def test_permanent_failure(error, category):
    handler = Mock(side_effect=error)
    result = run(arithmetic(), registry=injected(handler))
    handler.assert_called_once()
    assert result.events[-1].failure_category == category
    assert result.events[-1].recovery_decision == "stop"


def test_task_and_global_limits():
    handler = Mock(side_effect=TimeoutError())
    first, second = arithmetic(), arithmetic()
    result = run(
        first, second, registry=injected(handler), recovery=RecoveryPolicy(max_total=3),
        policy=ExecutionPolicy(continue_independent=True),
    )
    assert result.state.recovery_counts == {first.id: 2, second.id: 1}
    assert handler.call_count == 5 and result.failed == (first.id, second.id)
    assert result.events[-1].recovery_decision == "exhausted"
    assert not result.recovered


def test_invocation_limit_includes_all_attempts():
    handler = Mock(side_effect=TimeoutError())
    result = run(
        arithmetic(), registry=injected(handler),
        policy=ExecutionPolicy(max_invocations=2)
    )
    assert handler.call_count == len(result.state.tool_results) == 2
    assert result.status == "blocked"
    assert result.events[-1].recovery_decision == "exhausted"


def test_approved_uncertain_write_never_retried():
    handler = Mock(side_effect=TimeoutError())
    spec = CALCULATOR.model_copy(update={
        "side_effect": "external_write", "requires_approval": True,
    })
    reviewer = Mock(side_effect=lambda c: ApprovalDecision(
        request_id=c.invocation.id, decided_by=uuid4(), decision="approved"
    ))
    engine = TaskExecutor(injected(handler, spec, reviewer))
    pending = engine.execute(
        initialize_state("Review"), ExecutionPlan(tasks=[arithmetic()])
    )
    assert pending.pending_approvals and not pending.results
    ids = pending.state.execution_id, pending.state.approval_request.id
    final = engine.resume(*ids)
    assert final.state.approval_status == "approved" and final.failed
    assert final.events[-1].recovery_decision == "stop"
    assert not final.state.recovery_counts
    with pytest.raises(ValueError):
        engine.resume(*ids)
    handler.assert_called_once()
    reviewer.assert_called_once()


def test_reviewed_invalid_argument_does_not_change():
    item = arithmetic("ADD").model_copy(update={"requires_approval": True})
    summary = run(item)
    assert summary.failed and not summary.recovered and not summary.results
    assert summary.state.plan.tasks[0].arguments["operation"] == "ADD"


@pytest.fixture
def sdk(monkeypatch):
    settings = Settings(SecretStr("synthetic"), "gemini-test", None, None, None)
    monkeypatch.setattr(llm_client, "load_settings", lambda: settings)
    constructor = Mock()
    monkeypatch.setattr(llm_client.genai, "Client", constructor)
    return constructor.return_value.models.generate_content


@pytest.mark.parametrize("code, category", [
    (401, "authentication"), (403, "authentication"), (404, "unsupported"),
    (429, "quota"), (400, "permanent"),
])
def test_offline_terminal_provider_errors(sdk, code, category):
    sdk.side_effect = errors.APIError(code, {"message": "daily quota"})
    result = run(
        text_task(), registry=build_registry(llm_client.GeminiClient()),
        budget=RequestBudget(9),
    )
    assert result.events[-1].failure_category == category
    assert result.api_requests == sdk.call_count == 1
    assert not result.recovered


@pytest.mark.parametrize(
    "client_limit, cap, expected", [(1, 6, 1), (3, 6, 3), (3, 2, 2)]
)
def test_offline_no_retry_multiplication(sdk, client_limit, cap, expected):
    sdk.side_effect = errors.APIError(503, {})
    shared = RequestBudget(cap)
    result = run(
        text_task(),
        registry=build_registry(llm_client.GeminiClient(max_attempts=client_limit)),
        budget=shared, recovery=RecoveryPolicy(max_per_task=6),
    )
    assert result.api_requests == sdk.call_count == shared.used == expected
    assert result.events[-1].recovery_decision == "exhausted"


def test_offline_provider_recovery_and_budget(sdk):
    sdk.side_effect = [
        errors.APIError(503, {}),
        types.GenerateContentResponse(
            candidates=[
                dict(content=dict(parts=[dict(text="ok")]), finish_reason="STOP")
            ]
        ),
    ]
    shared = RequestBudget(2)
    item = text_task(expected_values={"text": "ok"})
    result = run(
        item, registry=build_registry(llm_client.GeminiClient()), budget=shared
    )
    assert result.recovered == result.verified == (item.id,)
    assert result.api_requests == shared.used == sdk.call_count == 2


def test_substituted_operands_fail_even_if_arithmetic_matches():
    registry = build_registry()
    original = arithmetic()
    changed = dict(original.arguments, left=10)
    outcome = registry.invoke(
        "calculator", changed, execution_id=uuid4(), task_id=original.id
    )
    proof = ResultVerifier(registry).verify(original, changed, outcome)
    assert not proof.passed and proof.reason == "mismatched_result"


def test_recovery_does_not_repeat_completed_tasks():
    first, second = calculator_plan().tasks
    seen = []

    def controlled_fault(inputs):
        seen.append(inputs.operation)
        if len(seen) == 2:
            raise TimeoutError()
        return calculate(inputs)

    result = run(first, second, registry=injected(controlled_fault))
    assert seen == ["add", "multiply", "multiply"]
    assert result.recovered == (second.id,)
    assert result.verified == (first.id, second.id)


def test_denial_preserved_without_recovery():
    handler = Mock()
    reviewer = Mock(side_effect=lambda c: ApprovalDecision(
        request_id=c.invocation.id, decided_by=uuid4(), decision="denied"
    ))
    engine = TaskExecutor(injected(handler, reviewer=reviewer))
    item = arithmetic().model_copy(update={"requires_approval": True})
    paused = engine.execute(initialize_state("Review"), ExecutionPlan(tasks=[item]))
    result = engine.resume(paused.state.execution_id, paused.state.approval_request.id)
    assert result.state.approval_status == "denied"
    assert result.events[-1].failure_category == "approval"
    assert result.events[-1].recovery_decision == "stop"
    assert not result.state.recovery_counts
    handler.assert_not_called()
