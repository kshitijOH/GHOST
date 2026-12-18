"""Explicit operator-only hosted acceptance. Requires approved private Storage setup."""

import logging
import os
import sys
import warnings
from getpass import GetPassWarning, getpass
from io import BytesIO
from uuid import UUID, uuid4

from openpyxl import load_workbook

from ghost.auth import AuthSession, _http, _settings
from ghost.memory.backend import ROOT, connect_writer
from ghost.memory.history import Claim
from ghost.memory.recent import FileInfo
from ghost.memory.storage import object_path, transfer
from ghost.tools.artifacts import read_verified
from scripts.check_history_acceptance import ACCOUNTS, workbook

MARKER = ROOT / ".secrets/phase6-storage.id"


def _check_book(content):
    book = load_workbook(BytesIO(content))
    try:
        sheet = book["Test amounts"]
        if (book["Calculation"]["A2"].value != 31250
                or book["Overview"]["A2"].value != "TEST DATA"
                or [sheet[c].value for c in ("B2", "B3", "B4")]
                != [12500, 18750, "=SUM(B2:B3)"]):
            raise ValueError("Unexpected test book")
    finally:
        book.close()


def _fixture(auth, owner):
    execution = uuid4()
    claim = Claim(owner, execution, "data_analyst")
    with os.fdopen(os.open(MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(str(execution))
    if not auth.claim_assignment(owner, execution, claim.employee):
        raise ValueError("Unconfirmed assignment")

    def save(item):
        data = read_verified(item)
        _check_book(data)
        row = FileInfo(owner_id=owner, execution_id=execution, artifact_id=item.id,
                       task_id=item.task_id, file_type=item.file_type, verification=item.verification,
                       size_bytes=item.size_bytes, sha256=item.sha256)
        if transfer(auth, row, upload=data) != data:
            raise ValueError("Unconfirmed upload")

    workbook(auth, claim, connect_writer, after_record=save)


def _denied(response):
    if response.status_code in (401, 403, 404):
        return
    if response.status_code == 400:
        error = response.json()
        if (str(error.get("statusCode")) in ("401", "403", "404")
                or error.get("error") in ("NoSuchKey", "not_found", "Unauthorized")):
            return
    raise ValueError("Negative control inconclusive or access granted")


def _check(first, second):
    execution = UUID(MARKER.read_text())
    history = first.recent_history()
    if history is None:
        print("Owner history unavailable or invalid")
        raise ValueError("History unavailable")
    files = [row for item in history
             if item.assignment.execution_id == execution for row in item.files]
    if len(files) != 1 or files[0].file_type != "xlsx":
        print("Expected Excel fixture absent or ambiguous in recent history")
        raise ValueError("Missing fixture")
    row = files[0]
    print("Owner history and fixture matched")
    data = transfer(first, row, report=print)
    if not data:
        raise ValueError("Missing owner copy")
    print("Verified size, MIME and SHA-256. Checking workbook contents.")
    _check_book(data)
    print("Owner readback, SHA-256, test amounts and formula passed")
    other = second.verify()
    if not other or other == row.owner_id:
        raise ValueError("Expected distinct accounts")
    path = object_path(row)
    with second._history_client(other) as (client, project):
        base = f"{project}/storage/v1/object"
        print("Checking second account")
        _denied(client.get(f"{base}/{path}"))
    _, key = _settings()
    with _http() as client:
        print("Checking anonymous access")
        _denied(client.get(f"{base}/{path}", headers={"apikey": key}))
        print("Checking public access")
        _denied(client.get(f"{base}/public/{path}"))
    print("Other user, anonymous and public access denied")


def main():
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("error", GetPassWarning)
    users = []
    stage = "operator setup"
    try:
        if not sys.stdin.isatty() or sys.argv[1:] not in (["save"], ["verify"]):
            return 1
        save = sys.argv[1] == "save"
        if save:
            if MARKER.exists() or input("Create one test assignment and private Excel copy? Type SAVE: ") != "SAVE":
                return 1
        stage = "account verification"
        for email in ACCOUNTS[:1 if save else 2]:
            auth = AuthSession()
            users.append(auth)
            auth.authenticate(email, getpass(f"{email} password (hidden): "))
            if not auth.verify():
                raise ValueError("Unverified user")
        if save:
            stage = "one fixture write and readback"
            owner = users[0].verify()
            if owner is None:
                return 1
            _fixture(users[0], owner)
            print("Private Excel copy confirmed. Run verify in a fresh process.")
        else:
            stage = "history, integrity and access checks"
            _check(*users)
        return 0
    except Exception:
        print(f"Stopped during {stage}. Inspect before retrying.", file=sys.stderr)
        return 1
    finally:
        for user in users:
            user.logout()


if __name__ == "__main__":
    raise SystemExit(main())
