"""Controlled integration helper only. No CLI, credentials or default connection.

Requires an approved dedicated test account and permission to persist one real
calculator assignment. Never call from the dashboard or retry automatically.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from uuid import uuid4

from psycopg.errors import RaiseException

from ghost.auth import AuthSession
from ghost.core.executor import ExecutionPolicy
from ghost.core.models import UserObjective
from ghost.core.workflow import GhostWorkflow
from ghost.memory.history import Claim, _payload
from ghost.tools.builtin import build_registry
from scripts.demo_executor import calculator_plan

_CALL = "SELECT ghost_private.finalize_history(%s::uuid,%s::uuid,%s,%s::jsonb)"
_WAIT = """
SELECT EXISTS (
    SELECT FROM pg_catalog.pg_locks held
    JOIN pg_catalog.pg_locks waiting
      USING (locktype, database, classid, objid, objsubid)
    WHERE held.locktype='advisory' AND held.granted AND NOT waiting.granted
      AND held.pid=pg_backend_pid() AND waiting.pid=%s
      AND held.mode='ExclusiveLock' AND waiting.mode='ExclusiveLock'
      AND held.objsubid=1 AND held.classid::bigint=((hashtextextended(%s,0)>>32)&4294967295)
      AND held.objid::bigint=(hashtextextended(%s,0)&4294967295)
)
"""


def _prepare(connection):
    if connection.autocommit:
        raise ValueError("Transaction required")
    cursor = connection.cursor()
    cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    cursor.execute("SET LOCAL search_path = pg_catalog, pg_temp")
    cursor.execute("SET LOCAL statement_timeout = '8s'")
    cursor.execute("SET LOCAL lock_timeout = '6s'")
    cursor.execute("SET LOCAL ROLE ghost_finalizer")
    cursor.execute("SELECT pg_backend_pid(), current_user")
    pid, role = cursor.fetchone()
    if role != "ghost_finalizer":
        raise ValueError("Restricted role required")
    return cursor, pid


def _call(cursor, args):
    cursor.execute(_CALL, args)
    return cursor.fetchone()


def _race(connect, args):
    # B must stay open until A has committed or rolled back, even on timeout.
    with ThreadPoolExecutor(max_workers=1) as pool, connect() as second:
        b, pid_b = _prepare(second)
        with connect() as first:
            a, pid_a = _prepare(first)
            if pid_a == pid_b:
                raise ValueError("Independent sessions required")
            if _call(a, args) != ("recorded",):
                raise ValueError("Expected fresh execution")
            competing = pool.submit(_call, b, args)
            deadline = monotonic() + 3
            while not competing.done() and monotonic() < deadline:
                a.execute(_WAIT, (pid_b, args[1], args[1]))
                if a.fetchone() == (True,):
                    break
                sleep(0.1)
            else:
                raise ValueError("Contention not observed")
        if competing.result(timeout=9) != ("already_recorded",):
            raise ValueError("Unexpected replay")


def check_conflict(connect, args):
    """Use a fresh transaction. Roll back even if an unexpected write succeeds."""
    data = json.loads(args[-1])
    data["duration_ms"] += 1
    with connect() as connection:
        cursor, _ = _prepare(connection)
        try:
            _call(cursor, (*args[:-1], json.dumps(data)))
        except RaiseException as exc:
            if exc.diag.message_primary != "History mismatch":
                raise
        else:
            raise ValueError("Conflicting replay accepted")
        finally:
            connection.rollback()


def calculate_and_race(auth: AuthSession, claim: Claim, connect):
    start = monotonic()
    result = GhostWorkflow(build_registry(), policy=ExecutionPolicy(max_api_requests=0)).run(
        UserObjective(text="Calculate the sum and double it.", user_id=claim.owner),
        plan=calculator_plan(), employee_id=claim.employee, execution_id=claim.execution,
    )
    duration = monotonic() - start
    data = _payload(claim, result, duration)
    if result.status != "completed" or auth.verify() != claim.owner:
        raise ValueError("Execution or identity unconfirmed")
    args = (str(claim.owner), str(claim.execution), claim.employee, data)
    _race(connect, args)
    return args


def check_dedicated_account(auth: AuthSession, connect, *, approve_test_write=False) -> str:
    """Use only a reviewed, TLS-verified transactional connection factory."""
    if approve_test_write is not True:
        return "disabled"
    stage = "identity"
    try:
        owner = auth.verify()
        if not owner:
            return "identity rejected"
        claim = Claim(owner, uuid4(), "data_analyst")
        stage = "assignment"
        if not auth.claim_assignment(owner, claim.execution, claim.employee):
            return "assignment unconfirmed"
        stage = "concurrent finalization"
        calculate_and_race(auth, claim, connect)
        return "contention observed and replay confirmed"
    except Exception:
        return f"{stage} unconfirmed; check stored rows before any retry"
