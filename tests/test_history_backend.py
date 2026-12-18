"""Offline driver, permission and approval gates. No real database credentials."""

from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import psycopg
import pytest

from ghost import config
from ghost.memory import backend
from scripts import check_history_acceptance as acceptance
from tests.auth_support import OfflineAuth


@pytest.fixture
def driver(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("GHOST_WRITER_HOST", "aws-0-test-1.pooler.supabase.com")
    monkeypatch.setenv("GHOST_WRITER_PASSWORD", "offline-marker")
    for key in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS", "PGSSLCERT",
                "PGSSLKEY", "GHOST_HISTORY_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    ca = tmp_path / "test.crt"
    ca.touch()
    monkeypatch.setattr(backend, "CA", ca)
    connect = MagicMock()
    monkeypatch.setattr(psycopg, "connect", connect)
    conn = connect.return_value.__enter__.return_value
    conn.autocommit = False
    conn.pgconn.ssl_in_use = True
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [(backend.LOGIN, backend.LOGIN), ("ghost_finalizer",)]
    cursor.fetchall.return_value = [(True,) * 7]
    return connect, conn, cursor


@pytest.mark.parametrize("host,user", [
    ("db.example.supabase.co", "ghost_history_backend"),
    ("aws-0-test-1.pooler.supabase.com", "ghost_history_backend.example"),
])
def test_tls_and_restricted_session(driver, monkeypatch, host, user):
    connect, conn, cursor = driver
    monkeypatch.setenv("GHOST_WRITER_HOST", host)
    with backend.connect_writer() as opened:
        assert opened is conn
    options = connect.call_args.kwargs
    assert options["user"] == user and options["host"] == host
    assert options["sslmode"] == "verify-full" and options["sslrootcert"] == str(backend.CA)
    assert options["port"] == 5432 and options["autocommit"] is False
    assert options["prepare_threshold"] is None and options["connect_timeout"] <= 10
    assert "offline-marker" not in str(vars(config.load_settings()))
    assert cursor.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert cursor.execute.call_args_list[-2].args == ("SET LOCAL ROLE ghost_finalizer",)


@pytest.mark.parametrize("host", [
    "", "db.other.supabase.co", "aws-0-x.pooler.supabase.com.evil",
    "postgres@db.example.supabase.co", "db.example.supabase.co:6543", "localhost",
])
def test_no_alternate_identity_or_host(driver, monkeypatch, host):
    monkeypatch.setenv("GHOST_WRITER_HOST", host)
    with pytest.raises(backend.BackendUnavailable), backend.connect_writer():
        pytest.fail("Unexpected connection")
    driver[0].assert_not_called()


@pytest.mark.parametrize("problem", ["password", "ca", "override", "ssl", "autocommit",
                                     "wrong_user", "grants", "role", "sensitive_error"])
def test_fail_closed(driver, monkeypatch, problem, caplog):
    connect, conn, cursor = driver
    if problem == "password":
        monkeypatch.delenv("GHOST_WRITER_PASSWORD")
    elif problem == "ca":
        backend.CA.unlink()
    elif problem == "override":
        monkeypatch.setenv("PGSERVICE", "other")
    elif problem == "ssl":
        conn.pgconn.ssl_in_use = False
    elif problem == "autocommit":
        conn.autocommit = True
    elif problem == "wrong_user":
        cursor.fetchone.side_effect = [("postgres", "postgres")]
    elif problem == "grants":
        cursor.fetchall.return_value = [(True,) * 6 + (False,)]
    elif problem == "role":
        cursor.fetchone.side_effect = [(backend.LOGIN, backend.LOGIN), (backend.LOGIN,)]
    else:
        connect.side_effect = psycopg.OperationalError("offline-marker")
    with pytest.raises(backend.BackendUnavailable) as exc, backend.connect_writer():
        pytest.fail("Unexpected access")
    assert "offline-marker" not in str(exc.value) + caplog.text
    if problem in {"password", "ca", "override"}:
        connect.assert_not_called()


def test_connection_settings_do_not_activate_writer(driver, monkeypatch):
    assert backend.approved_writer() is None
    monkeypatch.setenv("GHOST_HISTORY_ENABLED", "1")
    assert backend.approved_writer() is not None
    driver[0].assert_not_called()


def test_foreign_rows_and_unavailable_reads_are_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    service = OfflineAuth(monkeypatch)
    auth = service.login()
    handle = service.handle
    own, foreign = uuid4(), uuid4()

    def cross_user(request):
        if "/rest/v1/" not in request.url.path:
            return handle(request)
        assert request.url.params["execution_id"] == f"in.({own},{foreign})"
        assert "owner_id" not in request.url.params
        return httpx.Response(200, json=[dict(owner_id=str(uuid4()), employee_id="data_analyst",
                                             execution_id=str(foreign))])

    monkeypatch.setattr(service, "handle", cross_user)
    payload = dict(status="failed", task_count=0, completed_count=0, duration_ms=1, checks=[], files=[])
    assert not auth.check_history(own, foreign, "data_analyst", payload)
    assert not auth.check_history(own, own, "data_analyst", payload)
    auth.invalidate()
    assert not auth.check_history(own, foreign, "data_analyst", payload)


def test_sql_guard_and_cleanup_template(tmp_path, monkeypatch):
    migration = (backend.ROOT / "supabase/migrations/20261217000200_history_backend.sql").read_text()
    assert "connection limit 2 password null" in migration
    assert "with set true, inherit false, admin false granted by postgres" in migration
    assert "grant ghost_finalizer to ghost_history_backend" in migration
    assert migration.count("grant ") == 1 and "alter table" not in migration
    guard = backend.CHECKS.read_text()
    assert "backend_restricted" in guard and "client_grants_preserved" in guard
    manifest = tmp_path / "fixture.json"
    monkeypatch.setattr(acceptance, "MANIFEST", manifest)
    manifest.write_text('["injected-value"]')
    with pytest.raises(ValueError):
        acceptance.cleanup_sql()
    runs = [str(uuid4()), str(uuid4())]
    manifest.write_text(acceptance.json.dumps(runs))
    sql = acceptance.cleanup_sql()
    assert all(run in sql for run in runs)
    assert sql.count("delete from") == 1
    assert "owner_id=owner_uuid" in sql and "where execution_id=runs[i]" in sql
    assert "as fixtures_absent" in sql
