"""Fresh dashboard processes sharing only an offline Data API and a browser nonce."""

import json
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from ghost.dashboard import DashboardSession
from tests.auth_support import sign_in
from tests.test_app import with_planner


def workspace(monkeypatch, tmp_path, *, approval=False, same_owner=True):
    app, generate, search = with_planner(monkeypatch, tmp_path, approval=approval)
    first = app.session_state["ghost_session"]
    service = monkeypatch.offline_auth
    original = service.handle
    account = str(first._actor)

    def handle(request):
        action = request.url.path.split("/")[-1]
        if action == "token" and same_owner:
            # Fresh login for the same account, with a distinct synthetic token.
            response = original(request).json()
            user = response["user"]
            user["id"] = account
            service.users[response["access_token"]] = user
            return httpx.Response(200, json=response)
        if action != "ghost_assignments":
            return original(request)
        owner = service.users[request.headers["authorization"].split()[1]]["id"]
        if request.method == "GET":
            assert request.url.params["owner_id"] == "eq." + owner
            assert request.url.params["select"] == "owner_id,execution_id"
            execution = request.url.params["execution_id"].removeprefix("eq.")
        else:
            execution = json.loads(request.content)["execution_id"]
        keys = {"owner_id": owner, "execution_id": execution}
        exists = any(row["owner_id"] == owner and row["execution_id"] == execution
                     for row in service.claims)
        if request.method == "GET":
            return httpx.Response(200, json=[keys] if exists else [])
        if exists:
            return httpx.Response(409)
        return original(request)

    monkeypatch.setattr(service, "handle", handle)
    return app, first, service, generate, search


def submit(session):
    session.submit(session.submission_id, "Calculate 7 plus 8", "auto")


@pytest.mark.parametrize("approval", [False, True])
def test_browser_restart_reuses_claim_without_replaying(monkeypatch, tmp_path, approval):
    app, first, service, generate, search = workspace(monkeypatch, tmp_path, approval=approval)
    ref = app.query_params["request"]
    assert ref == first.request_ref and str(first._actor) not in ref
    submit(first)
    old_id = first.submission_id
    call = first.pending().invocation if approval else None
    first.clear()
    restarted = AppTest.from_file("../app.py")
    restarted.query_params["request"] = ref
    sign_in(restarted.run(timeout=15))
    session = restarted.session_state["ghost_session"]
    assert session.submission_id == old_id and session.submitted
    assert restarted.button(key="run_assignment").disabled
    session._workflow.resume = Mock()
    if call:
        session.decide(old_id, call.id, True)
    session._workflow.resume.assert_not_called()
    submit(session)
    assert session.assignment is None and session.pending() is None
    assert len(service.claims) == 1 and generate.call_count == 1
    assert all(budget.used == 0 for _, budget, *_ in session.providers)
    next(b for b in restarted.button if b.label == "New assignment").click().run()
    assert restarted.query_params["request"] != ref
    assert not session.submitted and session.submission_id != old_id
    submit(session)
    assert len(service.claims) == generate.call_count == 2
    search.assert_not_called()


def test_two_tabs_read_empty_before_insert(monkeypatch, tmp_path):
    _, first, service, generate, _ = workspace(monkeypatch, tmp_path)
    second = DashboardSession(first._auth, request_refs=(first.request_ref,))
    assert not second.submitted and second.submission_id == first.submission_id
    submit(first)
    submit(second)
    assert "blocked" in second.issue and second.assignment is None
    assert len(service.claims) == generate.call_count == 1


@pytest.mark.parametrize("failure", ["lost_ack", "interrupted"])
def test_uncertain_work_is_not_restarted(monkeypatch, tmp_path, failure):
    _, first, service, generate, _ = workspace(monkeypatch, tmp_path)
    handle = service.handle

    def lose_ack(request):
        response = handle(request)
        if request.method == "POST" and request.url.path.endswith("/ghost_assignments"):
            raise httpx.ReadTimeout("private-marker")
        return response

    if failure == "lost_ack":
        monkeypatch.setattr(service, "handle", lose_ack)
    dispatch = Mock(side_effect=RuntimeError("private-marker"))
    first._workflow.run = dispatch
    submit(first)
    submit(first)
    assert dispatch.call_count == int(failure == "interrupted")
    assert first.issue and "private-marker" not in first.issue
    second = DashboardSession(first._auth, request_refs=(first.request_ref,))
    submit(second)
    assert second.submitted and second.assignment is None and len(service.claims) == 1
    generate.assert_not_called()


@pytest.mark.parametrize("fault", ["malformed", "multiple", "unavailable", "foreign"])
def test_bad_request_or_uncertain_lookup_blocks_work(monkeypatch, tmp_path, fault):
    _, first, service, generate, _ = workspace(monkeypatch, tmp_path)
    refs = (first.request_ref,)
    if fault == "malformed":
        refs = ("not-an-id",)
    elif fault == "multiple":
        refs *= 2
    else:
        handle = service.handle

        def broken(request):
            if request.url.path.endswith("/ghost_assignments"):
                assert request.method == "GET"
                if fault == "unavailable":
                    raise httpx.ConnectError("private-marker")
                return httpx.Response(200, json=[{"owner_id": str(uuid4()),
                                                 "execution_id": str(first.submission_id)}])
            return handle(request)
        monkeypatch.setattr(service, "handle", broken)
    second = DashboardSession(first._auth, request_refs=refs)
    submit(second)
    assert second.submitted and "blocked" in second.issue and not service.claims
    generate.assert_not_called()


def test_uncertain_approval_cannot_be_consumed_twice(monkeypatch, tmp_path):
    _, session, _, _, _ = workspace(monkeypatch, tmp_path, approval=True)
    submit(session)
    invocation = session.pending().invocation
    resume = session._workflow.resume = Mock(side_effect=RuntimeError("private-marker"))
    for _ in range(2):
        session.decide(invocation.execution_id, invocation.id, True)
    resume.assert_called_once()
    assert not session.pending() and session._decision is None
    assert "unconfirmed" in session.issue and "private-marker" not in session.issue


def test_same_reference_different_owner_is_a_different_request(monkeypatch, tmp_path):
    app, first, service, generate, _ = workspace(
        monkeypatch, tmp_path, approval=True, same_owner=False,
    )
    service_owner = first._actor
    submit(first)
    call = first.pending().invocation
    ref = first.request_ref
    app.button(key="logout").click().run()
    assert "request" not in app.query_params
    # The test login helper assigns this next login to a distinct owner.
    other_auth = service.login()
    other = DashboardSession(other_auth, request_refs=(ref,))
    assert other._actor != service_owner and other.submission_id != call.execution_id
    other.decide(call.execution_id, call.id, True)
    assert not other.submitted and other.assignment is None and not other.pending()
    generate.assert_called_once()
