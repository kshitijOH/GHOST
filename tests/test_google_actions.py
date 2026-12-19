"""Offline contracts only. No Google clients or network connections."""

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from ghost.core.models import RecoveryDecision, utc_now
from ghost.core.recovery import RecoveryPolicy
from ghost.integrations.google_actions import (
    DRIVE_FILE, GMAIL_SEND, GmailSend, GoogleConnection, SheetExport, preview_digest,
)
from ghost.memory.recent import FileInfo
from ghost.tools.builtin import build_registry
from ghost.tools.registry import ToolRegistry, ToolSpec


@pytest.fixture
def connection():
    return GoogleConnection(owner_id=uuid4(), connection_id=uuid4(), subject="test-account",
                            email="owner@example.org", capabilities={DRIVE_FILE, GMAIL_SEND},
                            expires_at=utc_now() + timedelta(minutes=10))


MAIL = dict(to=("a@example.org",), subject="Report", body="Private summary")
SHEET = dict(spreadsheet_id="chosen", tab="Sales", rows=(("Label", "Value"), ("=A2", 42)))


def review(tool, args):
    schema = GmailSend if tool == "gmail_send" else SheetExport
    spec = ToolSpec(name=tool, description="Offline preview", category="test",
                    side_effect="external_write", input_schema=schema, output_schema=schema,
                    available=True)
    registry = ToolRegistry()
    handler = Mock()
    registry.register(spec, handler)
    challenge = registry.prepare_review(tool, args, execution_id=uuid4(), task_id=uuid4())
    handler.assert_not_called()
    return registry, handler, spec, challenge


@pytest.mark.parametrize("tool,args", [("gmail_send", MAIL), ("sheets_export", SHEET)])
def test_real_registry_gate_no_replay_or_provider_retry(tool, args, connection):
    assert tool not in {spec.name for spec in build_registry().discover()}
    registry, handler, spec, challenge = review(tool, args)
    digest = preview_digest(connection.owner_id, connection, challenge)
    assert len(digest) == 64
    call = challenge.invocation
    context = dict(execution_id=call.execution_id, task_id=call.task_id, challenge=challenge)
    assert registry.invoke(tool, args, **context).result.error == "approval_required"
    with pytest.raises(ValueError):
        registry.invoke(tool, args, **context)
    handler.assert_not_called()
    decision = RecoveryPolicy().decide("timeout", spec, args, reviewed=True,
                                       attempts=0, total=0, client_limit=None)
    assert decision.decision == RecoveryDecision.STOP


@pytest.mark.parametrize("change", [
    {"to": ("b@example.org",)}, {"subject": "Updated"}, {"body": "Updated"},
])
def test_message_binding(connection, change):
    challenge = review("gmail_send", MAIL)[-1]
    modified = replace(challenge, arguments_json=GmailSend(**(MAIL | change)).model_dump_json())
    assert preview_digest(connection.owner_id, connection, challenge) != preview_digest(
        connection.owner_id, connection, modified)
    assert "Private summary" not in repr(challenge)
    assert connection.email not in repr(connection)


@pytest.mark.parametrize("change", [
    {"spreadsheet_id": "other"}, {"tab": "Other"}, {"rows": (("Label", "Value"), ("=A2", "42"))},
    {"spreadsheet_id": None, "new_title": "New file"},
])
def test_destination_and_exact_cell_binding(connection, change):
    challenge = review("sheets_export", SHEET)[-1]
    modified = replace(challenge, arguments_json=SheetExport(**(SHEET | change)).model_dump_json())
    assert preview_digest(connection.owner_id, connection, challenge) != preview_digest(
        connection.owner_id, connection, modified)


def test_context_and_account_binding(connection):
    c = review("gmail_send", MAIL)[-1]
    owner = connection.owner_id
    initial = preview_digest(owner, connection, c)
    for field in ("execution_id", "task_id", "id", "input_ref"):
        changed = replace(c, invocation=c.invocation.model_copy(update={field: uuid4()}))
        assert preview_digest(owner, connection, changed) != initial
    for field, value in (("connection_id", uuid4()), ("subject", "other"),
                         ("email", "second@example.org")):
        assert preview_digest(owner, connection.model_copy(update={field: value}), c) != initial
    for update in ({"owner_id": uuid4()}, {"capabilities": frozenset({DRIVE_FILE})},
                   {"expires_at": utc_now()}):
        with pytest.raises(ValueError):
            preview_digest(owner, connection.model_copy(update=update), c)
    with pytest.raises(ValueError):
        preview_digest(owner, connection, replace(c, arguments_json=c.arguments_json + " "))


def test_attachment_owner_and_bytes(connection):
    body = b"offline"
    row = FileInfo(owner_id=connection.owner_id, artifact_id=uuid4(), execution_id=uuid4(),
                   task_id=uuid4(), size_bytes=len(body), file_type="pdf", verification="passed",
                   sha256=sha256(body).hexdigest())
    c = review("gmail_send", MAIL | {"artifact_id": row.artifact_id})[-1]

    def digest(file, data):
        return preview_digest(connection.owner_id, connection, c, attachment=file, content=data)

    original = digest(row, body)
    changed = row.model_copy(update={"sha256": sha256(b"changed").hexdigest()})
    assert digest(changed, b"changed") != original
    for bad, content in ((row, b"changed"), (None, None),
                         (row.model_copy(update={"owner_id": uuid4()}), body),
                         (row.model_copy(update={"artifact_id": uuid4()}), body)):
        with pytest.raises(ValueError):
            digest(bad, content)


@pytest.mark.parametrize("change", [
    {"to": ("a@example.org\r\nBcc: b@example.org",)}, {"to": ()}, {"to": ("a@b",)},
    {"subject": "A\nB"}, {"bcc": "other@example.org"}, {"body": "token=hidden"},
    {"to": ("a@example.org", "A@example.org")},
])
def test_reject_invalid_mail(change):
    with pytest.raises(ValidationError):
        GmailSend(**(MAIL | change))


@pytest.mark.parametrize("change", [
    {"new_title": "Ambiguous"}, {"spreadsheet_id": None}, {"spreadsheet_id": "../unsafe"},
    {"tab": "X:Y"}, {"rows": ((1,), (2, 3))}, {"rows": ((float("nan"),),)},
    {"rows": ((2**53,),)}, {"rows": ((" silently changed ",),)},
])
def test_reject_invalid_sheet(change):
    with pytest.raises(ValidationError):
        SheetExport(**(SHEET | change))
