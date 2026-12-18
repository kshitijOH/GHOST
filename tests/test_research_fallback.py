"""Offline SDK and HTTP fixtures. Real planner, graph, verification and exports."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest
import requests
from google.genai import errors, types

from ghost import config
from ghost.core import executor, llm_client
from ghost.dashboard import DashboardSession
from ghost.tools import documents, excel
from scripts.check_phase4 import OBJECTIVE, inspect
from tests.auth_support import OfflineAuth
from tests.test_research import finding, proposed_search, response, row

PRIMARY = "gemini-offline-primary"
BACKUP = "gemini-offline-backup"
QUERY = "capital city of Australia"
A = "The capital city of Australia is Canberra."
B = "Canberra is the capital city of Australia."
VALID = {"findings": [finding(1, A, "Canberra"), finding(2, B, "Canberra")]}


def plan(exports=False):
    tasks = [proposed_search(1, QUERY) | {"description": "Research the capital"}]

    def add(tool, args, deps):
        tasks.append(dict(
            id=len(tasks) + 1, capability=tool, description="Run " + tool,
            dependencies=deps, arguments=[dict(name=k, value=v) for k, v in args.items()],
            expected_output="Result", completion_criteria="Verify", requires_approval=False,
        ))

    if exports:
        add("calculator", dict(operation="add", left=12500, right=18750), [])
        for tool, ext in (("excel", "xlsx"), ("word", "docx"), ("pdf", "pdf")):
            args = dict(filename="offline." + ext, research=dict(task_id=1, field="report"),
                        value=dict(task_id=2, field="value"))
            if tool != "excel":
                args["content"] = json.dumps({"title": "Australia Capital Check"})
            add(tool, args, [1, 2])
    return response(dict(status="ready", tasks=tasks))


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    for key, value in dict(GEMINI_API_KEY="test-only", GEMINI_MODEL=PRIMARY,
                           GEMINI_FALLBACK_MODEL=BACKUP, TAVILY_API_KEY="test-only").items():
        monkeypatch.setenv(key, value)
    for module in (llm_client, executor):
        monkeypatch.setattr(module, "time", Mock(monotonic=module.time.monotonic))
    sdk = Mock()
    monkeypatch.setattr(llm_client.genai, "Client", sdk)
    reply = requests.Response()
    reply.status_code = 200
    reply._content = json.dumps({"results": [
        row("one", A).model_dump(), row("two", B).model_dump(),
    ]}).encode()
    search = Mock(return_value=reply)
    monkeypatch.setattr(requests.Session, "send", search)
    generate = sdk.return_value.models.generate_content

    def run(*responses, consumed=0, searches=1):
        sequence = iter(responses)

        def transport(**kwargs):
            sdk.call_args.kwargs["http_options"].client_args["event_hooks"]["request"][0](None)
            item = next(sequence)
            if isinstance(item, Exception):
                raise item
            return item

        generate.side_effect = transport
        session = DashboardSession(OfflineAuth(monkeypatch).login())
        for _ in range(consumed):
            session._gemini.charge()
        session.submit(session.submission_id, OBJECTIVE, "auto")
        assert not session.issue
        assert generate.call_count == len(responses) == len(session.gemini_attempts)
        assert session.providers[0][1].used == consumed + len(responses) <= 4
        assert session.providers[1][1].used == search.call_count == searches
        if searches:
            assert session.assignment.api_requests == len(responses) + searches
        assert [a.model for a in session.gemini_attempts] == [
            c.kwargs["model"] for c in generate.call_args_list
        ]
        return session, [c.kwargs for c in generate.call_args_list]

    return run


def test_primary_research(offline):
    session, calls = offline(plan(), response(VALID))
    assert session.assignment.status == "completed"
    assert [c["model"] for c in calls] == [PRIMARY, PRIMARY]
    assert not session.assignment.state.recovery_counts


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_extraction_fallback(offline, status):
    session, calls = offline(plan(), errors.APIError(status, {}), response(VALID))
    assert session.assignment.status == "completed"
    assert [c["model"] for c in calls] == [PRIMARY, PRIMARY, BACKUP]
    assert calls[1] | {"model": BACKUP} == calls[2]
    assert calls[2]["config"].response_json_schema
    assert session.gemini_attempts[-1].fallback_reason == f"temporary_http_{status}"
    assert session.gemini_attempts[-1].outcome == "success"
    assert sum(session.assignment.state.recovery_counts.values()) == 1


def test_both_fail_once(offline):
    session, calls = offline(plan(), errors.APIError(503, {}), errors.APIError(504, {}))
    assert session.assignment.status == "failed"
    assert calls[-1]["model"] == BACKUP
    assert session.gemini_attempts[-1].outcome == "temporary_http_504"
    assert session.assignment.state.execution_events[-1].recovery_decision == "exhausted"


def test_no_remaining_gemini_budget(offline):
    session, calls = offline(plan(), errors.APIError(503, {}), consumed=2)
    assert session.assignment.status == "failed"
    assert session.providers[0][1].remaining == 0
    assert all(c["model"] == PRIMARY for c in calls)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_permanent_failure(offline, status):
    session, calls = offline(plan(), errors.APIError(status, {}))
    assert session.assignment.status == "failed"
    assert all(c["model"] == PRIMARY for c in calls)


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("kind", ["citation", "schema", "safety"])
def test_no_retry_on_rejected_output(offline, kind, fallback):
    bad = {
        "citation": response({"findings": [finding(1, B, "Canberra")]}),
        "schema": response({"other": []}),
        "safety": types.GenerateContentResponse(candidates=[dict(finish_reason="SAFETY")]),
    }[kind]
    prior = [errors.APIError(503, {})] if fallback else []
    session, calls = offline(plan(), *prior, bad)
    assert calls[-1]["model"] == (BACKUP if fallback else PRIMARY)
    assert session.assignment.status == "failed"
    assert not session.assignment.state.artifacts
    if kind == "citation":
        assert session.assignment.state.tool_results[-1].research_rejection == "quote_not_in_source"


def test_plan_and_research_fallback_with_real_exports(offline, monkeypatch):
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=config.OUTPUT_DIR) as directory:
        root = Path(directory)
        for module in (config, excel, documents):
            monkeypatch.setattr(module, "OUTPUT_DIR", root)
        session, calls = offline(errors.APIError(503, {}), plan(True),
                                 errors.APIError(503, {}), response(VALID))
        result = session.assignment
        assert result.status == "completed"
        assert [c["model"] for c in calls] == [PRIMARY, BACKUP, PRIMARY, BACKUP]
        assert len(result.state.completed_task_ids) == 5
        assert {a.file_type for a in result.state.artifacts} == {"xlsx", "docx", "pdf"}
        report = result.summary.results[result.state.plan.tasks[0].id].output
        assert report.status == "corroborated"
        # Phase 4's reader expects paths relative to an outputs directory.
        import scripts.check_phase4 as acceptance
        monkeypatch.setattr(acceptance, "OUTPUT_DIR", root)
        for item in result.state.artifacts:
            path = root / item.task_id.hex / item.filename
            assert session.download(result.execution_id, item.id) == path.read_bytes()
            inspect(item.model_copy(update={"relative_path": str(path)}), report,
                    {s.url for s in report.sources}, 12500 + 18750)


def test_planning_used_last_gemini_request(offline):
    session, _ = offline(plan(), consumed=3, searches=0)
    assert session.assignment.status == "blocked"
    assert session.assignment.state.tool_results[-1].error == "limit"
    assert session.providers[1][1].remaining == 2


def test_no_configured_fallback_reuses_search(offline, monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "")
    session, calls = offline(plan(), errors.APIError(503, {}), response(VALID))
    assert session.assignment.status == "completed"
    assert all(c["model"] == PRIMARY for c in calls)
    assert calls[1] == calls[2]


def test_temporary_rate_limit_does_not_switch(offline):
    short_limit = errors.APIError(429, {"message": "Requests per minute"})
    session, calls = offline(plan(), short_limit, response(VALID))
    assert session.assignment.status == "completed"
    assert all(c["model"] == PRIMARY for c in calls)
