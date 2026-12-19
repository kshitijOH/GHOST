"""Offline integration of Google interrupts with the durable assignment claim."""

from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from ghost.core.models import utc_now
from ghost.integrations import google_gmail, google_oauth, google_sheets
from ghost.integrations.google_actions import DRIVE_FILE, GMAIL_SEND, GoogleConnection
from tests.auth_support import sign_in
from tests.test_restart_safety import workspace


def propose(session, scope):
    if scope == GMAIL_SEND:
        session.submit_email(session.submission_id, "test@example.org", "Offline", "Test")
    else:
        session.submit_sheet(session.submission_id, "Offline", "Amounts", "[[42]]")


@pytest.mark.parametrize("scope", [DRIVE_FILE, GMAIL_SEND])
@pytest.mark.parametrize("failure", ["pending", "disconnect", "timeout", 401, 403, 503])
def test_google_claim_survives_restart(monkeypatch, tmp_path, scope, failure):
    app, first, service, generate, search = workspace(monkeypatch, tmp_path)
    ref = app.query_params["request"]
    account = GoogleConnection(
        owner_id=first._actor, connection_id=uuid4(), subject="offline",
        email="owner@example.org", capabilities={scope},
        expires_at=utc_now() + timedelta(hours=1),
    )
    first.google._connection = account
    first.google._token = SecretStr("offline")
    send = Mock()
    if failure == "timeout":
        send.side_effect = httpx.ReadTimeout("private-marker")
    elif isinstance(failure, int):
        send.return_value = httpx.Response(failure, text="private-marker")
    for module in (google_gmail, google_sheets):
        monkeypatch.setattr(module, "Client", lambda **kw: httpx.Client(
            transport=httpx.MockTransport(send), **kw))

    propose(first, scope)
    preview = first.google_preview(first.pending())
    call = preview.challenge.invocation
    send.assert_not_called()
    if failure == "disconnect":
        revoke = Mock(return_value=httpx.Response(200))
        monkeypatch.setattr(google_oauth, "_http", lambda: httpx.Client(
            transport=httpx.MockTransport(revoke)))
        first.google.disconnect(account.connection_id, confirmed=True)
        revoke.assert_called_once()
        assert first.google.connection is None
    if failure != "pending":
        first.decide(call.execution_id, call.id, True, ticket=preview.ticket)
        assert not first.assignment.summary.verified
        assert not first.assignment.state.recovery_counts
        assert "private-marker" not in str((first.issue, first.review_notice, first.assignment))
    attempts = 0 if failure in ("pending", "disconnect") else 1
    assert send.call_count == attempts

    first.clear()
    restarted = AppTest.from_file("../app.py")
    restarted.query_params["request"] = ref
    sign_in(restarted.run(timeout=15))
    fresh = restarted.session_state["ghost_session"]
    assert fresh.submitted and fresh.submission_id == call.execution_id
    assert fresh.google.connection is None and fresh.pending() is None
    assert not fresh.gmail.available() and not fresh.sheets.available()
    fresh.decide(call.execution_id, call.id, True, ticket=preview.ticket)
    propose(fresh, scope)
    assert fresh.assignment is None and len(service.claims) == 1
    assert send.call_count == attempts
    generate.assert_not_called()
    search.assert_not_called()
