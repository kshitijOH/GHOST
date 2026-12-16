"""Offline provider fixtures with genuine Streamlit, graph and calculator execution."""

from uuid import uuid4

import pytest
from google.genai import errors, types

from tests.test_app import configured_preview, planner_response, visible, with_planner


def run(app):
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    assert not app.exception
    return app.session_state["ghost_session"]


@pytest.mark.parametrize("approve", [True, False])
def test_bound_decision(monkeypatch, tmp_path, approve):
    app, generate, search = with_planner(monkeypatch, tmp_path, approval=True)
    session = run(app)
    call = session.pending().invocation
    assert "Data Analyst" in visible(app) and "add · 7 and 8" in visible(app)
    session.decide(uuid4(), call.id, True)
    session.decide(call.execution_id, uuid4(), True)
    assert session.pending() and not session.assignment.summary.results
    label = "Approve" if approve else "Reject"
    app.button(key=f"{label}_{call.id}").click().run()
    assert not app.exception
    result = session.assignment
    assert result.state.approval_status == ("approved" if approve else "denied")
    assert ("Result: 15" in visible(app)) == approve
    assert result.summary.results[call.task_id].result.success == approve
    assert result.nodes.count("resume_task") == 1
    session.decide(call.execution_id, call.id, True)
    app.run()
    assert session.assignment is result and session.pending() is None
    generate.assert_called_once()
    search.assert_not_called()


def test_cross_session(monkeypatch, tmp_path):
    first = run(with_planner(monkeypatch, tmp_path, approval=True)[0])
    second = run(with_planner(monkeypatch, tmp_path, approval=True)[0])
    call = first.pending().invocation
    second.decide(call.execution_id, call.id, True)
    second.decide(second.submission_id, call.id, True)
    assert first.pending() and second.pending()


@pytest.mark.parametrize("http,detail,message", [
    (503, "", "HTTP 503"), (500, "", "Temporary service"), (401, "", "Authentication"),
    (429, "per minute", "Rate limit"), (429, "daily", "quota exhausted"),
])
def test_provider_failure(monkeypatch, tmp_path, http, detail, message):
    monkeypatch.setattr("ghost.core.llm_client.time.sleep", lambda _: None)
    app, generate, _ = with_planner(monkeypatch, tmp_path)
    generate.side_effect = errors.APIError(http, {"message": detail + " private-raw-value"})
    session = run(app)
    assert message in visible(app) and "private-raw-value" not in str(app)
    assert session.assignment.status == "failed"
    calls = generate.call_count
    app.run()
    assert generate.call_count == calls <= 3


def test_session_metrics_and_limit(monkeypatch, tmp_path):
    app, sdk, _ = configured_preview(monkeypatch, tmp_path)
    sdk.side_effect = None

    def respond(**kwargs):
        sdk.call_args.kwargs["http_options"].client_args["event_hooks"]["request"][0](None)
        response = planner_response()
        response.usage_metadata = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=4, candidates_token_count=2, total_token_count=9,
        )
        return response

    generate = sdk.return_value.models.generate_content
    generate.side_effect = respond
    session = run(app)
    assert session.duration > 0 and "1 of 4 requests used · 3 remaining" in visible(app)
    for _ in range(4):
        session.new_assignment(session.submission_id)
        session.submit(session.submission_id, "Calculate 7 plus 8", "auto")
    app.run()
    assert "limit" in session.issue and generate.call_count == 4
    assert "Input 16 · Output 8 · Total 36" in visible(app)
    assert "4 of 4 requests used · 0 remaining" in visible(app)


def test_search_failure_count(monkeypatch, tmp_path):
    from ghost.core.tavily_client import SearchError

    app, _, send = configured_preview(monkeypatch, tmp_path)
    send.side_effect = None
    send.return_value.status_code = 503
    session = app.session_state["ghost_session"]
    with session._tavily.scope(single=True), pytest.raises(SearchError):
        session._search.search("offline query")
    app.run()
    assert "Tavily · 1 of 2 requests used · 1 remaining" in visible(app)
    assert "HTTP 503" in visible(app)
    send.assert_called_once()
