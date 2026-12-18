"""Offline Data API and planner responses, real dashboard and calculator."""

from uuid import uuid4

import httpx
import pytest

from tests.test_app import with_planner


def test_minimal_owner_claim_before_planning(monkeypatch, tmp_path):
    app, generate, _ = with_planner(monkeypatch, tmp_path, approval=True)
    service = monkeypatch.offline_auth
    session = app.session_state["ghost_session"]
    session.run_local_check()
    assert not service.claims
    expected = [{"owner_id": str(session._actor), "execution_id": str(session.submission_id),
                 "employee_id": "data_analyst"}]

    def plan(**kwargs):
        assert service.claims == expected
        return generate.return_value

    generate.side_effect = plan
    session.submit(session.submission_id, "Calculate 7 plus 8", "data_analyst")
    call = session.pending().invocation
    session.decide(call.execution_id, call.id, True)
    session.submit(session.submission_id, "Calculate 7 plus 8", "data_analyst")
    app.run()
    assert session.assignment.status == "completed"
    assert service.claims == expected
    assert service.calls.count("ghost_assignments") == 1
    generate.assert_called_once()


@pytest.mark.parametrize("failure", [401, 403, 409, 503, "timeout", "owner", "id", "empty", "json"])
def test_unconfirmed_claim_stops_dispatch(monkeypatch, tmp_path, failure, caplog):
    app, generate, _ = with_planner(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    service = monkeypatch.offline_auth
    handle = service.handle

    def respond(request):
        response = handle(request)
        if not request.url.path.endswith("/ghost_assignments"):
            return response
        if failure == "timeout":
            raise httpx.ReadTimeout("sensitive-marker")
        if failure == "json":
            return httpx.Response(201, text="sensitive-marker")
        if failure == "empty":
            return httpx.Response(201, json=[])
        if isinstance(failure, int):
            return httpx.Response(failure, text="sensitive-marker")
        row = response.json()[0]
        row["owner_id" if failure == "owner" else "execution_id"] = str(uuid4())
        return httpx.Response(201, json=[row])

    monkeypatch.setattr(service, "handle", respond)
    for _ in range(2):
        session.submit(session.submission_id, "Calculate 7 plus 8", "auto")
    assert session.submitted and session.assignment is None
    assert "blocked" in session.issue
    assert "sensitive-marker" not in session.issue + caplog.text
    assert len(service.claims) == 1
    assert all(budget.used == 0 for _, budget, *_ in session.providers)
    generate.assert_not_called()


def test_unverified_owner_never_sent(monkeypatch, tmp_path):
    app, _, _ = with_planner(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    owner = session._actor
    assert not session._auth.claim_assignment(uuid4(), uuid4(), "data_analyst")
    session.clear()
    assert not session._auth.claim_assignment(owner, uuid4(), "data_analyst")
    assert not monkeypatch.offline_auth.claims
