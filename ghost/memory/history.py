"""Project trusted terminal runs into a single private PostgreSQL transaction."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ghost.auth import AuthSession
from ghost.core.models import ApprovalStatus, DocumentArtifact, ExcelArtifact, TaskStatus
from ghost.core.workflow import WorkflowResult
from ghost.tools.artifacts import read_verified


@dataclass(frozen=True)
class Claim:
    """Server-side binding retained only after the assignment insert was confirmed."""

    owner: UUID
    execution: UUID
    employee: str


def _payload(claim: Claim, run: WorkflowResult, duration: float) -> str:
    state, summary = run.state, run.summary
    if (not state or run.execution_id != claim.execution or state.execution_id != claim.execution
            or state.objective.user_id != claim.owner or state.employee_id != claim.employee
            or state.approval_status == ApprovalStatus.PENDING
            or state.status not in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.BLOCKED)
            or (summary and summary.state != state)):
        raise ValueError("Unbound or nonterminal workflow.")

    tasks = {task.id: task for task in state.plan.tasks} if state.plan else {}
    done = {key for key, task in tasks.items() if task.status == TaskStatus.COMPLETED}
    if summary is None:
        if tasks or run.status != "failed" or not run.error:
            raise ValueError("Missing execution summary.")
        expected = "failed"
    elif state.status == TaskStatus.COMPLETED and tasks and len(done) == len(tasks):
        expected = "completed"
    elif done:
        expected = "partial"
    elif summary.failed:
        expected = "failed"
    else:
        expected = "inconclusive" if summary.inconclusive else "blocked"

    # Recovery can produce multiple proofs. Only the final invocation counts.
    final = {proof.task_id: proof for proof in state.verifications}
    outcomes = summary.results if summary else {}
    if (run.status != expected or set(state.completed_task_ids) != done
            or {key for key, proof in final.items() if proof.passed} != done
            or final.keys() != tasks.keys() or not outcomes.keys() <= final.keys()):
        raise ValueError("Inconsistent final task evidence.")
    checks, files = [], []
    artifacts = {item.task_id: item for item in state.artifacts}
    for key in sorted(final):
        proof = final[key]
        if key not in outcomes:
            if (proof.status != "not_applicable" or proof.invocation_id or proof.evidence_refs
                    or tasks[key].status not in (TaskStatus.BLOCKED, TaskStatus.FAILED)):
                raise ValueError("Missing invocation.")
            checks.append(dict(task_id=key, invocation_id=None, status=proof.status, evidence_ref=None))
            continue
        outcome = outcomes[key]
        call, result = outcome.invocation, outcome.result
        if (call.execution_id != claim.execution or call.task_id != key
                or call.tool != tasks[key].capability or call not in state.tool_invocations
                or result not in state.tool_results or call.id != result.invocation_id
                or call.id != proof.invocation_id
                or (proof.passed and (not result.success or not result.output_ref
                                      or result.output_ref not in proof.evidence_refs))):
            raise ValueError("Unlinked task evidence.")
        checks.append(dict(task_id=key, invocation_id=call.id, status=proof.status,
                           evidence_ref=result.output_ref if result.output_ref in proof.evidence_refs else None))
        if proof.passed and call.tool in ("excel", "word", "pdf"):
            item = artifacts.get(key)
            if (not isinstance(item, (DocumentArtifact, ExcelArtifact)) or item != outcome.output
                    or {"xlsx": "excel", "docx": "word", "pdf": "pdf"}[item.file_type] != call.tool
                    or item.verification != "passed"):
                raise ValueError("Missing verified artifact.")
            read_verified(item)  # Recheck containment, size and digest immediately before writing.
            files.append(dict(task_id=key, artifact_id=item.id, file_type=item.file_type,
                              size_bytes=item.size_bytes, sha256=item.sha256))
    if len(files) != len(state.artifacts):
        raise ValueError("Unexpected artifact.")
    return json.dumps(dict(status=expected, task_count=len(tasks), completed_count=len(done),
                           duration_ms=round(duration * 1000), checks=checks, files=files),
                      default=str)


class HistoryWriter:
    """Server dependency. Factory must return a fresh transactional DB-API connection."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect

    def record(self, auth: AuthSession, claim: Claim, run: WorkflowResult, duration: float) -> bool:
        try:
            if auth.verify() != claim.owner:
                return False
            data = _payload(claim, run, duration)
            with self._connect() as connection:
                if connection.autocommit:
                    return False
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL search_path = pg_catalog, pg_temp")
                    cursor.execute("SET LOCAL statement_timeout = '8s'")
                    cursor.execute("SET LOCAL lock_timeout = '6s'")
                    cursor.execute("SET LOCAL ROLE ghost_finalizer")
                    cursor.execute(
                        "SELECT ghost_private.finalize_history(%s::uuid,%s::uuid,%s,%s::jsonb)",
                        (str(claim.owner), str(claim.execution), claim.employee, data),
                    )
                    if cursor.fetchone() not in (("recorded",), ("already_recorded",)):
                        raise ValueError("Unconfirmed result.")
            return True  # Only after the transaction context commits successfully.
        except Exception:
            # Database and validation errors may include secrets or private task data.
            return False
