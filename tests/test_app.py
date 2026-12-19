"""Validate the development preview without starting a server."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from ghost import config
from ghost.core.models import UserObjective
from tests.auth_support import OfflineAuth, sign_in


def test_preview_without_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    for name in config.Settings.__annotations__:
        monkeypatch.delenv(name.upper(), raising=False)
    path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(path)).run(timeout=10)
    assert not app.exception
    assert not app.error
    assert app.title[0].value == "GHOST — Autonomous Digital Employee"
    assert app.subheader[0].value == "From a high-level objective to verified work."
    assert app.info[0].value == (
        "In development. This preview shows the project scaffold only. "
        "Task execution, research and external integrations are unavailable."
    )
    assert not app.button


def configured_preview(monkeypatch, tmp_path):
    """No real environment settings, provider connections or external requests."""
    from unittest.mock import Mock

    import requests

    from ghost.core import llm_client

    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("GEMINI_API_KEY", "offline-fixture")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("TAVILY_API_KEY", "offline-search")
    gemini = Mock(side_effect=AssertionError("Unexpected Gemini connection"))
    tavily = Mock(side_effect=AssertionError("Unexpected HTTP request"))
    monkeypatch.setattr(llm_client.genai, "Client", gemini)
    monkeypatch.setattr(requests.Session, "send", tavily)
    if not hasattr(monkeypatch, "offline_auth"):
        monkeypatch.offline_auth = OfflineAuth(monkeypatch)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    return sign_in(app.run(timeout=10)), gemini, tavily


def test_session_check_runs_once_on_click(monkeypatch, tmp_path):
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    app.run()
    assert not app.exception and not session.started and session.result is None
    assert app.session_state["ghost_session"] is session
    app.button[0].click().run()
    assert not app.exception and app.button[0].disabled
    result = session.result
    assert result.status == "completed" and result.plan_source == "supplied"
    assert result.state.employee_id == "data_analyst"
    assert result.state.execution_id == result.execution_id
    assert result.api_requests == 0 and len(result.summary.verified) == 2
    assert [o.output.value for o in result.summary.results.values()] == [31250, 62500]
    app.run()
    session.run_local_check()
    assert session.result is result and len(app.success) == 1
    assert "offline-fixture" not in str(app)
    gemini.assert_not_called()
    tavily.assert_not_called()


def test_dashboard_sessions_are_isolated(monkeypatch, tmp_path):
    app, _, _ = configured_preview(monkeypatch, tmp_path)
    other, _, _ = configured_preview(monkeypatch, tmp_path)
    app.button[0].click().run()
    assert other.session_state["ghost_session"].result is None
    other.button[0].click().run()
    first = app.session_state["ghost_session"].result
    second = other.session_state["ghost_session"].result
    assert first.execution_id != second.execution_id
    assert first.state.plan != second.state.plan


def test_approval_pause_cannot_be_resumed_by_rerender(monkeypatch, tmp_path):
    from ghost import dashboard
    from ghost.core.models import ExecutionPlan

    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    first = dashboard.calculator_plan().tasks[0].model_copy(update={"requires_approval": True})
    monkeypatch.setattr(dashboard, "calculator_plan", lambda: ExecutionPlan(tasks=(first,)))
    app.button[0].click().run()
    session = app.session_state["ghost_session"]
    paused = session.result
    assert paused.status == "awaiting_approval" and not paused.summary.results
    app.run()
    assert session.result is paused and app.button[0].disabled and not app.success
    gemini.assert_not_called()
    tavily.assert_not_called()


def planner_response(*, approval=False):
    """Offline Gemini proposal. The real registry runs the local calculator."""
    import json

    from google.genai import types

    task = {
        "id": 1, "description": "Add", "capability": "calculator",
        "arguments": [{"name": k, "value": v} for k, v in
                      {"operation": "add", "left": 7, "right": 8}.items()],
        "dependencies": [], "expected_output": "Sum",
        "completion_criteria": "Verify arithmetic", "requires_approval": approval,
    }
    text = json.dumps({"status": "ready", "tasks": [task]})
    return types.GenerateContentResponse(candidates=[
        dict(content=dict(parts=[dict(text=text)]), finish_reason="STOP")
    ])


def with_planner(monkeypatch, tmp_path, *, approval=False):
    app, constructor, tavily = configured_preview(monkeypatch, tmp_path)
    constructor.side_effect = None
    generate = constructor.return_value.models.generate_content
    generate.return_value = planner_response(approval=approval)
    return app, generate, tavily


def test_multiline_auto_submission_and_replay(monkeypatch, tmp_path):
    app, generate, tavily = with_planner(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    original = session.submission_id
    objective = "Calculate the sum.\nUse 7 and 8."
    app.text_area[0].input(objective).run()
    assert any("Data Analyst" in item.value for item in app.markdown)
    generate.assert_not_called()
    app.button(key="run_assignment").click().run()
    assert not app.exception and app.button(key="run_assignment").disabled
    result = session.assignment
    assert result.state.objective.text == objective
    assert result.execution_id == original and result.state.employee_id == "data_analyst"
    assert result.status == "completed" and result.plan_source == "planner"
    assert next(iter(result.summary.results.values())).output.value == 15
    app.run()
    session.submit(original, objective, "auto")
    assert session.assignment is result
    app.button[-1].click().run()
    assert not app.exception and not session.submitted and not app.text_area[0].value
    assert session.submission_id != original
    session.submit(original, objective, "auto")
    generate.assert_called_once()
    tavily.assert_not_called()


def test_manual_employee_and_permissions(monkeypatch, tmp_path):
    app, generate, tavily = with_planner(monkeypatch, tmp_path)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.selectbox[0].select("document_specialist").run()
    assert any("Document Specialist" in item.value for item in app.markdown)
    generate.assert_not_called()
    app.button(key="run_assignment").click().run()
    result = app.session_state["ghost_session"].assignment
    assert result.state.employee_id == "document_specialist"
    assert result.error == "invalid_plan" and not result.state.tool_invocations
    assert "calculator" not in str(generate.call_args.kwargs["config"].response_json_schema)
    assert app.warning and not app.exception
    tavily.assert_not_called()


def test_reject_invalid_assignments_before_dispatch(monkeypatch, tmp_path):
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    for text, role in [("  ", "auto"), ("x"*4001, "auto"), ("password=private", "auto"),
                       ("Add", "admin"), (None, "auto")]:
        session.submit(session.submission_id, text, role)
        assert session.issue and "private" not in session.issue and not session.submitted
    app.button(key="run_assignment").click().run()
    assert app.warning and not app.exception
    gemini.assert_not_called()
    tavily.assert_not_called()


def test_failed_dispatch_is_redacted_and_consumed(monkeypatch, tmp_path):
    app, generate, tavily = with_planner(monkeypatch, tmp_path)
    generate.side_effect = Exception("sensitive-provider-detail")
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    app.run()
    assert app.warning and not app.exception and "sensitive-provider-detail" not in str(app)
    assert app.button(key="run_assignment").disabled
    generate.assert_called_once()
    tavily.assert_not_called()


def test_custom_approval_cannot_be_reset(monkeypatch, tmp_path):
    app, generate, tavily = with_planner(monkeypatch, tmp_path, approval=True)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    session = app.session_state["ghost_session"]
    assert session.assignment.status == "awaiting_approval" and not session.can_reset
    session.new_assignment(session.submission_id)
    app.run()
    assert session.submitted and not session.assignment.summary.results
    generate.assert_called_once()
    tavily.assert_not_called()


def test_manual_success_and_shared_session_limit(monkeypatch, tmp_path):
    app, constructor, tavily = configured_preview(monkeypatch, tmp_path)
    constructor.side_effect = None
    generate = constructor.return_value.models.generate_content

    def count_mock_request(**kwargs):
        # Exercise the configured transport hook without making any HTTP calls.
        options = constructor.call_args.kwargs["http_options"]
        options.client_args["event_hooks"]["request"][0](None)
        return planner_response()

    generate.side_effect = count_mock_request
    session = app.session_state["ghost_session"]
    app.selectbox[0].select("executive_assistant").run()
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    assert not app.exception and session.assignment.status == "completed"
    assert session.assignment.state.employee_id == "executive_assistant"
    for _ in range(3):
        session.new_assignment(session.submission_id)
        session.submit(session.submission_id, "Calculate 7 plus 8", "auto")
        assert session.assignment.status == "completed"
    session.new_assignment(session.submission_id)
    session.submit(session.submission_id, "Calculate 7 plus 8", "auto")
    assert "limit" in session.issue and session.assignment is None
    assert generate.call_count == 4
    tavily.assert_not_called()


def visible(app):
    return "\n".join(item.value for group in (app.subheader, app.markdown, app.text, app.caption)
                     for item in group)


def test_plan_stream_and_snapshot_are_replay_safe(monkeypatch, tmp_path):
    from ghost.dashboard_views import LivePlan

    events = []
    render = LivePlan.render

    def collect(view):
        events.append(tuple(s.value for s in view.statuses.values()))
        render(view)

    monkeypatch.setattr(LivePlan, "render", collect)
    app, generate, tavily = with_planner(monkeypatch, tmp_path)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    assert events == [("pending",), ("running",), ("completed",)]
    app.run()
    assert len(events) == 3 and not app.exception
    assert app.get("progress")[0].proto.value == 100
    body = visible(app)
    for item in ("Validated planner output", "Add", "Data Analyst", "calculator",
                 "Verification: passed", "Result: 15"):
        assert item in body
    generate.assert_called_once()
    tavily.assert_not_called()


def test_local_plan_dependencies_and_recovery(monkeypatch, tmp_path):
    from ghost import dashboard
    from ghost.core.models import ExecutionPlan

    app, _, _ = configured_preview(monkeypatch, tmp_path)
    first, second = dashboard.calculator_plan().tasks
    corrected = first.model_copy(update={"arguments": dict(first.arguments, operation="ADD")})
    plan = ExecutionPlan(tasks=(corrected, second))
    monkeypatch.setattr(dashboard, "calculator_plan", lambda: plan)
    app.button[0].click().run()
    body = visible(app)
    assert "Supplied local plan" in body and "Depends on: T1" in body
    assert "Recovery: correct · attempt 1" in body and "Recovery: recovered" in body
    assert "Result: 31250" in body and "Result: 62500" in body


def test_failed_dependency_view(monkeypatch, tmp_path):
    from ghost import dashboard
    from ghost.core.models import ExecutionPlan

    app, _, _ = configured_preview(monkeypatch, tmp_path)
    first, second = dashboard.calculator_plan().tasks
    bad = first.model_copy(update={"arguments": dict(first.arguments, operation="divide", right=0)})
    monkeypatch.setattr(dashboard, "calculator_plan", lambda: ExecutionPlan(tasks=(bad, second)))
    app.button[0].click().run()
    body = visible(app)
    assert "T1 · Failed" in body and "T2 · Blocked" in body
    assert "invalid input" in body and "A required task did not pass verification" in body
    assert "Verification: passed" not in body and app.get("progress")[0].proto.value == 0


def test_partial_completion(monkeypatch, tmp_path):
    from ghost import dashboard
    from ghost.core.models import ExecutionPlan

    app, _, _ = configured_preview(monkeypatch, tmp_path)
    first, second = dashboard.calculator_plan().tasks
    bad = second.model_copy(update={"arguments": dict(second.arguments, operation="divide", right=0)})
    monkeypatch.setattr(dashboard, "calculator_plan", lambda: ExecutionPlan(tasks=(first, bad)))
    app.button[0].click().run()
    assert "Partially completed" in visible(app)
    assert app.get("progress")[0].proto.value == 50
    assert "Result: 31250" in visible(app) and "Result: 62500" not in visible(app)


def test_approval_is_not_completion(monkeypatch, tmp_path):
    app, _, _ = with_planner(monkeypatch, tmp_path, approval=True)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    assert "Approval required" in visible(app) and "Verification: not run" in visible(app)
    assert app.get("progress")[0].proto.value == 0
    assert "Result: 15" not in visible(app)


def test_planning_failure_no_raw_payload(monkeypatch, tmp_path):
    from google.genai import errors

    app, generate, _ = with_planner(monkeypatch, tmp_path)
    generate.side_effect = errors.APIError(401, {"message": "private-provider-payload"})
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    assert "No validated plan" in visible(app) and not app.get("progress")
    assert "private-provider-payload" not in str(app) and not app.exception


def test_research_citations_and_inconclusive_view(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from ghost.core.models import ExecutionPlan, Task
    from ghost.core.workflow import GhostWorkflow
    from ghost.tools.research import ResearchQuery, ResearchReport
    from ghost.tools.registry import ToolRegistry, ToolSpec

    app, _, _ = configured_preview(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    query = "Example island population"
    quotes = ["Example island population is 300.", "The population of Example island is 300."]
    sources = [dict(id=f"S{i}", title=f"Census {i}", score=None, evidence=q + " private-snippet",
                    url=f"https://site{i}.example/data?private=discard")
               for i, q in enumerate(quotes, 1)]
    findings = [dict(source_id=f"S{i}", answer="300", quote=q) for i, q in enumerate(quotes, 1)]
    task = Task(description="Look up population", capability="web_research",
                arguments={"query": query}, requires_approval=False,
                expected_output="Evidence", completion_criteria="Cross-check")
    for status, count in [("corroborated", 2), ("insufficient", 1)]:
        report = ResearchReport(query=query, sources=sources, findings=findings[:count], status=status)
        registry = ToolRegistry()
        registry.register(ToolSpec(name="web_research", category="research", description="Offline",
                                   available=True, input_schema=ResearchQuery, output_schema=ResearchReport,
                                   requires_approval=False, side_effect="local"), Mock(return_value=report))
        session.assignment = GhostWorkflow(registry).run(
            UserObjective(text=query, user_id=session._actor),
            plan=ExecutionPlan(tasks=(task,)), employee_id="research_analyst")
        app.run()
        body = visible(app)
        assert not app.exception and "private-snippet" not in body and "discard" not in body
        if count == 2:
            assert "[S1] Census 1" in body and "https://site2.example/data" in body
            assert quotes[0] in body and "Verification: passed" in body
        else:
            assert "Verification: inconclusive" in body and "insufficient" in body
            assert quotes[0] not in body and "Verification: passed" not in body


def test_display_hides_instruction_like_text():
    from ghost.dashboard_views import _text

    for text in ("System prompt: private", "<think>private</think>", "access token: private"):
        assert "private" not in _text(text)


def test_plan_observer_cannot_mutate_or_replay_execution():
    from ghost.core.workflow import GhostWorkflow
    from ghost.tools.builtin import build_registry
    from scripts.demo_executor import calculator_plan

    def broken_observer(plan):
        plan.tasks[0].arguments["left"] = 0
        raise RuntimeError("Observer failure")

    result = GhostWorkflow(build_registry()).run(
        "Calculate", plan=calculator_plan(), on_plan=broken_observer)
    assert result.status == "completed" and len(result.state.tool_invocations) == 2
    assert result.state.plan.tasks[0].arguments["left"] == 12500


def test_unverified_text_visible_but_dependency_stays_blocked(monkeypatch, tmp_path):
    import json
    from google.genai import types

    app, generate, search = with_planner(monkeypatch, tmp_path)
    tasks = [dict(id=i, description="Explain plants", capability="gemini_text",
                  arguments=[dict(name="prompt", value="Explain plants")],
                  dependencies=[] if i == 1 else [1], expected_output="Explanation",
                  completion_criteria="Clear explanation", requires_approval=False)
             for i in (1, 2)]
    answer = "Green plants use light energy."
    generate.side_effect = [
        types.GenerateContentResponse(candidates=[
            dict(content=dict(parts=[dict(text=value)]), finish_reason="STOP")
        ]) for value in (json.dumps({"status": "ready", "tasks": tasks}), answer)
    ]
    app.text_area[0].input("Explain plants. Do not use web research.").run()
    app.button(key="run_assignment").click().run()
    result = app.session_state["ghost_session"].assignment
    assert not app.exception and result.state.employee_id == "executive_assistant"
    first, second = result.state.plan.tasks
    assert result.status == "inconclusive" and not result.summary.verified
    assert result.summary.inconclusive == result.summary.executed == (first.id,)
    assert second.id in result.summary.blocked and not result.state.recovery_counts
    assert "Verification: inconclusive" in visible(app) and answer in visible(app)
    assert any(w.value == "Generated — factual accuracy unverified" for w in app.warning)
    app.run()
    assert generate.call_count == 2
    search.assert_not_called()
