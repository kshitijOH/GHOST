"""Offline workflow integration, mocked DB-API transactions and static SQL contracts."""

import json
import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from ghost.core.models import ExecutionPlan, UserObjective
from ghost.memory.history import Claim, HistoryWriter
from scripts.demo_executor import calculator_plan
from tests.auth_support import OfflineAuth
from tests.test_workflow import local
from tests.test_app import with_planner
from tests.test_downloads import exports


def backend():
    connect = MagicMock()
    connection = connect.return_value.__enter__.return_value
    connection.autocommit = False
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = ("recorded",)
    return connect, cursor


def run(monkeypatch, tmp_path, connect, approval=False):
    app, generate, _ = with_planner(monkeypatch, tmp_path, approval=approval)
    session = app.session_state["ghost_session"]
    session._writer = HistoryWriter(connect)
    session.submit(session.submission_id, "Calculate 7 plus 8", "data_analyst")
    generate.assert_called_once()
    return session


def test_record_after_approval_only(monkeypatch, tmp_path):
    connect, cursor = backend()
    session = run(monkeypatch, tmp_path, connect, True)
    connect.assert_not_called()
    call = session.pending().invocation
    session.decide(call.execution_id, call.id, True)
    session.decide(call.execution_id, call.id, True)
    assert not session.issue
    connect.assert_called_once()
    assert cursor.execute.call_count == 5
    assert cursor.execute.call_args_list[-2].args == ("SET LOCAL ROLE ghost_finalizer",)
    sql, (owner, execution, employee, raw) = cursor.execute.call_args.args
    assert owner == str(session._actor) and execution == str(session.submission_id)
    assert employee == "data_analyst" and "ghost_private.finalize_history" in sql
    assert "Calculate" not in raw and "offline-access" not in raw
    data = json.loads(raw)
    assert data["status"] == "completed"
    assert data["task_count"] == data["completed_count"] == 1
    assert data["checks"][0]["status"] == "passed" and data["checks"][0]["evidence_ref"]


@pytest.mark.parametrize("mode", ["query", "commit", "autocommit", "unexpected"])
def test_failure_never_reexecutes(monkeypatch, tmp_path, mode, caplog):
    connect, cursor = backend()
    if mode == "query":
        cursor.execute.side_effect = RuntimeError("private-marker")
    elif mode == "commit":
        connect.return_value.__exit__.side_effect = RuntimeError("private-marker")
    elif mode == "autocommit":
        connect.return_value.__enter__.return_value.autocommit = True
    else:
        cursor.fetchone.return_value = ("private-marker",)
    session = run(monkeypatch, tmp_path, connect)
    assert session.assignment.status == "completed"
    assert "could not be confirmed" in session.issue
    assert "private-marker" not in session.issue + caplog.text
    session.submit(session.submission_id, "Calculate 7 plus 8", "data_analyst")
    connect.assert_called_once()
    if mode in ("query", "unexpected"):
        assert connect.return_value.__exit__.call_args.args[0] is not None


def test_binding_evidence_and_replay(monkeypatch, tmp_path):
    connect, cursor = backend()
    session = run(monkeypatch, tmp_path, connect)
    writer, claim, result = session._writer, session._claim, session.assignment
    cursor.fetchone.return_value = ("already_recorded",)
    assert writer.record(session._auth, claim, result, session.duration)
    assert cursor.execute.call_args_list[4] == cursor.execute.call_args_list[9]
    connect.reset_mock()
    for wrong in (replace(claim, owner=uuid4()), replace(claim, execution=uuid4()),
                  replace(claim, employee="research_analyst")):
        assert not writer.record(session._auth, wrong, result, 1)
    assert not writer.record(session._auth, claim, replace(result, status="failed"), 1)
    result.summary.results.clear()
    assert not writer.record(session._auth, claim, result, 1)
    session._auth.invalidate()
    assert not writer.record(session._auth, claim, result, 1)
    connect.assert_not_called()


def test_digest_check_and_minimal_metadata(exports):
    _, session, _, root = exports
    connect, cursor = backend()
    writer = HistoryWriter(connect)
    args = session._auth, session._claim, session.assignment, session.duration
    assert writer.record(*args)
    files = json.loads(cursor.execute.call_args.args[1][-1])["files"]
    assert {item["file_type"] for item in files} == {"pdf", "docx", "xlsx"}
    assert all(set(item) == {"file_type", "artifact_id", "task_id", "size_bytes", "sha256"}
               for item in files)
    artifact = session.assignment.state.artifacts[0]
    path = root / artifact.task_id.hex / artifact.filename
    path.write_bytes(b"x" * artifact.size_bytes)
    assert not writer.record(*args)
    connect.assert_called_once()


def test_private_function_static_contract():
    path = Path(__file__).resolve().parents[1] / "supabase/migrations/20261217000100_history_finalizer.sql"
    sql = " ".join(re.sub(r"--[^\n]*", "", path.read_text()).lower().split())
    assert "create role ghost_finalizer nologin noinherit nobypassrls" in sql
    assert "security definer set search_path = pg_catalog, pg_temp" in sql
    assert "revoke all on function ghost_private.finalize_history(uuid,uuid,text,jsonb) from public, anon, authenticated" in sql
    assert sql.count("to ghost_finalizer;") == sql.count("grant ") == 2
    assert "owner_id = subject_id and execution_id = run_id and employee_id = employee" in sql
    assert "pg_advisory_xact_lock" in sql and "stored is distinct from payload" in sql
    assert sql.count("insert into public.ghost_") == 3
    assert all(term not in sql for term in ("alter table", "create policy", "execute format", "on conflict"))


@pytest.mark.parametrize("status", ["failed", "partial", "planning_failure"])
def test_non_success_history(monkeypatch, status):
    auth = OfflineAuth(monkeypatch).login()
    claim = Claim(auth.verify(), uuid4(), "data_analyst")
    plan = calculator_plan()
    if status == "failed":
        first, second = plan.tasks
        invalid = first.model_copy(update={
            "arguments": {"left": 3, "operation": "divide", "right": 0},
        })
        plan = ExecutionPlan(tasks=[invalid, second])
    result = local(max_iterations=1 if status == "partial" else 10).run(
        UserObjective(text="Calculate", user_id=claim.owner),
        execution_id=claim.execution, employee_id=claim.employee,
        plan=None if status == "planning_failure" else plan,
    )
    connect, cursor = backend()
    assert HistoryWriter(connect).record(auth, claim, result, 1)
    data = json.loads(cursor.execute.call_args.args[1][-1])
    assert data["status"] == ("partial" if status == "partial" else "failed")
    assert data["completed_count"] == int(status == "partial")
    if status == "planning_failure":
        assert data["task_count"] == 0 and not data["checks"]
    else:
        assert len(data["checks"]) == 2
        assert any(row["status"] == "not_applicable" and row["invocation_id"] is None
                   for row in data["checks"])


def test_finalizer_precommit_guard_and_readonly_review():
    import hashlib

    root = Path(__file__).resolve().parents[1] / "supabase"
    migration = (root / "migrations/20261217000100_history_finalizer.sql").read_text()
    guard = migration.split("do $guard$")[1].split("$guard$;")[0]
    assert migration.rstrip().endswith("$guard$;\ncommit;")
    assert "has_function_privilege(client, fn, 'EXECUTE')" in guard
    assert "pg_has_role(client, 'ghost_finalizer', 'MEMBER')" in guard
    assert "has_any_column_privilege('ghost_finalizer'" in guard
    assert "not c.relrowsecurity" in guard
    query = (root / "verification/phase6_finalizer_readonly.sql").read_text()
    body = migration.split("$body$")[1]
    assert hashlib.md5(body.encode()).hexdigest() in query
    assert query.count(";") == 1 and "as clients_excluded" in query
    assert "as client_grants_preserved" in query and "as no_extra_callers" in query


def test_rollback_probes_static_contract():
    import hashlib

    root = Path(__file__).resolve().parents[1] / "supabase"
    migration = (root / "migrations/20261217000100_history_finalizer.sql").read_text()
    checksum = hashlib.md5(migration.split("$body$")[1].encode()).hexdigest()
    a, b = [(root / f"verification/phase6_writer_{key}_rollback.sql").read_text()
            for key in ("a", "b")]
    for script in (a, b):
        sql = re.sub(r"--[^\n]*", "", script).strip().lower()
        assert sql.startswith("begin;") and sql.endswith("rollback;")
        assert not re.search(r"\b(commit|create|alter|drop|delete|update|truncate|grant)\b", sql)
        assert checksum in sql and "set local role ghost_finalizer" in sql
        assert "set local lock_timeout" in sql and "set local statement_timeout" in sql
    assert re.search("job constant uuid := '[^']+'", a)[0] in b
    assert a.index("pg_trigger") < a.index("insert into public.ghost_assignments")
    assert a.count("when insufficient_privilege") == a.count("when no_data_found") == 2
    assert a.index("when check_violation") < a.index("no partial rows") < a.index("first call")
    assert "already_recorded" in a and "History mismatch" in a
    assert "pg_sleep(15)" in a and "pid<>pg_backend_pid()" in b
    assert "when lock_not_available" in b and "INCONCLUSIVE" in b


def test_role_probe_precedes_fixtures_without_grants():
    root = Path(__file__).resolve().parents[1] / "supabase/verification"
    a = (root / "phase6_writer_a_rollback.sql").read_text()
    assert a.index("set local role ghost_finalizer;") < a.index("insert into public.")
    probe = (root / "phase6_writer_role_readonly.sql").read_text()
    sql = re.sub(r"--[^\n]*", "", probe).strip().lower()
    assert sql.startswith("begin read only;") and sql.endswith("rollback;")
    assert "pg_has_role(session_user" in sql and "set local role ghost_finalizer;" in sql
    assert "stage := 'claims setup'" in sql and "stage := 'set local role ghost_finalizer'" in sql
    assert not re.search(r"\b(grant|commit|insert|delete|update|alter|create|drop)\b", sql)


def test_pg17_optional_role_probe_is_rollback_only():
    import runpy

    root = Path(__file__).resolve().parents[1] / "supabase/verification"
    sql = runpy.run_path(str(root / "prepare_writer_probe.py"))["prepare"]().lower()
    assert sql.count("grant ") == 1 and "commit;" not in sql
    grant = sql.index("grant ghost_finalizer to postgres with set true, inherit false, admin false granted by postgres;")
    assert sql.index("and admin_option") < grant < sql.index("set local role ghost_finalizer;")
    assert sql.index("perform pg_sleep") < sql.index("raise exception using errcode='gh501'")
    assert sql.index("exception when sqlstate 'gh501'") < sql.index("rollback verification failed")
    assert sql.index("rollback verification failed") < sql.index("'ghost.writer_a','pass'")
    assert sql.rstrip().endswith("rollback;")
    assert sql.count("where m = original_membership") == 2
    assert sql.index("into strict original_membership") < grant
    restore = (root / "phase6_writer_restore_readonly.sql").read_text()
    assert "membership_fingerprint" in restore and "grantor" in restore
    assert re.search("job constant uuid := ('[^']+')", sql)[1] in restore
    for name in ("admin", "lock", "restore"):
        probe = (root / f"phase6_writer_{name}_readonly.sql").read_text().lower()
        assert not re.search(r"\b(grant|revoke|insert|alter|delete|update|commit)\b", probe)
