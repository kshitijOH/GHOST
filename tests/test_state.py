"""Offline state validation and JSON compatibility checks."""

import json
from datetime import UTC, datetime, timedelta
from typing import get_type_hints
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from ghost.core import models as m
from ghost.core.state import AgentState, initialize_state


@pytest.mark.parametrize("text", ["", "   ", None, 12, "x" * 4001])
def test_bad_objective(text):
    with pytest.raises(ValidationError):
        initialize_state(text)


def test_fresh_state():
    objective = m.UserObjective(text="  Prepare a report  ", user_id=uuid4())
    first, second = initialize_state(objective), initialize_state(objective)
    assert first.objective.text == "Prepare a report"
    assert first.objective.user_id == objective.user_id
    assert first.execution_id != second.execution_id
    assert isinstance(first.execution_id, UUID) and first.execution_id.version == 4
    assert first.created_at == first.updated_at
    assert first.created_at.tzinfo == UTC
    assert first.plan is first.current_task_id is first.final_result is None
    assert first.status == "pending"
    assert first.approval_status == "not_requested"
    for name, value in first:
        if isinstance(value, (list, dict)):
            assert value is not getattr(second, name)
    first.logs.append(m.LogEntry(event="execution_created"))
    first.retry_counts["execution"] += 1
    assert not second.logs
    assert second.retry_counts == dict(planning=0, execution=0, verification=0)
    assert set(AgentState.model_fields) <= get_type_hints(AgentState).keys()


@pytest.mark.parametrize("status", [
    "pending", "running", "completed", "failed", "blocked", "awaiting_approval"
])
def test_lifecycle(status):
    task = m.Task(description="Write report", status=status)
    assert task.status is m.TaskStatus(status)
    assert task.id != m.Task(description="Write report").id


@pytest.mark.parametrize("field, value", [
    ("status", "ready"), ("execution_id", "invalid"), ("current_task_id", uuid4()),
    ("created_at", datetime(2020, 1, 1)), ("approval_status", "approved"),
    ("status", "awaiting_approval"), ("logs", [{"event": "arbitrary text"}]),
    ("tool_results", [{"invocation_id": uuid4(), "success": True}]),
    ("errors", [{"category": "timeout", "message": "raw exception"}]),
    ("credentials", {}), ("api_key", "synthetic"),
])
def test_invalid_state(field, value):
    data = initialize_state("Test").model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        AgentState.model_validate(data)


@pytest.mark.parametrize("bad", [-1, 1.2, True, "2"])
def test_retry_counts(bad):
    state = initialize_state("Test")
    state.retry_counts["planning"] = bad
    with pytest.raises(ValidationError):
        state.snapshot()


def test_snapshot_rejects_unvalidated_log():
    state = initialize_state("Test")
    state.logs.append({"event": "task_started", "message": "private"})
    with pytest.raises(ValidationError):
        state.snapshot()


def test_time_validation():
    state = initialize_state("Test")
    with pytest.raises(ValidationError):
        AgentState.model_validate(dict(state) | {
            "updated_at": state.created_at - timedelta(seconds=1)
        })
    log = m.LogEntry(event="execution_created", timestamp="2026-12-01T05:30:00+05:30")
    assert log.timestamp == datetime(2026, 12, 1, tzinfo=UTC)
    assert log.timestamp.tzinfo == UTC


def test_atomic_updates_and_task_links():
    state = initialize_state("Test")
    task = m.Task(description="Research", status="completed")
    with pytest.raises(ValidationError):
        m.ExecutionPlan(tasks=[task, task])
    with pytest.raises(ValidationError):
        m.ExecutionPlan(tasks=[])
    plan = m.ExecutionPlan(tasks=[task])
    for ids in ([], [task.id, task.id], [uuid4()]):
        with pytest.raises(ValidationError):
            state.updated(plan=plan, completed_task_ids=ids)
    with pytest.raises(ValueError):
        state.updated(execution_id=uuid4())
    assert state.plan is None and not state.completed_task_ids
    new = state.updated(plan=plan, completed_task_ids=[task.id])
    assert new.updated_at >= state.updated_at
    assert new.execution_id == state.execution_id and new.logs is not state.logs
    with pytest.raises(ValidationError):
        new.updated(current_task_id=task.id)


@pytest.mark.parametrize("value", [
    "token=synthetic", "Authorization: synthetic", "Bearer synthetic",
    "GEMINI_API_KEY=synthetic", "password: synthetic",
    "https://user:synthetic@example.invalid",
])
def test_reject_credential_patterns(value):
    with pytest.raises(ValidationError) as error:
        initialize_state(value)
    assert "synthetic" not in str(error.value)


@pytest.mark.parametrize(
    "name", ["../a.pdf", "/a.pdf", "a.exe", "a/b.xlsx", "a\\b.docx"]
)
def test_unsafe_artifacts(name):
    with pytest.raises(ValidationError):
        m.Artifact(task_id=uuid4(), filename=name, size_bytes=1)


def test_invalid_records():
    with pytest.raises(ValidationError):
        m.Task(description="Test", status="finished")
    with pytest.raises(ValidationError):
        m.Artifact(task_id=uuid4(), filename="a.pdf", size_bytes=-1)
    with pytest.raises(ValidationError):
        m.VerificationResult(task_id=uuid4(), passed=True)
    with pytest.raises(ValidationError):
        m.ToolResult(invocation_id=uuid4(), success="yes")
    with pytest.raises(ValidationError):
        m.FinalResult(status="running", summary="Pending")


def test_full_round_trip_and_approval_links():
    user = uuid4()
    state = initialize_state(m.UserObjective(text="Prepare report", user_id=user))
    task = m.Task(description="Write report", status="awaiting_approval")
    call = m.ToolInvocation(task_id=task.id, tool="write_report", input_ref=uuid4())
    request = m.ApprovalRequest(
        invocation_id=call.id, action="Write", target="report.pdf",
        content_ref=call.input_ref,
    )
    waiting = state.updated(
        plan=m.ExecutionPlan(tasks=[task]), current_task_id=task.id,
        tool_invocations=[call], approval_request=request,
        approval_status="pending", status="awaiting_approval",
    )
    decision = m.ApprovalDecision(
        request_id=request.id, decided_by=user, decision="approved"
    )
    with pytest.raises(ValidationError):
        waiting.updated(
            approval_decision=decision.model_copy(update={"request_id": uuid4()}),
            approval_status="approved", status="running",
        )
    with pytest.raises(ValidationError):
        altered = request.model_copy(update={"content_ref": uuid4()})
        waiting.updated(approval_request=altered)
    denied = waiting.updated(
        approval_decision=m.ApprovalDecision(
            request_id=request.id, decided_by=user, decision="denied"
        ),
        approval_status="denied", status="blocked",
    )
    assert AgentState.model_validate_json(denied.snapshot()) == denied
    with pytest.raises(ValidationError):
        denied.updated(approval_status="approved")
    with pytest.raises(ValidationError):
        waiting.updated(tool_invocations=[call, call])
    artifact = m.Artifact(task_id=task.id, filename="report.pdf", size_bytes=128)
    finished = waiting.updated(
        plan={"tasks": [dict(task) | {"status": "completed"}]},
        current_task_id=None, completed_task_ids=[task.id], artifacts=[artifact],
        status="completed", approval_status="approved", approval_decision=decision,
        tool_results=[
            m.ToolResult(invocation_id=call.id, success=True, output_ref=artifact.id)
        ],
        errors=[m.ExecutionError(category="timeout", retryable=True)],
        logs=[m.LogEntry(event="task_completed", task_id=task.id)],
        verifications=[m.VerificationResult(
            task_id=task.id, passed=True, evidence_refs=[artifact.id]
        )],
        final_result=m.FinalResult(
            status="completed", summary="Report ready", artifact_ids=[artifact.id]
        ),
    )
    payload = finished.snapshot()
    data = json.loads(payload)
    assert data["execution_id"] == str(state.execution_id)
    assert data["updated_at"].endswith("Z")
    assert AgentState.model_validate_json(payload) == finished
    assert AgentState.model_validate(data) == finished
    assert not any(word in payload for word in ("api_key", "password", "token"))
