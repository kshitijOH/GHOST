"""Read-only projections of the latest owner-scoped assignment records."""

from typing import Literal
from uuid import UUID

import httpx
from pydantic import Field

from ghost.core.models import Count, EmployeeId, Record, Timestamp, VerificationStatus

LIMIT = 20


class Entry(Record):
    owner_id: UUID
    execution_id: UUID


class Assignment(Entry):
    employee_id: EmployeeId
    created_at: Timestamp


class Outcome(Entry):
    status: Literal["completed", "partial", "failed", "blocked", "inconclusive"]
    task_count: Count
    completed_count: Count
    duration_ms: Count
    recorded_at: Timestamp


class Check(Entry):
    task_id: UUID
    status: VerificationStatus
    invocation_id: UUID | None
    evidence_ref: UUID | None
    recorded_at: Timestamp


class FileInfo(Entry):
    artifact_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    task_id: UUID
    file_type: Literal["xlsx", "docx", "pdf"]
    size_bytes: int = Field(strict=True, gt=0, le=5_000_000)
    verification: Literal["passed"]


class HistoryItem(Record):
    assignment: Assignment
    outcome: Outcome | None
    checks: tuple[Check, ...]
    files: tuple[FileInfo, ...]


def recent(client: httpx.Client, project: str, owner: UUID) -> tuple[HistoryItem, ...]:
    """No client-supplied IDs. Reject the whole snapshot on any scope or evidence mismatch."""
    def read(table, model, **params):
        response = client.get(f"{project}/rest/v1/ghost_{table}", params={
            "select": ",".join(model.model_fields), "owner_id": f"eq.{owner}", **params,
        })
        response.raise_for_status()
        rows = response.json()
        if response.status_code != 200 or not isinstance(rows, list):
            raise ValueError("Invalid history response")
        data = [model.model_validate(row) for row in rows]
        if any(row.owner_id != owner for row in data):
            raise ValueError("History ownership mismatch")
        return data

    assignments = read("assignments", Assignment, order="created_at.desc,execution_id.desc",
                       limit=LIMIT)
    if not assignments:
        return ()
    ids = {row.execution_id for row in assignments}
    if len(ids) != len(assignments) or len(ids) > LIMIT:
        raise ValueError("Invalid history page")
    scope = "in.(" + ",".join(sorted(map(str, ids))) + ")"
    outcomes = read("outcomes", Outcome, execution_id=scope)
    checks = read("verifications", Check, execution_id=scope, order="recorded_at.asc,task_id.asc")
    files = read("artifacts", FileInfo, execution_id=scope)
    if any(row.execution_id not in ids for row in (*outcomes, *checks, *files)):
        raise ValueError("Unexpected execution")
    by_id = {row.execution_id: row for row in outcomes}
    if len(by_id) != len(outcomes):
        raise ValueError("Duplicate outcome")
    items = []
    for assignment in assignments:
        key = assignment.execution_id
        outcome = by_id.get(key)
        proofs = tuple(row for row in checks if row.execution_id == key)
        artifacts = tuple(row for row in files if row.execution_id == key)
        passed = {p.task_id for p in proofs if p.status == VerificationStatus.PASSED
                  and p.invocation_id and p.evidence_ref}
        if (len({p.task_id for p in proofs}) != len(proofs)
                or len(passed) != sum(p.status == VerificationStatus.PASSED for p in proofs)
                or len({a.task_id for a in artifacts}) != len(artifacts)
                or any(a.task_id not in passed for a in artifacts)
                or len(proofs) != (outcome.task_count if outcome else 0)
                or len(passed) != (outcome.completed_count if outcome else 0)
                or (outcome and outcome.status == "completed" and (not proofs or len(passed) != len(proofs)))):
            raise ValueError("Incomplete history")
        items.append(HistoryItem(assignment=assignment, outcome=outcome, checks=proofs, files=artifacts))
    return tuple(items)
