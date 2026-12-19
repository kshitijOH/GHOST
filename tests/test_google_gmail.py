"""Offline Gmail acceptance through real approvals with a mocked HTTP transport."""

import json
from base64 import urlsafe_b64decode
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ghost.core.models import utc_now
from ghost.integrations.google_actions import GMAIL_SEND, GoogleConnection
from ghost.memory.recent import FileInfo
from ghost.memory.storage import MIME_TYPES
from tests.test_app import configured_preview


@pytest.fixture
def mail(monkeypatch, tmp_path):
    monkeypatch.setattr("ghost.google_views._local_dashboard", lambda: True)
    app, gemini, search = configured_preview(monkeypatch, tmp_path)
    s = app.session_state["ghost_session"]
    assert not s.registry.lookup("gmail_send").available
    s.google._connection = GoogleConnection(
        owner_id=s._actor, connection_id=uuid4(), subject="test", email="owner@example.org",
        capabilities={GMAIL_SEND}, expires_at=utc_now() + timedelta(hours=1))
    s.google._token = SecretStr("offline")
    assert s.registry.lookup("gmail_send").available
    assert "gmail_send" not in {c.name for c in s.registry.catalogue(employee_id="data_analyst")}
    send = Mock(return_value=httpx.Response(200, json={"id": "abc123"}))
    monkeypatch.setattr("ghost.integrations.google_gmail.Client", lambda **kw: httpx.Client(
        transport=httpx.MockTransport(send), **kw))
    yield s, send, app
    gemini.assert_not_called()
    search.assert_not_called()


def approve(s, preview):
    call = preview.challenge.invocation
    s.decide(call.execution_id, call.id, True, ticket=preview.ticket)


def message(send):
    send.assert_called_once()
    req = send.call_args.args[0]
    assert req.method == "POST" and req.url.host == "gmail.googleapis.com"
    assert req.url.path == "/gmail/v1/users/me/messages/send"
    assert req.headers["authorization"] == "Bearer offline"
    raw = urlsafe_b64decode(json.loads(req.content)["raw"])
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    assert msg["From"] == "owner@example.org" and not msg["Cc"] and not msg["Bcc"]
    return msg


def test_review_and_send_once(mail):
    s, send, app = mail
    app.run()
    for widget in app.text_input:
        if widget.label == "Subject":
            widget.set_value("Report ₹")
        if widget.label.startswith("To ("):
            widget.set_value("a@example.org,b@example.org")
    next(w for w in app.text_area if w.label == "Plain-text body").set_value("Example\n<text>")
    next(b for b in app.button if b.label == "Review email").click().run()
    assert not app.exception
    preview = s.google_preview(s.pending())
    assert "b@example.org" in app.code[0].value
    send.assert_not_called()
    app.button(key=f"approve_{preview.ticket}").click().run()
    assert not app.exception and s.assignment.summary.verified
    assert any("Delivery is unconfirmed" in w.value for w in app.success)
    app.run()
    approve(s, preview)
    msg = message(send)
    assert msg["Subject"] == "Report ₹" and msg["To"] == "a@example.org, b@example.org"
    assert msg.get_content_type() == "text/plain" and msg.get_content() == "Example\n<text>"
    assert not s.gmail.available() and s.gmail.sends.used == 1


@pytest.mark.parametrize("kind", ["xlsx", "docx", "pdf"])
def test_exact_attachment(mail, monkeypatch, kind):
    s, send, _ = mail
    data = b"offline file bytes"
    file = FileInfo(owner_id=s._actor, execution_id=uuid4(), task_id=uuid4(), artifact_id=uuid4(),
                    file_type=kind, verification="passed", size_bytes=len(data),
                    sha256=sha256(data).hexdigest())
    s.history = (SimpleNamespace(assignment=file, files=(file,)),)
    s.storage_enabled = True
    fetch = Mock(return_value=data)
    monkeypatch.setattr("ghost.dashboard.transfer", fetch)
    s.submit_email(s.submission_id, "a@example.org", "Report", "Body", file.artifact_id)
    preview = s.google_preview(s.pending())
    assert preview.attachment == file
    approve(s, preview)
    assert fetch.call_count == 2 and s.assignment.summary.verified
    part, = message(send).iter_attachments()
    assert part.get_filename() == f"{file.artifact_id}.{kind}"
    assert part.get_content_type() == MIME_TYPES[kind] and part.get_payload(decode=True) == data


@pytest.mark.parametrize("failure", ["timeout", "missing", "invalid", "quota"])
def test_unknown_no_retry(mail, failure):
    s, send, _ = mail
    if failure == "timeout":
        send.side_effect = httpx.ReadTimeout("private")
    else:
        send.return_value = httpx.Response(429 if failure == "quota" else 200,
                                           json={} if failure == "missing" else {"id": ""})
    s.submit_email(s.submission_id, "a@example.org", "Report", "Body")
    preview = s.google_preview(s.pending())
    approve(s, preview)
    approve(s, preview)
    send.assert_called_once()
    assert not s.assignment.summary.verified and not s.assignment.state.recovery_counts
    assert "unconfirmed" in s.review_notice and not s.gmail.available()
