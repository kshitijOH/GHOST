"""Offline deployment boundary checks. All Supabase and provider calls are isolated."""

import ssl
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import httpx
import psycopg
import pytest
import requests
from streamlit.testing.v1 import AppTest

from ghost import auth, config, hosting
from ghost.core.budget import LimitReached
from ghost.dashboard import DashboardSession
from ghost.integrations import google_oauth
from ghost.memory import backend, quota
from ghost.memory.history import Claim
from tests.auth_support import OfflineAuth, sign_in
from tests.test_app import configured_preview
from tests.test_downloads import proposal

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    monkeypatch.setattr("ghost.dashboard.daily_usage", lambda owner:
                        quota.DailyUsage(datetime.now(UTC).date(), 0, 0, 0, 0))
    service = OfflineAuth(monkeypatch)
    owner = uuid4()
    original = service.handle

    def handle(request):
        response = original(request)
        if request.url.path.endswith("/token"):
            service.users[response.json()["access_token"]]["id"] = str(owner)
        return response

    monkeypatch.setattr(service, "handle", handle)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.offline_auth = service
    for name, value in {
        "GHOST_HOSTED": "1", "GHOST_ALLOWED_USER_IDS": str(owner),
        "GHOST_HISTORY_ENABLED": "1", "GHOST_STORAGE_ENABLED": "1",
        "GHOST_WRITER_HOST": "aws-0-test-1.pooler.supabase.com",
        "GHOST_WRITER_PASSWORD": "offline", "GHOST_SUPABASE_CA_PEM": "invalid",
        "GEMINI_API_KEY": "offline-key", "GEMINI_MODEL": "gemini-test",
        "TAVILY_API_KEY": "offline-search",
    }.items():
        monkeypatch.setenv(name, value)
    for key in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GEMINI_FALLBACK_MODEL"):
        monkeypatch.delenv(key, raising=False)
    return service, owner


def test_closed_entry_and_disabled_signup(cloud, monkeypatch):
    service, owner = cloud
    entry = str(ROOT / "cloud.py")
    monkeypatch.delenv("GHOST_HOSTED")
    app = AppTest.from_file(entry).run(timeout=10)
    assert app.error and not app.exception and not app.button
    monkeypatch.setenv("GHOST_HOSTED", "1")
    app = AppTest.from_file(entry).run(timeout=10)
    assert not app.exception and [b.label for b in app.button] == ["Sign in"]
    auth.AuthSession().authenticate("user@example.org", "fixture", register=True)
    assert not service.calls
    sign_in(app)
    session = app.session_state["ghost_session"]
    assert session._actor == owner and session.history_enabled and session.storage_enabled
    assert not session.gmail.available() and not session.sheets.available()
    monkeypatch.setenv("GHOST_ALLOWED_USER_IDS", str(uuid4()))
    app.run()
    assert "ghost_session" not in app.session_state and not app.text_area
    sign_in(app)
    assert "ghost_session" not in app.session_state


@pytest.mark.parametrize("key", ["GHOST_SUPABASE_CA_PEM", "GHOST_ALLOWED_USER_IDS",
                                 "GHOST_HISTORY_ENABLED", "GHOST_STORAGE_ENABLED"])
def test_missing_settings_close_access(cloud, monkeypatch, key):
    assert hosting.ready()
    monkeypatch.delenv(key)
    assert not hosting.ready()


def test_no_dotenv_or_google_on_host(cloud, monkeypatch):
    config.ENV_FILE.write_text("GEMINI_FALLBACK_MODEL=gemini-dotenv\n")
    assert not config.load_settings().gemini_fallback_model
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "123-fixture.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "x" * 20)
    assert not hosting.ready() and not google_oauth.configured()
    monkeypatch.setenv("GHOST_ALLOWED_USER_IDS", f"{cloud[1]},bad")
    assert not hosting.ready()


def test_tls_temp_ca_and_cleanup(cloud, monkeypatch):
    # Public trust anchor from the local platform. No project credentials.
    cert = ssl.create_default_context().get_ca_certs(binary_form=True)[0]
    pem = ssl.DER_cert_to_PEM_cert(cert)
    seen = []

    def connect(**kw):
        assert kw["sslmode"] == "verify-full" and kw["user"] == "ghost_history_backend.offline"
        path = Path(kw["sslrootcert"])
        assert not path.stat().st_mode & 0o077 and path.read_text() == pem
        seen.append(path)
        raise psycopg.OperationalError("offline")

    monkeypatch.setattr(psycopg, "connect", connect)
    with pytest.raises(backend.BackendUnavailable):
        backend._open()
    assert not seen
    monkeypatch.setenv("GHOST_SUPABASE_CA_PEM", pem)
    with pytest.raises(psycopg.OperationalError):
        backend._open()
    assert len(seen) == 1 and not seen[0].exists()


def test_reservation_commit_and_denial(cloud, monkeypatch):
    claim = Claim(cloud[1], uuid4(), "data_analyst")
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = (True,)
    commit_error = False

    @contextmanager
    def connect():
        yield conn
        if commit_error:
            raise backend.BackendUnavailable("private-marker")

    monkeypatch.setattr(quota, "connect_writer", connect)
    quota.reserve(claim, "gemini")
    assert "SET LOCAL ROLE ghost_finalizer" in cur.execute.call_args_list[1].args
    assert cur.execute.call_args.args[1] == (claim.owner, claim.execution, "gemini")
    commit_error = True
    with pytest.raises(LimitReached) as exc:
        quota.reserve(claim, "gemini")
    assert "private-marker" not in str(exc.value)
    commit_error = False
    cur.fetchone.return_value = (False,)
    with pytest.raises(LimitReached):
        quota.reserve(claim, "tavily")


def test_same_owner_new_session_cannot_skip_reservation(cloud, monkeypatch):
    # Server counter fixture shared by two fresh dashboard instances.
    calls = []

    def reserve(claim, provider):
        key = (claim.owner, provider)
        if key in calls:
            raise LimitReached
        calls.append(key)

    monkeypatch.setattr("ghost.dashboard.reserve", reserve)
    for index in range(2):
        session = DashboardSession(cloud[0].login())
        with pytest.raises(LimitReached):
            session._gemini.charge()
        session._claim = Claim(cloud[1], session.submission_id, "data_analyst")
        for budget in (session._gemini, session._tavily):
            if index:
                with pytest.raises(LimitReached):
                    budget.charge()
                assert budget.used == 0
            else:
                budget.charge()
    assert calls == [(cloud[1], "gemini"), (cloud[1], "tavily")]


def test_hosted_download_uses_only_private_component(cloud, monkeypatch, tmp_path):
    from ghost.tools import documents, excel
    for module in (config, excel, documents):
        monkeypatch.setattr(module, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("ghost.auth_views.approved_writer", lambda: None)
    private = Mock()
    monkeypatch.setattr("ghost.history_views._private_file", private)
    app, client, search = configured_preview(monkeypatch, tmp_path)
    client.side_effect = None
    client.return_value.models.generate_content.return_value = proposal()
    app.text_area[0].input("Create Excel, Word and PDF examples").run()
    app.button(key="run_assignment").click().run()
    assert not app.exception and not app.get("download_button")
    buttons = [b for b in app.button if b.label.startswith("Prepare private")]
    assert len(buttons) == 3 and not private.called
    buttons[0].click().run()
    private.assert_called_once()
    assert private.call_args.kwargs["data"]["body"]
    app.button(key="logout").click().run()
    assert not app.get("download_button") and not app.text_area
    search.assert_not_called()


def test_private_sql_contract():
    sql = (ROOT / "supabase/migrations/20261220000100_hosted_provider_limits.sql").read_text()
    for clause in ("enable row level security", "security definer",
                   "set search_path = pg_catalog, pg_temp", "on conflict",
                   "session_user <> 'ghost_history_backend'", "owner_id = subject_id",
                   "execution_id = run_id", "if not found then", "to ghost_finalizer;"):
        assert clause in sql
    assert sql.count("grant ") == 1


def test_denial_stops_both_transports(cloud, monkeypatch):
    import httpx2

    blocked = Mock(side_effect=LimitReached("offline denied"))
    monkeypatch.setattr("ghost.dashboard.reserve", blocked)
    send = Mock(side_effect=AssertionError("Unexpected network request"))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", send)
    monkeypatch.setattr(requests.Session, "send", send)
    session = DashboardSession(cloud[0].login())
    claim = Claim(cloud[1], session.submission_id, "data_analyst")
    session._claim = claim
    with pytest.raises(LimitReached):
        session._client.generate_text("offline")
    session._client.close()
    with pytest.raises(LimitReached):
        session._search.search("offline")
    assert [c.args for c in blocked.call_args_list] == [(claim, "gemini"), (claim, "tavily")]
    send.assert_not_called()
    assert session._gemini.used == session._tavily.used == 0


@pytest.mark.parametrize("option,unsafe", [
    ("server.enableStaticServing", True),
    ("server.enableXsrfProtection", False),
    ("server.enableCORS", False),
])
def test_cloud_server_gate_diagnostics(cloud, monkeypatch, caplog, option, unsafe):
    import streamlit as st

    original = st.config.get_option
    monkeypatch.setattr(st.config, "get_option", lambda key: unsafe if key == option else original(key))
    monkeypatch.setattr(st, "get_option", st.config.get_option)
    app = AppTest.from_file(str(ROOT / "cloud.py")).run(timeout=10)
    assert not app.exception and not app.button
    assert option not in app.error[0].value
    assert f"GHOST startup blocked | {option}:expected_{not unsafe}" in caplog.text


def test_cloud_settings_diagnostics_are_redacted(cloud, monkeypatch, caplog):
    import streamlit as st

    monkeypatch.setenv("GHOST_ALLOWED_USER_IDS", f"{cloud[1]},private-marker")
    monkeypatch.setenv("GHOST_HISTORY_ENABLED", "private-marker")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "private-marker")
    monkeypatch.delenv("GHOST_SUPABASE_CA_PEM")
    monkeypatch.delenv("GHOST_WRITER_HOST")
    monkeypatch.setattr(st, "secrets", {"GHOST_SUPABASE_CA_PEM": "private-marker"})
    app = AppTest.from_file(str(ROOT / "cloud.py")).run(timeout=10)
    assert not app.exception and not app.button
    for code in ("GHOST_ALLOWED_USER_IDS:invalid_uuid_list", "GHOST_HISTORY_ENABLED:expected_1",
                 "GOOGLE_OAUTH_CLIENT_SECRET:forbidden", "GHOST_SUPABASE_CA_PEM:root_present",
                 "GHOST_WRITER_HOST:root_absent"):
        assert code in caplog.text and code not in app.error[0].value
    assert "private-marker" not in caplog.text and str(cloud[1]) not in caplog.text


@pytest.mark.parametrize("case", ["protected", "no_auth", "weak", "cors_off", "dev", "unknown"])
def test_community_cloud_effective_security(cloud, monkeypatch, caplog, case):
    import secrets
    import streamlit as st
    from streamlit.web.server import server_util

    secret = secrets.token_hex(32)
    settings = {"auth": {"cookie_secret": "short" if case == "weak" else secret}}
    if case == "no_auth":
        settings.clear()
    store = Mock(load_if_toml_exists=Mock(return_value=True))
    store.get = settings.get
    monkeypatch.setattr(server_util, "secrets_singleton", store)
    monkeypatch.setattr(st, "secrets", settings)
    overrides = {"server.enableXsrfProtection": False, "server.enableCORS": case != "cors_off",
                 "global.developmentMode": case == "dev"}
    original = st.config.get_option
    monkeypatch.setattr(st.config, "get_option", lambda key: overrides.get(key, original(key)))
    monkeypatch.setattr(st, "get_option", st.config.get_option)
    if case == "unknown":
        monkeypatch.setattr(server_util, "is_xsrf_enabled", Mock(side_effect=RuntimeError(secret)))
    app = AppTest.from_file(str(ROOT / "cloud.py")).run(timeout=10)
    assert not app.exception and secret not in caplog.text
    if case == "protected":
        assert not app.error and [b.label for b in app.button] == ["Sign in"]
        # Exercise the installed server's actual HTTP handlers in memory.
        import asyncio
        from starlette.applications import Starlette
        from streamlit.web.server.starlette.starlette_routes import create_upload_routes

        manager = Mock()
        server = Starlette(routes=create_upload_routes(Mock(), manager, ""))

        async def check():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),
                                         base_url="https://offline.invalid") as client:
                for method in ("PUT", "DELETE"):
                    response = await client.request(method, "/_stcore/upload_file/session/file")
                    assert response.status_code == 403
        asyncio.run(check())
        manager.remove_file.assert_not_called()
        assert not server_util.is_url_from_allowed_origins("https://untrusted.invalid")
    else:
        assert app.error and not app.button and "GHOST startup blocked" in caplog.text


@pytest.mark.parametrize("counts,role,reason", [
    ((4, 4, 0, 0), "executive_assistant", "Gemini daily user"),
    ((1, 12, 0, 0), "auto", "Gemini daily project"),
    ((0, 0, 2, 2), "research_analyst", "Tavily daily user"),
    ((0, 0, 1, 6), "research_analyst", "Tavily daily project"),
    (None, "auto", "Daily allowance unavailable"),
])
def test_daily_preflight_before_claim(cloud, monkeypatch, counts, role, reason):
    today = datetime.now(UTC).date()
    read = Mock(return_value=quota.DailyUsage(today, *counts) if counts else None)
    monkeypatch.setattr("ghost.dashboard.daily_usage", read)
    session = DashboardSession(cloud[0].login())
    session._workflow.run = Mock()
    session.submit(session.submission_id, "Explain plants", role)
    read.assert_called_once_with(cloud[1])
    assert reason in session.issue and not session.submitted and not cloud[0].claims
    session._workflow.run.assert_not_called()
    assert not session._gemini.used and not session._tavily.used


def test_daily_dashboard_snapshot_and_refresh(cloud, monkeypatch, tmp_path):
    today = datetime.now(UTC).date()
    read = Mock(side_effect=[quota.DailyUsage(today, 4, 4, 0, 0),
                             quota.DailyUsage(today, 4, 6, 0, 1)])
    monkeypatch.setattr("ghost.dashboard.daily_usage", read)
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    assert any("Gemini · 0 of 4" in t.value for t in app.text)
    assert any("You: 4/4 used · 0 remaining · Project: 4/12 used · 8 remaining" in t.value
               for t in app.text)
    assert any(f"{today + timedelta(days=1)} 00:00 UTC (05:30 IST)" in t.value for t in app.caption)
    app.run()
    app.button(key="refresh_daily_usage").click().run()
    assert not app.exception and any("Project: 6/12" in t.value for t in app.text)
    assert read.call_count == 2 and all(c.args == (cloud[1],) for c in read.call_args_list)
    assert str(cloud[1]) not in str(app.text)
    session = app.session_state["ghost_session"]
    app.button(key="logout").click().run()
    assert session.daily_snapshot() is None and not app.get("download_button")
    gemini.assert_not_called()
    tavily.assert_not_called()


@pytest.mark.parametrize("daily,scope", [(True, "daily user"), (False, "reservation failed")])
def test_transport_denial_reason(cloud, monkeypatch, daily, scope):
    session = DashboardSession(cloud[0].login())
    session._claim = Claim(cloud[1], session.submission_id, "data_analyst")
    monkeypatch.setattr("ghost.dashboard.daily_usage", lambda owner:
                        quota.DailyUsage(datetime.now(UTC).date(), 4, 4, 0, 0))
    error = quota.DailyLimitReached if daily else LimitReached
    monkeypatch.setattr("ghost.dashboard.reserve", Mock(side_effect=error("private marker")))
    with pytest.raises(LimitReached):
        session._gemini.charge()
    assert scope in session.limit_notice and "private marker" not in session.limit_notice
    assert not session._gemini.used


def test_readonly_snapshot_sql_and_owner(cloud, monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [(datetime.now(UTC).date(), 1, 4, 0, 0)]
    monkeypatch.setattr(quota, "connect_writer", MagicMock(return_value=conn))
    conn.__enter__.return_value = conn
    assert quota.daily_usage(cloud[1]).counts("gemini") == (1, 4, 4, 12)
    assert cur.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert cur.execute.call_args.args[1] == (cloud[1],)
    cur.fetchall.return_value = [(datetime.now(UTC).date(), 2, 1, 0, 0)]
    assert quota.daily_usage(cloud[1]) is None
    sql = (ROOT / "supabase/migrations/20261220000200_hosted_quota_snapshot.sql").read_text()
    assert "session_user = 'ghost_history_backend'" in sql
    assert "u.bucket in (subject_id::text, 'project')" in sql
    assert "set search_path = pg_catalog, pg_temp" in sql
    assert sql.count("grant ") == 1 and "to ghost_finalizer;" in sql
    assert "reserve_provider_request" not in sql


def test_quota_exception_is_distinct_from_invalid_context(cloud, monkeypatch):
    from types import SimpleNamespace

    class Rejection(psycopg.errors.RaiseException):
        @property
        def diag(self):
            return SimpleNamespace(message_primary=self.args[0])

    conn = MagicMock()
    conn.autocommit = False
    conn.__enter__.return_value = conn
    monkeypatch.setattr(backend, "_check", lambda connection: None)
    monkeypatch.setattr(backend, "_open", lambda: conn)
    claim = Claim(cloud[1], uuid4(), "data_analyst")
    for message, error in [("Quota exhausted", quota.DailyLimitReached),
                           ("Invalid quota context", LimitReached)]:
        conn.cursor.return_value.__enter__.return_value.execute.side_effect = [
            None, None, Rejection(message)]
        with pytest.raises(LimitReached) as exc:
            quota.reserve(claim, "gemini")
        assert type(exc.value) is error and message not in str(exc.value)
