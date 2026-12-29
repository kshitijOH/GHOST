"""Offline transport doubles and static checks. Nothing here contacts a service."""

import http.client
from email.message import Message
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
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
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
    assert monitor.check("Supabase", monitor.supabase) == reason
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
    assert monitor.check("Supabase", monitor.supabase) == "ready"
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


GATE = "https://share.streamlit.io/-/auth/app?redirect_uri="
TARGET = f"https://{APP}/_stcore/health"
ENCODED = f"https%3A%2F%2F{APP}%2F_stcore%2Fhealth"


def redirect(*locations, status=303):
    response = reply(b"private-body", "text/html", status)
    response.headers = Message()
    for location in locations:
        response.headers["Location"] = location
    return response


@pytest.mark.parametrize("target", [TARGET, ENCODED])
@pytest.mark.parametrize("db_ready", [True, False])
def test_gateway_warning_and_no_follow(offline, monkeypatch, tmp_path, capsys, target, db_ready):
    client, conn, delay = offline
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    gateway = redirect(GATE + target)
    conn.getresponse.side_effect = [reply(status=200 if db_ready else 403), gateway]
    assert monitor.main() == (0 if db_ready else 1)
    assert [c.args for c in client.call_args_list] == [(HOST,), (APP,)]
    assert conn.request.call_count == 2
    assert conn.request.call_args_list[1].kwargs["headers"] == {
        "Accept": "text/plain", "Cache-Control": "no-cache"
    }
    delay.assert_not_called()
    gateway.read.assert_not_called()
    log = capsys.readouterr().out
    assert "::warning::" in log and "Streamlit attempt=1 status=ready" not in log
    for text in (log, summary.read_text()):
        assert ("Partially verified" if db_ready else "Failed") in text
        assert "authentication_gateway_unconfirmed" in text
        assert "readiness is unconfirmed" in text
        assert all(secret not in text for secret in (KEY, APP, HOST, GATE, "private-body"))


@pytest.mark.parametrize("locations", [
    (), (GATE + TARGET, GATE + TARGET), (GATE,), (GATE + TARGET + "#",),
    (GATE.replace("https:", "http:") + TARGET,),
    (GATE.replace(".io/", ".io.invalid/") + TARGET,),
    (GATE.replace(".io/", ".io@bad.example/") + TARGET,),
    (GATE.replace(".io/", ".io:443/") + TARGET,),
    (GATE.replace("/app?", "/app/?") + TARGET,),
    (GATE.replace("redirect_uri", "next") + TARGET,),
    (GATE + TARGET.replace(APP, "other.streamlit.app"),),
    (GATE + TARGET.replace("https:", "http:"),),
    (GATE + TARGET.replace(APP, APP + "@bad.example"),),
    (GATE + ENCODED + "%3Fextra%3D1",), (GATE + ENCODED.replace("%", "%25"),),
    (GATE + TARGET + "&redirect_uri=" + TARGET,), (GATE + TARGET + "&",),
    (GATE + TARGET + "%0d%0a",), (GATE + TARGET + "%zz",),
    (GATE + TARGET + "/",), (GATE + TARGET + "&secret=private-marker",),
])
def test_malformed_gateway_fails_closed(offline, capsys, locations):
    client, conn, delay = offline
    conn.getresponse.side_effect = [reply(), redirect(*locations)]
    assert monitor.main() == 1
    log = capsys.readouterr().out
    assert "redirect_rejected" in log and "private-marker" not in log
    assert "::warning::" not in log and client.call_count == 2
    delay.assert_not_called()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_other_redirect_status_rejected(offline, status):
    offline[1].getresponse.return_value = redirect(GATE + TARGET, status=status)
    assert monitor.streamlit() == "redirect_rejected"


def test_database_never_accepts_gateway(offline):
    offline[1].getresponse.side_effect = [redirect(GATE + TARGET), reply(b"ok", "text/plain")]
    assert monitor.main() == 1
    assert offline[0].call_count == 2


@pytest.mark.parametrize("status,body,mime,expected", [
    (200, b"ok", "text/plain", "ready"),
    (200, b"This app has gone to sleep. Wake it up", "text/html", "sleeping"),
    (200, b"Sign in", "text/html", "readiness_unconfirmed"),
    (503, b"unavailable", "text/plain", "http_503"),
])
def test_summary_and_exit(offline, tmp_path, monkeypatch, capsys, status, body, mime, expected):
    summary = tmp_path / "summary"
    summary.write_text("Earlier report\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    offline[1].getresponse.side_effect = [reply(), reply(body, mime, status), reply(body, mime, status)]
    assert monitor.main() == (0 if expected == "ready" else 1)
    report = summary.read_text()
    assert report.startswith("Earlier report\n")
    assert f"Streamlit: `{expected}`" in report
    for text in (report, capsys.readouterr().out):
        assert ("Fully verified" if expected == "ready" else "Failed") in text
        assert "Partially verified" not in text
