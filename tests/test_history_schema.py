"""Offline contract checks on migration text. No database or RLS execution."""

import re
from pathlib import Path
from typing import get_args

import pytest

from ghost.core.models import EmployeeId, VerificationStatus
from ghost.core.workflow import Status
from ghost.tools.artifacts import MAX_BYTES

MIGRATION = (Path(__file__).resolve().parents[1] / "supabase" / "migrations"
             / "20261216000100_assignment_history.sql")
SQL = " ".join(re.sub(r"--[^\n]*", "", MIGRATION.read_text()).split()).lower()
STATEMENTS = [statement.strip() for statement in SQL.split(";") if statement.strip()]
COLUMNS = {
    "assignments": "owner_id execution_id employee_id created_at",
    "outcomes": "owner_id execution_id status task_count completed_count duration_ms recorded_at",
    "verifications": "owner_id execution_id task_id invocation_id status evidence_ref recorded_at",
    "artifacts": "owner_id execution_id task_id artifact_id verification file_type size_bytes sha256 created_at",
}
OWNER = "owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false'"


def table(name):
    prefix = f"create table public.ghost_{name} ("
    body, = [s[len(prefix):-1] for s in STATEMENTS if s.startswith(prefix)]
    return body


def test_transaction_and_no_executable_objects():
    assert STATEMENTS[0] == "begin" and STATEMENTS[-1] == "commit"
    assert all(s.startswith(("create table ", "create index ", "alter table ",
                             "create policy ", "revoke ", "grant ")) for s in STATEMENTS[1:-1])
    assert SQL.count("create table ") == len(COLUMNS)
    assert SQL.count("create policy ") == 5
    assert SQL.count("alter table ") == 4


@pytest.mark.parametrize("name", COLUMNS)
def test_allowlisted_columns_and_owner_policy(name):
    body = table(name)
    # Split only at top-level commas, ignoring the contents of constraints.
    while "(" in body:
        flattened = re.sub(r"\([^()]*\)", "", body)
        assert flattened != body
        body = flattened
    names = [part.split()[0] for part in body.split(",")]
    assert [n for n in names if n not in {"primary", "foreign", "check", "unique"}] == (
        COLUMNS[name].split()
    )
    assert "owner_id uuid not null" in body and "execution_id uuid not null" in body
    assert "timestamptz not null default now" in body
    assert f"alter table public.ghost_{name} enable row level security" in STATEMENTS
    assert (f"create policy {name}_read on public.ghost_{name} for select to authenticated "
            f"using ({OWNER})") in STATEMENTS


def test_only_submission_columns_are_client_writable():
    tables = ", ".join("public.ghost_" + name for name in COLUMNS)
    assert [s for s in STATEMENTS if s.startswith(("grant ", "revoke "))] == [
        f"revoke all on {tables} from public, anon, authenticated",
        f"grant select on {tables} to authenticated",
        "grant insert (execution_id, employee_id) on public.ghost_assignments to authenticated",
    ]
    assert ("create policy assignments_submit on public.ghost_assignments "
            f"for insert to authenticated with check ({OWNER})") in STATEMENTS
    assert "default auth.uid() references auth.users(id) on delete cascade" in table("assignments")


def test_owner_bound_foreign_keys_and_duplicate_prevention():
    for child, parent in [("outcomes", "assignments"), ("verifications", "outcomes")]:
        assert "primary key (owner_id, execution_id)" in table(parent)
        assert ("foreign key (owner_id, execution_id) references "
                f"public.ghost_{parent} (owner_id, execution_id) on delete cascade") in table(child)
    assert "primary key (owner_id, execution_id, task_id)" in table("verifications")
    assert "on public.ghost_assignments (owner_id, created_at desc, execution_id)" in SQL


def test_only_verified_artifact_metadata():
    artifacts = table("artifacts")
    assert "primary key (owner_id, artifact_id)" in artifacts
    assert "unique (owner_id, execution_id, task_id)" in artifacts
    assert "check (verification = 'passed')" in artifacts
    assert ("foreign key (owner_id, execution_id, task_id, verification) references "
            "public.ghost_verifications (owner_id, execution_id, task_id, status)") in artifacts
    assert "unique (owner_id, execution_id, task_id, status)" in table("verifications")
    assert "invocation_id is not null and evidence_ref is not null" in table("verifications")
    assert f"size_bytes between 1 and {MAX_BYTES}" in artifacts
    assert "sha256 ~ '^[0-9a-f]{64}$'" in artifacts
    assert "file_type in ('xlsx', 'docx', 'pdf')" in artifacts


def test_model_alignment_and_terminal_history_only():
    for name, field, expected in [
        ("assignments", "employee_id", set(get_args(EmployeeId))),
        ("outcomes", "status", set(get_args(Status)) - {"awaiting_approval"}),
        ("verifications", "status", {s.value for s in VerificationStatus}),
    ]:
        values = table(name).split(f"{field} in (", 1)[1].split(")", 1)[0]
        assert set(re.findall(r"'(\w+)'", values)) == expected
    assert "completed_count between 0 and task_count" in table("outcomes")
    assert "duration_ms >= 0" in table("outcomes")


def test_post_migration_checks_are_metadata_only():
    """Static guard for the separate SQL Editor inspection script."""
    path = MIGRATION.parents[1] / "verification" / "phase6_history_readonly.sql"
    sql = re.sub(r"--[^\n]*", "", path.read_text()).lower()
    queries = [q.strip() for q in sql.split(";") if q.strip()]
    assert len(queries) == 6
    for query in queries:
        assert query.startswith("select ")
        relations = re.findall(r"\b(?:from|join)\s+([\w.]+)", query)
        assert relations and all(name.startswith("pg_catalog.") for name in relations)
        assert not re.search(r"\b(into|update|delete|insert|alter|drop|grant|revoke|call)\b",
                             re.sub(r"'[^']*'", "", query))
        assert all(f"'ghost_{name}'" in query for name in COLUMNS)
    for check in ("relrowsecurity", "pg_get_constraintdef", "pg_indexes", "pg_policies",
                  "has_table_privilege", "has_any_column_privilege", "has_column_privilege"):
        assert check in sql
