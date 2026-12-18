"""Explicit local operator test only. Never mounted in Streamlit or run on import."""

import argparse
import json
import logging
import os
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from ghost import config
from ghost.auth import AuthSession
from ghost.core.executor import ExecutionPolicy
from ghost.core.models import UserObjective
from ghost.core.workflow import GhostWorkflow
from ghost.memory.backend import ROOT, approved_writer, connect_writer
from ghost.memory.history import Claim, HistoryWriter, _payload
from ghost.tools.artifacts import read_verified
from ghost.tools.builtin import build_registry
from scripts.check_writer_concurrency import calculate_and_race, check_conflict
from scripts.demo_excel import sample_plan

MANIFEST = ROOT / ".secrets/phase6-acceptance.json"
ACCOUNTS = ("ghost-test-a@example.com", "ghost-test-b@example.com")


def workbook(auth, claim, connect, *, after_record=None):
    registry = build_registry(excel=True, authorised_formulas=frozenset({
        ("Test amounts", "B4", "=SUM(B2:B3)"),
    }))
    start = monotonic()
    run = GhostWorkflow(registry, policy=ExecutionPolicy(max_api_requests=0)).run(
        UserObjective(text="Export labelled test data", user_id=claim.owner),
        plan=sample_plan(), employee_id=claim.employee, execution_id=claim.execution,
    )
    duration = monotonic() - start
    if run.status != "completed" or run.api_requests or len(run.state.artifacts) != 1:
        raise ValueError("Workbook incomplete")
    item = run.state.artifacts[0]
    try:
        data = json.loads(_payload(claim, run, duration))
        if not HistoryWriter(connect).record(auth, claim, run, duration):
            raise ValueError("History unconfirmed")
        if after_record is not None:
            after_record(item)
        return data
    finally:
        # Remove only the newly created, digest-checked workbook from this run.
        read_verified(item)
        folder = config.OUTPUT_DIR / item.task_id.hex
        (folder / item.filename).unlink()
        folder.rmdir()


def exercise(users, owners, runs, connect):
    claims = [Claim(owner, run, "data_analyst") for owner, run in zip(owners, runs, strict=True)]
    if len(claims) != 2 or None in owners or owners[0] == owners[1] or runs[0] == runs[1]:
        raise ValueError("Two identities required")
    for user, claim in zip(users, claims, strict=True):
        if not user.claim_assignment(claim.owner, claim.execution, claim.employee):
            raise ValueError("Unconfirmed claim")
    print("Two assignment claims confirmed")
    args = calculate_and_race(users[0], claims[0], connect)
    print("Distinct backends, matching lock wait, committed write and identical replay confirmed")
    check_conflict(connect, args)
    print("Committed conflict rejected")
    payloads = [json.loads(args[-1]), workbook(users[1], claims[1], connect)]
    print("Workbook history confirmed and local test workbook removed")
    for index, user in enumerate(users):
        if not user.check_history(runs[index], runs[1-index], "data_analyst", payloads[index]):
            raise ValueError("History comparison failed")
    print("Both owners matched known rows with no foreign rows returned")


def cleanup_sql():
    """Operator must review these two exact UUIDs before running the SQL once."""
    runs = [UUID(value) for value in json.loads(MANIFEST.read_text())]
    if len(set(runs)) != 2 or len(runs) != 2:
        raise ValueError("Invalid fixture IDs")
    return (ROOT / "supabase/verification/phase6_cleanup.sql.template").read_text().replace(
        "RUN_A", str(runs[0])).replace("RUN_B", str(runs[1]))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["preflight", "accept", "cleanup-sql"])
    mode = parser.parse_args(argv).mode
    logging.disable(logging.CRITICAL)
    users = []
    stage = "preflight"
    try:
        if mode == "cleanup-sql":
            print(cleanup_sql())
            return 0
        if approved_writer() is not None:
            raise ValueError("Keep dashboard writer disabled")
        with connect_writer():
            pass
        print("Restricted login, TLS and seven backend checks passed")
        if mode == "preflight":
            return 0
        stage = "operator confirmation"
        if MANIFEST.exists() or not sys.stdin.isatty():
            raise ValueError("Existing fixture or non-interactive terminal")
        if input("Create two persistent test assignments and results? Type ACCEPT: ") != "ACCEPT":
            return 1
        stage = "account verification"
        warnings.simplefilter("error", GetPassWarning)
        owners = []
        for email in ACCOUNTS:
            user = AuthSession()
            users.append(user)
            user.authenticate(email, getpass("Dedicated test account password (hidden): "))
            owner = user.verify()
            if owner is None or owner in owners:
                raise ValueError("Unverified account")
            owners.append(owner)
        stage = "fixture reservation"
        runs = [uuid4(), uuid4()]
        with os.fdopen(os.open(MANIFEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump([str(key) for key in runs], f)
        stage = "persistent test"
        exercise(users, owners, runs, connect_writer)
        print("Test rows require separate reviewed cleanup")
        return 0
    except Exception:
        print(f"Stopped during {stage}. Do not repeat. Check fixture status.", file=sys.stderr)
        return 1
    finally:
        for user in users:
            user.logout()


if __name__ == "__main__":
    raise SystemExit(main())
