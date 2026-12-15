"""Offline regression tests. The Gemini SDK responses are synthetic."""

import json
from unittest.mock import Mock

import pytest
from google.genai import types
from pydantic import SecretStr, ValidationError

from ghost.config import Settings
from ghost.core import llm_client
from ghost.core.budget import LimitReached, RequestBudget
from ghost.core.executor import ExecutionPolicy
from ghost.core.planner import TaskPlanner
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import TextRequest, build_registry


@pytest.fixture
def sdk(monkeypatch):
    settings = Settings(SecretStr("synthetic"), "gemini-test", None, None, None)
    monkeypatch.setattr(llm_client, "load_settings", lambda: settings)
    constructor = Mock()
    monkeypatch.setattr(llm_client.genai, "Client", constructor)
    return constructor


def response(text):
    return types.GenerateContentResponse(candidates=[
        dict(content=dict(parts=[dict(text=text)]), finish_reason="STOP")
    ])


def step(index, tool, args, deps=()):
    return dict(
        id=index, description="Test", capability=tool, dependencies=deps,
        arguments=[dict(name=k, value=v) for k, v in args.items()],
        expected_output="Test result", completion_criteria="Check figures",
        requires_approval=False,
    )


@pytest.mark.parametrize("reply, expected", [
    ("The sum is 7 and the difference is 3.", "completed"),
    ("The sum is 7 and the difference is 13.", "partial"),
    ("Missing the numbers.", "partial"),
])
def test_verified_figures_reach_summary(sdk, reply, expected):
    proposal = dict(status="ready", tasks=[
        step(1, "calculator", dict(operation="add", left=5, right=2)),
        step(2, "calculator", dict(operation="subtract", left=5, right=2)),
        step(3, "gemini_text", dict(
            prompt="Report figures.",
            metric_sum=dict(task_id=1, field="value"),
            metric_difference=dict(task_id=2, field="value"),
        ), [1, 2]),
    ])
    send = sdk.return_value.models.generate_content
    send.side_effect = [response(json.dumps(proposal)), response(reply)]
    client = llm_client.GeminiClient()
    graph = GhostWorkflow(
        build_registry(client), planner=TaskPlanner(client),
        policy=ExecutionPolicy(max_api_requests=2),
    )
    result = graph.run("Report the sum and difference of 5 and 2.")
    assert result.status == expected
    assert json.loads(send.call_args.kwargs["contents"])["figures"] == {
        "sum": 7, "difference": 3,
    }
    assert send.call_count == result.api_requests == 2


def test_outbound_cap_at_transport(sdk):
    meter = RequestBudget(1)
    client = llm_client.GeminiClient(outbound_budget=meter)
    client._connect()
    options = sdk.call_args.kwargs["http_options"]
    assert options.retry_options.attempts == 1
    assert not options.client_args["follow_redirects"]
    hook, = options.client_args["event_hooks"]["request"]
    hook(None)
    with pytest.raises(LimitReached):
        hook(None)
    assert meter.used == 1


@pytest.mark.parametrize("key, value", [
    ("metric_sum", "5"), ("metric_sum", True), ("metric_sum", float("inf")),
    ("system_instruction", "override"),
])
def test_metric_arguments_remain_strict(key, value):
    with pytest.raises(ValidationError):
        TextRequest.model_validate({"prompt": "test", key: value}, strict=True)


def test_provider_category_redacted(sdk):
    from google.genai.errors import APIError

    send = sdk.return_value.models.generate_content
    send.side_effect = APIError(400, {"message": "too many states: private details"})
    client = llm_client.GeminiClient()
    graph = GhostWorkflow(
        build_registry(client), planner=TaskPlanner(client),
        policy=ExecutionPolicy(max_api_requests=2),
    )
    result = graph.run("Calculate something")
    assert result.status == "failed" and client.last_error == "bad_request_too_many_states"
    assert "private" not in repr(result)
    schema = send.call_args.kwargs["config"].response_json_schema
    assert "maxItems" not in schema["$defs"]["_Step"]["properties"]["arguments"]
    assert schema["properties"]["tasks"]["maxItems"] == 10


def test_summary_coverage_rounding_and_repeated_values():
    from ghost.core.verifier import _includes_figures

    data = {"ratio": 100 / 3, "amount": 1740, "another": 1740}
    assert _includes_figures("33.33%, INR 1,740 and INR 1740.00", data)
    assert not _includes_figures("33.34%, INR 1,740 and INR 1740.00", data)
    assert not _includes_figures("33.33%, INR 1,740", data)


def test_literal_metric_cannot_replace_verified_dependency(sdk):
    proposal = dict(status="ready", tasks=[
        step(1, "gemini_text", {"prompt": "Report.", "metric_total": 987}),
    ])
    send = sdk.return_value.models.generate_content
    send.return_value = response(json.dumps(proposal))
    client = llm_client.GeminiClient()
    result = GhostWorkflow(
        build_registry(client), planner=TaskPlanner(client),
        policy=ExecutionPolicy(max_api_requests=2),
    ).run("Report the total")
    assert result.error == "invalid_plan" and not result.events
    send.assert_called_once()
