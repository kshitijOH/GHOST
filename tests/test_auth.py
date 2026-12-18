"""Offline auth and session boundary checks. No live accounts or requests."""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from ghost import auth, config
from ghost.dashboard import DashboardSession
from tests.auth_support import OfflineAuth, sign_in
from tests.test_app import with_planner


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("GEMINI_API_KEY", "offline-fixture")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-offline")
    monkeypatch.setenv("TAVILY_API_KEY", "")
    return OfflineAuth(monkeypatch)


def preview():
    return AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run(timeout=10)


def locked(app):
    assert not app.exception and not app.text_area
    assert "ghost_session" not in app.session_state
    assert "ghost_auth" not in app.session_state
    assert not app.get("download_button")
    assert not any(b.label in {"Approve", "Reject", "Run assignment"} for b in app.button)


def test_signed_out_gate(service):
    app = preview()
    locked(app)
    assert [b.label for b in app.button] == ["Sign in", "Create account"]
    assert not service.calls
    with pytest.raises(PermissionError):
        DashboardSession(auth.AuthSession())


@pytest.mark.parametrize("key", ["", "sb_secret_fixture", "not-a-publishable-key", "a.b.c"])
def test_privileged_or_missing_key(service, monkeypatch, key):
    monkeypatch.setenv("SUPABASE_KEY", key)
    app = preview()
    locked(app)
    assert not app.button and not service.calls


@pytest.mark.parametrize("url", ["http://offline.supabase.co", "https://offline.supabase.co.evil",
                                 "https://user@offline.supabase.co"])
def test_reject_unsafe_auth_url(service, monkeypatch, url):
    monkeypatch.setenv("SUPABASE_URL", url)
    assert not auth.configured()
    assert not service.calls


@pytest.mark.parametrize("immediate", [False, True])
def test_registration_never_unlocks_dashboard(service, immediate):
    service.signup_session = immediate
    app = preview()
    app.text_input(key="auth_email").input("user@example.org")
    app.text_input(key="auth_password").input("offline-test-password")
    app.button[1].click().run()
    locked(app)
    assert service.calls == (["signup", "logout"] if immediate else ["signup"])
    assert app.info[0].value == auth.REGISTRATION
    assert not app.text_input(key="auth_password").value
    app.run()
    assert service.calls.count("signup") == 1


@pytest.mark.parametrize("action,status", [
    ("token", 400), ("token", 429), ("token", 503), ("user", 401), ("user", 503),
])
def test_sign_in_failure_redacted(service, caplog, action, status):
    service.status[action] = status
    app = sign_in(preview())
    locked(app)
    assert app.info and not app.text_input(key="auth_password").value
    assert service.calls.count(action) == 1
    for marker in ("private-failure-detail", "offline-test-password", "offline-access-",
                   "offline-refresh", "sb_publishable_offline"):
        assert marker not in str(app) + caplog.text


@pytest.mark.parametrize("field,value", [
    ("is_anonymous", True), ("is_anonymous", None), ("email_confirmed_at", None),
    ("role", "anon"), ("aud", "wrong"), ("id", "bad"), ("id", str(uuid4())),
])
def test_revoked_or_changed_identity_blocks_callbacks(service, field, value):
    app = sign_in(preview())
    session = app.session_state["ghost_session"]
    user = next(iter(service.users.values()))
    if value is None:
        del user[field]
    else:
        user[field] = value
    app.button[0].click().run()
    locked(app)
    assert not session.started and session.result is None


def test_expired_session_blocks_submission(service, monkeypatch):
    app = sign_in(preview())
    session = app.session_state["ghost_session"]
    monkeypatch.setattr(auth, "time", lambda: 9999999999)
    session.submit(session.submission_id, "Calculate 1 plus 2", "auto")
    assert not session.submitted
    app.run()
    locked(app)
    assert "expired" in app.info[0].value


def test_transport_outage_clears_state(service, monkeypatch, caplog):
    app = sign_in(preview())
    app.button[0].click().run()
    old = app.session_state["ghost_session"]
    assert old.result

    def offline(_):
        raise httpx.ConnectError("sensitive-failure-marker")

    monkeypatch.setattr(service, "handle", offline)
    app.run()
    locked(app)
    assert old.result is None and app.info[0].value == auth.UNAVAILABLE
    assert "sensitive-failure-marker" not in str(app) + caplog.text


def test_switch_account_and_retain_caps(service):
    app = sign_in(preview())
    first = app.session_state["ghost_session"]
    first.providers[0][1].charge()
    app.text_area[0].input("Private draft").run()
    app.button[0].click().run()
    uid = first.result.state.objective.user_id
    assert str(uid) == next(iter(service.users.values()))["id"]
    app.button(key="logout").click().run()
    locked(app)
    assert not service.users and first.result is None
    sign_in(app)
    second = app.session_state["ghost_session"]
    assert uid != second._actor and not second.result and not second.assignment
    assert second.providers[0][1].remaining == 3
    assert not app.text_area[0].value
    first.submit(first.submission_id, "Calculate 1 plus 2", "auto")
    assert not first.submitted


def test_logout_failure_is_local_and_isolated(service):
    app, other = sign_in(preview()), sign_in(preview())
    service.status["logout"] = 503
    app.button(key="logout").click().run()
    locked(app)
    assert "locally" in app.info[0].value
    other.run()
    assert other.text_area and not other.exception


def test_owner_bound_approval(monkeypatch, tmp_path):
    app, generate, _ = with_planner(monkeypatch, tmp_path, approval=True)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    session = app.session_state["ghost_session"]
    call = session.pending().invocation
    app.button(key=f"Approve_{call.id}").click().run()
    state = session.assignment.state
    assert state.objective.user_id == session._actor == state.approval_decision.decided_by
    assert "offline-access-" not in state.snapshot()
    generate.assert_called_once()


def test_logout_invalidates_pending_decision(monkeypatch, tmp_path):
    app, generate, _ = with_planner(monkeypatch, tmp_path, approval=True)
    app.text_area[0].input("Calculate 7 plus 8").run()
    app.button(key="run_assignment").click().run()
    old = app.session_state["ghost_session"]
    call = old.pending().invocation
    app.button(key="logout").click().run()
    locked(app)
    old.decide(call.execution_id, call.id, True)
    assert old.assignment is None and old.pending() is None
    generate.assert_called_once()
