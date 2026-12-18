"""Claim a submission through the restricted Supabase Data API."""

from uuid import UUID

import httpx


def insert_assignment(
    client: httpx.Client, project: str, owner: UUID, execution: UUID, employee: str,
) -> bool:
    """Require confirmation of the exact new row. Never upsert or replay a claim."""
    fields = {"execution_id": str(execution), "employee_id": employee}
    response = client.post(
        f"{project}/rest/v1/ghost_assignments",
        params={"select": "owner_id,execution_id,employee_id"},
        headers={"Prefer": "return=representation"},
        json=fields,
    )
    return response.status_code == 201 and response.json() == [
        {**fields, "owner_id": str(owner)}
    ]


def matches_history(client: httpx.Client, project: str, owner: UUID, employee: str,
                    execution: UUID, other: UUID, payload: dict) -> bool:
    """Check both known executions in one scope. Never return a foreign row."""
    if execution == other:
        return False
    keys = {"owner_id": str(owner), "execution_id": str(execution)}
    sets = {
        "assignments": ("employee_id", [{"employee_id": employee}]),
        "outcomes": ("status,task_count,completed_count,duration_ms",
                     [{k: payload[k] for k in ("status", "task_count", "completed_count", "duration_ms")}]),
        "verifications": ("task_id,status,invocation_id,evidence_ref", payload["checks"]),
        "artifacts": ("task_id,artifact_id,file_type,size_bytes,sha256", payload["files"]),
    }
    for table, (columns, rows) in sets.items():
        # Do not filter by owner here. RLS must remove the other known fixture.
        params = {"select": f"owner_id,execution_id,{columns}",
                  "execution_id": f"in.({execution},{other})"}
        if table in ("verifications", "artifacts"):
            params["order"] = "task_id.asc"
        response = client.get(f"{project}/rest/v1/ghost_{table}", params=params)
        if response.status_code != 200 or response.json() != [{**keys, **row} for row in rows]:
            return False
    return True
