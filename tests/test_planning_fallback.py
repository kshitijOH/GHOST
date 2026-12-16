"""Offline dashboard planning with synthetic model IDs and mocked SDK transport."""

from unittest.mock import Mock

import pytest
from google.genai import errors, types

from ghost.core import llm_client as llm
from ghost.core.budget import LimitReached, RequestBudget
from tests.test_app import configured_preview, planner_response, visible


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "gemini-offline-secondary")
    monkeypatch.setattr(llm, "time", Mock(monotonic=llm.time.monotonic))
    app, constructor, search = configured_preview(monkeypatch, tmp_path)
    constructor.side_effect = None
    generate = constructor.return_value.models.generate_content
    replies = []

    def transport(**kwargs):
        opts = constructor.call_args.kwargs["http_options"]
        opts.client_args["event_hooks"]["request"][0](None)
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    generate.side_effect = transport
    yield app, generate, replies
    search.assert_not_called()


def submit(setup):
    app, generate, _ = setup
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    count = generate.call_count
    app.run()
    assert not app.exception and generate.call_count == count
    session = app.session_state["ghost_session"]
    assert len(session.gemini_attempts) == session.providers[0][1].used == count
    assert session.assignment.api_requests == count
    return session, [call.kwargs["model"] for call in generate.call_args_list]


def failure(code=503):
    return errors.APIError(code, {"message": "private-provider-detail"})


def test_primary_success(setup):
    setup[2].append(planner_response())
    session, models = submit(setup)
    assert models == ["gemini-test"]
    assert session.assignment.status == "completed"
    assert session.gemini_attempts[0].fallback_reason is None


def test_fallback_success(setup):
    app, generate, replies = setup
    replies.extend([failure(), planner_response()])
    session, models = submit(setup)
    assert models == ["gemini-test", "gemini-offline-secondary"]
    assert session.assignment.status == "completed"
    assert session._client.last_stats.model == models[1]
    assert session.gemini_attempts[1].fallback_reason == "temporary_http_503"
    assert "gemini-offline-secondary · fallback after HTTP 503 · success" in visible(app)
    assert "2 of 4 requests used · 2 remaining" in visible(app)
    first, second = [call.kwargs["config"] for call in generate.call_args_list]
    assert first == second and first.response_json_schema
    assert first.response_mime_type == "application/json"


def test_both_fail(setup):
    setup[2].extend([failure(), failure()])
    session, models = submit(setup)
    assert models == ["gemini-test", "gemini-offline-secondary"]
    assert session.assignment.error == "planning_provider_error"
    assert "Both models failed" in visible(setup[0])
    assert not session.assignment.state.tool_invocations


@pytest.mark.parametrize("code", [400, 401, 403, 429])
def test_no_switch_on_permanent_failure(setup, code):
    setup[2].append(failure(code))
    session, models = submit(setup)
    assert models == ["gemini-test"] and session.assignment.status == "failed"
    assert "private-provider-detail" not in str(setup[0])


def test_safety_block(setup):
    setup[2].append(types.GenerateContentResponse(candidates=[dict(finish_reason="SAFETY")]))
    session, models = submit(setup)
    assert models == ["gemini-test"] and session.assignment.status == "failed"


def test_invalid_fallback_response_still_validated(setup):
    invalid = planner_response()
    invalid.candidates[0].content.parts[0].text = "{}"
    setup[2].extend([failure(), invalid, invalid])
    session, models = submit(setup)
    assert models == ["gemini-test", "gemini-offline-secondary", "gemini-test"]
    assert session.assignment.error == "invalid_plan"
    assert not session.assignment.state.tool_invocations


def test_unconfigured_preserves_backoff(setup, monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "")
    setup[2].extend([failure(), failure(), planner_response()])
    session, models = submit(setup)
    assert models == ["gemini-test"] * 3
    assert session.assignment.status == "completed"


@pytest.mark.parametrize("single", [True, False])
def test_no_second_request(setup, single):
    setup[2].append(failure())
    budget = RequestBudget(2 if single else 1)
    client = llm.GeminiClient(outbound_budget=budget)
    with budget.scope(single=single), pytest.raises(llm.GeminiError if single else LimitReached):
        client.generate_json("test", "test", {"type": "object"}, retry_temporary=True)
    assert budget.used == setup[1].call_count == len(client.attempt_log) == 1
