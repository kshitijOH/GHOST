"""Offline dashboard through LangGraph with a mocked Sheets REST transport."""

import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ghost.core.models import utc_now
from ghost.integrations.google_actions import DRIVE_FILE, GoogleConnection
from tests.test_app import configured_preview


@pytest.fixture
def connected(monkeypatch, tmp_path):
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    s = app.session_state["ghost_session"]
    assert not s.registry.lookup("sheets_export").available
    s.google._connection = GoogleConnection(
        owner_id=s._actor, connection_id=uuid4(), subject="test", email="test@example.org",
        capabilities={DRIVE_FILE}, expires_at=utc_now() + timedelta(hours=1))
    s.google._token = SecretStr("offline")
    assert s.registry.lookup("sheets_export").available
    assert "sheets_export" not in {c.name for c in s.registry.catalogue(employee_id="research_analyst")}
    calls = []

    def send(request):
        assert request.url.host == "sheets.googleapis.com"
        assert request.headers["Authorization"] == "Bearer offline"
        calls.append(request)
        if s.fault == "timeout":
            raise httpx.ReadTimeout("test")
        if s.fault == "quota":
            return httpx.Response(429)
        reply = {"spreadsheetId": "file1", "properties": {"title": getattr(s, "file_title", "Test")}}
        if request.method == "POST":
            payload = json.loads(request.content)
            if "requests" in payload:
                assert request.url.path.endswith("/file1:batchUpdate")
                add, write = payload["requests"]
                props = add["addSheet"]["properties"]
                update = write["updateCells"]
                assert update["start"]["sheetId"] == props["sheetId"]
                s.grid = {"properties": props, "data": [{"rowData": update["rows"]}]}
                reply["replies"] = [add, {}]
            else:
                s.file_title = reply["properties"]["title"] = payload["properties"]["title"]
                s.grid = payload["sheets"][0]
                reply["sheets"] = [s.grid]
        else:
            assert request.url.path.endswith("/file1")
            if s.fault == "changed":
                reply["properties"]["title"] = "Changed"
            if s.fault == "formula":
                s.grid["data"][0]["rowData"][0]["values"][0]["userEnteredValue"] = {
                    "formulaValue": "=1+1"}
            reply["sheets"] = [s.grid]
        return httpx.Response(200, json=reply)

    monkeypatch.setattr("ghost.integrations.google_sheets.Client", lambda **kw: httpx.Client(
        transport=httpx.MockTransport(send), **kw))
    s.fault = None
    yield s, calls, app
    gemini.assert_not_called()
    tavily.assert_not_called()


def propose(s, target=None):
    s.submit_sheet(s.submission_id, "Test", "Next" if target else "Owner's",
                   '[["=1+1",true,42]]', target)
    assert s.assignment and s.assignment.status == "awaiting_approval", s.issue
    return s.google_preview(s.pending())


def approve(s, preview):
    call = preview.challenge.invocation
    s.decide(call.execution_id, call.id, True, ticket=preview.ticket)


def test_create_readback_and_replay(connected):
    s, calls, app = connected
    preview = propose(s)
    assert not calls
    app.run()
    app.button(key=f"approve_{preview.ticket}").click().run()
    assert not app.exception
    assert s.assignment.status == "completed" and s.assignment.summary.verified
    app.run()
    approve(s, preview)
    assert [r.method for r in calls] == ["POST", "GET"]
    assert calls[-1].url.params["ranges"] == "'Owner''s'!A1:C1"
    cells = s.grid["data"][0]["rowData"][0]["values"]
    assert [c["userEnteredValue"] for c in cells] == [
        {"stringValue": "=1+1"}, {"boolValue": True}, {"numberValue": 42}]
    assert s.sheets.destinations() == {"file1": "Test"}


@pytest.mark.parametrize("fault", ["timeout", "quota", "formula"])
def test_uncertain_no_retry(connected, fault):
    s, calls, _ = connected
    s.fault = fault
    approve(s, propose(s))
    assert not s.assignment.summary.verified and "unconfirmed" in s.review_notice
    assert s.sheets.writes.used == 1 and len(calls) == (2 if fault == "formula" else 1)
    assert not s.sheets.destinations()


@pytest.mark.parametrize("fault", [None, "changed"])
def test_new_tab_only(connected, monkeypatch, fault):
    s, calls, _ = connected
    approve(s, propose(s))
    s.new_assignment(s.submission_id)
    monkeypatch.setattr("ghost.integrations.google_sheets.monotonic", lambda: s.sheets._next + 1)
    s.fault = fault
    approve(s, propose(s, "file1"))
    assert [r.method for r in calls[2:]] == (["GET"] if fault else ["GET", "POST", "GET"])
    assert bool(s.assignment.summary.verified) == (fault is None)
    s.google.clear()
    assert not s.sheets.destinations() and not s.sheets.available()


def test_untrusted_destination_and_changed_owner(connected):
    s, calls, _ = connected
    s.submit_sheet(s.submission_id, "Test", "Tab", "[[42]]", "other")
    assert not s.submitted
    preview = propose(s)
    s.google._connection = s.google.connection.model_copy(update={"owner_id": uuid4()})
    approve(s, preview)
    assert not calls


def test_dashboard_supplied_plan_and_manual_read(connected, monkeypatch):
    s, calls, app = connected
    monkeypatch.setattr("ghost.google_views._local_dashboard", lambda: True)
    app.run().button(key="review_sheets").click().run()
    assert not app.exception and not calls
    preview = s.google_preview(s.pending())
    app.button(key=f"approve_{preview.ticket}").click().run()
    assert not app.exception
    task, = s.assignment.summary.verified
    app.button(key=f"read_{task}").click().run()
    assert not app.exception and "18750" in app.code[0].value
    app.run()
    assert len(calls) == 3 and not s.sheets.reads.remaining
    assert calls[-1].url.params["ranges"] == "'Amounts'!A1:B3"
    receipt = s.assignment.summary.results[task].output
    s.google.clear()
    with pytest.raises((PermissionError, KeyError)):
        s.sheets.read(receipt)
    assert len(calls) == 3


def test_budget_blocks_second_dispatch(connected):
    s, calls, _ = connected
    approve(s, propose(s))
    s.new_assignment(s.submission_id)
    approve(s, propose(s, "file1"))
    assert len(calls) == 2 and not s.assignment.summary.verified
    assert not s.assignment.state.recovery_counts
