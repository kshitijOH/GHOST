"""Offline dashboard and owner-scoped PostgREST history checks."""

from uuid import uuid4

import httpx
import pytest

from ghost import auth
from tests.test_app import configured_preview


@pytest.fixture
def history(monkeypatch, tmp_path):
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    service = monkeypatch.offline_auth
    original = service.handle
    session = app.session_state["ghost_session"]
    key = dict(owner_id=str(session._actor), execution_id=str(uuid4()))
    date = "2026-12-18T12:00:00+00:00"
    task = str(uuid4())
    rows = {
        "assignments": [dict(key, employee_id="data_analyst", created_at=date)],
        "outcomes": [dict(key, status="completed", task_count=1, completed_count=1,
                          duration_ms=345, recorded_at=date)],
        "verifications": [dict(key, task_id=task, status="passed", invocation_id=str(uuid4()),
                               evidence_ref=str(uuid4()), recorded_at=date)],
        "artifacts": [dict(key, task_id=task, artifact_id=str(uuid4()), sha256="a" * 64,
                           file_type="xlsx", size_bytes=4321, verification="passed")],
    }
    reads = []

    def transport(request):
        if not request.url.path.startswith("/rest/v1/"):
            return original(request)
        assert request.method == "GET"
        assert request.headers["authorization"].removeprefix("Bearer ") in service.users
        params = request.url.params
        table = request.url.path.split("ghost_")[-1]
        reads.append(table)
        assert params["owner_id"] == "eq." + key["owner_id"]
        if table == "assignments":
            assert params["limit"] == "20" and params["order"] == "created_at.desc,execution_id.desc"
        else:
            assert key["execution_id"] in params["execution_id"]
        if rows[table] is None:
            return httpx.Response(503, text="private-marker")
        return httpx.Response(200, json=rows[table])

    monkeypatch.setattr(service, "handle", transport)
    yield app, session, rows, reads
    gemini.assert_not_called()
    tavily.assert_not_called()
    assert not service.claims


def load(app):
    app.button(key="load_history").click().run(timeout=25)
    assert not app.exception


def test_history_is_read_only_and_session_bound(history):
    app, session, rows, reads = history
    assert not reads
    load(app)
    assert reads == list(rows)
    assert "Data Analyst" in app.selectbox[-1].options[0]
    assert any("345 ms" in item.value for item in app.markdown)
    assert app.table[0].value["Verification"].tolist() == ["Passed"]
    assert app.table[1].value["Format"].tolist() == ["XLSX"]
    app.run()
    assert reads == list(rows) and not session.submitted and not session.assignment
    assert not session.pending() and not app.get("download_button")
    app.button(key="logout").click().run()
    assert session.history is None and not app.table
    session.refresh_history()
    assert reads == list(rows)


def test_missing_outcome_and_empty(history):
    app, _, rows, reads = history
    rows["assignments"].append(dict(rows["assignments"][0], execution_id=str(uuid4())))
    load(app)
    app.selectbox[-1].select_index(1).run()
    assert not app.exception and not app.table and reads == list(rows)
    assert any("cannot be confirmed" in item.value for item in app.info)
    rows["assignments"] = []
    load(app)
    assert "No assignments" in app.info[-1].value and len(reads) == 5


@pytest.mark.parametrize("table", ["assignments", "outcomes", "verifications", "artifacts"])
def test_foreign_data_rejected(history, table):
    app, session, rows, _ = history
    rows[table][0]["owner_id"] = str(uuid4())
    load(app)
    assert session.history_error and not app.table and not session.history


@pytest.mark.parametrize("failure", ["unavailable", "wrong_run", "missing_proof", "extra_field"])
def test_failed_refresh_removes_snapshot(history, failure):
    app, session, rows, _ = history
    load(app)
    if failure == "unavailable":
        rows["outcomes"] = None
    elif failure == "wrong_run":
        rows["outcomes"][0]["execution_id"] = str(uuid4())
    elif failure == "missing_proof":
        rows["verifications"] = []
    else:
        rows["assignments"][0]["approval"] = "private-marker"
    load(app)
    assert session.history_error and not session.history and not app.table
    assert "private-marker" not in str(app) and "History unavailable" in app.warning[-1].value


def test_expired_session_denied(history, monkeypatch):
    app, session, _, reads = history
    monkeypatch.setattr(auth, "time", lambda: 9999999999)
    load(app)
    assert not reads and not session.history and "ghost_session" not in app.session_state


def test_explicit_private_retrieval_only(history, monkeypatch):
    from unittest.mock import Mock

    app, session, rows, reads = history
    session.storage_enabled = True
    fetch = Mock(return_value=b"verified-offline-test")
    monkeypatch.setattr("ghost.dashboard.transfer", fetch)
    load(app)
    fetch.assert_not_called()
    row = session.history[0].files[0]
    app.button(key=f"retrieve_{row.artifact_id}").click().run()
    assert not app.exception and not app.get("download_button")
    app.run()
    fetch.assert_called_once_with(session._auth, row)
    fetch.return_value = None
    app.button(key=f"retrieve_{row.artifact_id}").click().run()
    assert not app.exception and "unavailable" in app.warning[-1].value
