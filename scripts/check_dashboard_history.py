"""One explicitly requested owner-scoped calculator write. No model or search calls."""

import json
import logging
import sys
import warnings
from getpass import GetPassWarning, getpass
from time import monotonic
from uuid import uuid4

from ghost.auth import AuthSession
from ghost.dashboard import DashboardSession
from ghost.memory.backend import approved_writer
from ghost.memory.history import Claim, _payload


def check(auth, writer):
    session = DashboardSession(auth, writer=writer)
    try:
        # The ordinary dashboard preview stays non-persistent. Claim its fresh ID
        # only for this explicit operator test before running the same callback.
        claim = Claim(session._actor, session._request_id, "data_analyst")
        if not auth.claim_assignment(claim.owner, claim.execution, claim.employee):
            return "FAIL: assignment unconfirmed"
        start = monotonic()
        session.run_local_check()
        duration = monotonic() - start
        result = session.result
        if (not result or result.status != "completed" or result.api_requests
                or not result.summary or not result.state or not result.state.plan
                or len(result.summary.verified) != 2
                or [result.summary.results[t.id].output.value for t in result.state.plan.tasks]
                != [31250, 62500]):
            return "FAIL: calculator verification"
        payload = json.loads(_payload(claim, result, duration))
        if not writer.record(auth, claim, result, duration):
            return "FAIL: history commit unconfirmed"
        # Second unused ID satisfies the existing comparison helper. This is not
        # a new cross-user isolation test.
        if not auth.check_history(claim.execution, uuid4(), claim.employee, payload):
            return "FAIL: authenticated readback unconfirmed"
        return "PASS: 31250 and 62500 verified; assignment, outcome and two checks read back"
    finally:
        session._client.close()


def main():
    logging.disable(logging.CRITICAL)
    writer = approved_writer()
    if not writer or not sys.stdin.isatty():
        return 1
    warnings.simplefilter("error", GetPassWarning)
    auth = AuthSession()
    try:
        auth.authenticate("ghost-test-a@example.com", getpass("Test A password (hidden): "))
        if not auth.verify():
            print("FAIL: sign-in unconfirmed. No assignment submitted.")
            return 1
        status = check(auth, writer)
        print(status)
        return 0 if status.startswith("PASS:") else 1
    except Exception:
        print("FAIL: check unconfirmed. Do not repeat.")
        return 1
    finally:
        auth.logout()


if __name__ == "__main__":
    raise SystemExit(main())
