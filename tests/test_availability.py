"""Offline transport doubles and static checks. Nothing here contacts a service."""

import http.client
import re
import ssl
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest

from scripts import check_availability as monitor

ROOT = Path(__file__).resolve().parents[1]
KEY = "sb_publishable_offline_fixture"
HOST = "offlinefixture.supabase.co"
APP = "ghost-ai-employee.streamlit.app"


def reply(body=b"1", mime="application/json", status=200):
    response = MagicMock(status=status, length=0)
    response.__enter__.return_value = response
    response.getheader.return_value = mime
    response.read.side_effect = lambda size: body[:size]
    return response


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", f"https://{HOST}/")
    monkeypatch.setenv("SUPABASE_KEY", KEY)
    monkeypatch.setenv("STREAMLIT_APP_URL", f"https://{APP}")
    client, delay = Mock(), Mock()
    monkeypatch.setattr(http.client, "HTTPSConnection", client)
    monkeypatch.setattr(monitor.time, "sleep", delay)
    return client, client.return_value, delay


def test_ready_and_isolated_headers(offline, capsys):
    client, conn, delay = offline
    rpc = reply(mime="application/json; charset=utf-8")
    health = reply(b"ok", "text/plain; charset=utf-8")
    conn.getresponse.side_effect = [rpc, health]
    assert monitor.main() == 0
    assert [c.args for c in client.call_args_list] == [(HOST,), (APP,)]
    for invocation in client.call_args_list:
        ctx = invocation.kwargs["context"]
        assert invocation.kwargs["timeout"] == 10
        assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    db, app = conn.request.call_args_list
    assert db.args == ("GET", "/rest/v1/rpc/ghost_health_check")
    assert db.kwargs["headers"]["apikey"] == KEY
    assert "Authorization" not in db.kwargs["headers"]
    assert app.args == ("GET", "/_stcore/health")
    assert "apikey" not in app.kwargs["headers"] and KEY not in str(app)
    assert conn.close.call_count == 2
    for response in (rpc, health):
        response.read.assert_called_once_with(8193)
    delay.assert_not_called()
    out = capsys.readouterr().out
    assert out.count("status=ready") == 2 and KEY not in out


@pytest.mark.parametrize("name,value", [
    ("SUPABASE_URL", "http://offlinefixture.supabase.co"),
    ("SUPABASE_URL", "https://x.supabase.co.example.org"),
    ("SUPABASE_URL", "https://x.supabase.co@invalid.example"),
    ("SUPABASE_URL", "https://x.supabase.co:8080"),
    ("SUPABASE_URL", "https://x.supabase.co/path"),
    ("SUPABASE_URL", "https://x.supabase.co?test"),
    ("SUPABASE_URL", "https://x.supabase.co\n"),
    ("SUPABASE_URL", "https://a.b.supabase.co"),
    ("STREAMLIT_APP_URL", "https://other.streamlit.app"),
    ("STREAMLIT_APP_URL", f"https://{APP}#other"),
    ("STREAMLIT_APP_URL", f"http://{APP}"),
    ("SUPABASE_KEY", "sb_secret_offline"),
    ("SUPABASE_KEY", "eyJ.offline.service_role"),
    ("SUPABASE_KEY", "sb_publishable_"),
    ("SUPABASE_KEY", KEY + "\r\nMore: header"),
])
def test_invalid_config_never_connects(offline, monkeypatch, name, value):
    client, _, _ = offline
    monkeypatch.setenv(name, value)
    probe = monitor.streamlit if name.startswith("STREAMLIT") else monitor.supabase
    assert probe() == "invalid_configuration"
    client.assert_not_called()


@pytest.mark.parametrize("name", ["SUPABASE_URL", "SUPABASE_KEY", "STREAMLIT_APP_URL"])
def test_missing_setting_still_checks_other_service(offline, monkeypatch, capsys, name):
    client, conn, delay = offline
    monkeypatch.delenv(name)
    conn.getresponse.return_value = reply() if name.startswith("STREAMLIT") else reply(b"ok", "text/plain")
    assert monitor.main() == 1
    assert client.call_count == 1
    delay.assert_not_called()
    log = capsys.readouterr().out
    assert "invalid_configuration" in log and "status=ready" in log


@pytest.mark.parametrize("status,reason", [
    (301, "redirect_rejected"), (302, "redirect_rejected"), (307, "redirect_rejected"),
    (308, "redirect_rejected"), (401, "access_denied"), (403, "access_denied"),
    (429, "rate_limited"), (404, "http_404"), (500, "http_500"),
])
def test_no_redirect_or_unsafe_retry(offline, status, reason, capsys):
    client, conn, delay = offline
    response = reply(b"private", "text/html", status)
    response.getheader.return_value = "https://invalid.example/redirect"
    conn.getresponse.return_value = response
    assert not monitor.check("Supabase", monitor.supabase)
    assert client.call_count == conn.request.call_count == 1
    response.read.assert_not_called()
    delay.assert_not_called()
    assert reason in capsys.readouterr().out


@pytest.mark.parametrize("probe,body,mime,expected", [
    (monitor.supabase, b"true", "application/json", "readiness_unconfirmed"),
    (monitor.supabase, b"1.0", "application/json", "readiness_unconfirmed"),
    (monitor.supabase, b"1", "text/html", "readiness_unconfirmed"),
    (monitor.supabase, b"[1]", "application/json", "readiness_unconfirmed"),
    (monitor.streamlit, b"ok\n", "text/plain", "readiness_unconfirmed"),
    (monitor.streamlit, b"ok", "text/html", "readiness_unconfirmed"),
    (monitor.streamlit, b"<html>Sign in</html>", "text/html", "readiness_unconfirmed"),
    (monitor.streamlit, b"<p>This app has gone to sleep</p>", "text/html", "readiness_unconfirmed"),
    (monitor.streamlit, b"This app has gone to sleep. Wake it up", "text/html", "sleeping"),
    (monitor.streamlit, b"ok" + b"." * 9000, "text/plain", "oversized_unconfirmed"),
])
def test_strict_bodies(offline, probe, body, mime, expected):
    response = reply(body, mime)
    offline[1].getresponse.return_value = response
    assert probe() == expected
    response.read.assert_called_once_with(8193)


@pytest.mark.parametrize("failure", [TimeoutError(), ConnectionResetError(), 502, 503, 504])
def test_one_transient_retry(offline, failure):
    _, conn, delay = offline
    first = reply(status=failure) if isinstance(failure, int) else failure
    conn.getresponse.side_effect = [first, reply()]
    assert monitor.check("Supabase", monitor.supabase)
    assert conn.request.call_count == conn.close.call_count == 2
    delay.assert_called_once_with(5)


def test_exhaustion_is_independent(offline):
    _, conn, delay = offline
    conn.getresponse.side_effect = [reply(status=503), TimeoutError(), TimeoutError(), reply(status=502)]
    assert monitor.main() == 1
    assert conn.request.call_count == 4
    assert conn.request.call_args_list[-1].args[1] == "/_stcore/health"
    assert delay.call_args_list == [call(5), call(5)]


@pytest.mark.parametrize("failure", [ssl.SSLError, http.client.BadStatusLine, ValueError])
def test_never_log_private_details(offline, capsys, failure):
    _, conn, delay = offline
    private = "sensitive-marker " + KEY
    conn.getresponse.side_effect = [failure(private), reply(private.encode(), "text/html")]
    assert monitor.main() == 1
    delay.assert_not_called()
    captured = capsys.readouterr()
    assert "Streamlit" in captured.out and "Supabase" in captured.out
    for value in ("sensitive-marker", KEY, HOST, APP, "apikey"):
        assert value not in captured.out + captured.err


def test_workflow_limits():
    workflow = (ROOT / ".github/workflows/availability.yml").read_text()
    assert 'cron: "17 */8 * * *"' in workflow and "workflow_dispatch:" in workflow
    assert "pull_request" not in workflow and "contents: read" in workflow
    assert "timeout-minutes: 3" in workflow and "cancel-in-progress: false" in workflow
    assert "persist-credentials: false" in workflow
    actions = re.findall(r"uses: (\S+)", workflow)
    assert actions and all(re.fullmatch(r"actions/checkout@[a-f0-9]{40}", a) for a in actions)
    assert "run: python3.12 -I -B scripts/check_availability.py" in workflow
    assert all("secrets." not in line for line in workflow.splitlines() if "run:" in line)


def test_constant_rpc_static_contract():
    sql = (ROOT / "supabase/migrations/20261227000100_readonly_health_check.sql").read_text().lower()
    assert "create function public.ghost_health_check()" in sql and "or replace" not in sql
    assert "security invoker" in sql and "security definer" not in sql
    assert "stable" in sql and "set search_path = pg_catalog, pg_temp" in sql
    assert sql.split("$health$")[1].strip() == "select 1;"
    assert "revoke all on function public.ghost_health_check()\n    from public" in sql
    assert re.findall(r"^grant .*", sql, re.M) == [
        "grant execute on function public.ghost_health_check() to anon;"
    ]
    assert "alter table" not in sql and "create policy" not in sql


def test_streamlit_failure_alone_fails_job(offline):
    _, conn, delay = offline
    conn.getresponse.side_effect = [reply(), reply(b"sign in", "text/html")]
    assert monitor.main() == 1
    delay.assert_not_called()


def test_truncated_success_is_not_ready(offline):
    response = reply(b"ok", "text/plain")
    response.length = 4
    offline[1].getresponse.return_value = response
    assert monitor.streamlit() == "incomplete_unconfirmed"
