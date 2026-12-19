"""Offline Google review tests. Google handlers and private argument resolution are test-only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from ghost.agents import employees
from ghost.core.executor import TaskExecutor
from ghost.core.models import ExecutionPlan, Task, utc_now
from ghost.integrations import google_approval as review
from ghost.integrations.google_actions import DRIVE_FILE, GMAIL_SEND, GoogleConnection
from ghost.memory.history import Claim
from ghost.memory.recent import FileInfo
from ghost.integrations.google_gmail import MailReceipt
from tests.test_app import configured_preview
from tests.test_google_actions import MAIL, SHEET, review as challenge_for


def setup(monkeypatch, tmp_path, tool="gmail_send", *, attachment=False):
    handler = Mock(side_effect=TimeoutError("offline-uncertain"))
    if tool == "sheets_export":
        monkeypatch.setattr("ghost.dashboard.Sheets.export", handler)
    else:
        monkeypatch.setattr("ghost.dashboard.Gmail.send", handler)
    app, llm, search = configured_preview(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"]
    owner = session._actor
    account = GoogleConnection(owner_id=owner, connection_id=uuid4(), subject="test",
                               email="owner@example.org", capabilities={DRIVE_FILE, GMAIL_SEND},
                               expires_at=utc_now() + timedelta(hours=1))
    session.google._connection = account
    role = "executive_assistant"
    args = MAIL.copy() if tool == "gmail_send" else SHEET | {
        "new_title": "Offline workbook", "spreadsheet_id": None,
    }
    data = b"offline test bytes"
    file = FileInfo(owner_id=owner, execution_id=uuid4(), task_id=uuid4(), artifact_id=uuid4(),
                    file_type="pdf", verification="passed", size_bytes=len(data),
                    sha256=sha256(data).hexdigest())
    read = Mock(return_value=data)
    if attachment:
        args["artifact_id"] = file.artifact_id
        session.storage_enabled = True
        session.history = (SimpleNamespace(assignment=file, files=(file,)),)
        monkeypatch.setattr("ghost.dashboard.transfer", read)
    task = Task(description="Test review", capability=tool, expected_output="receipt",
                completion_criteria="Independent verification", requires_approval=True,
                arguments={k: "private" for k, v in args.items() if v is not None})
    plan = ExecutionPlan(tasks=(task,))
    monkeypatch.setattr(session._workflow._planner, "create_plan", Mock(return_value=plan))
    monkeypatch.setattr(TaskExecutor, "_resolve", lambda self, run, task: dict(args))
    session.submit(session.submission_id, "Offline review", role)
    assert session.assignment.status == "awaiting_approval"
    challenge = session.pending()
    assert challenge is not None
    assert len(monkeypatch.offline_auth.claims) == 1
    llm.assert_not_called()
    search.assert_not_called()
    return SimpleNamespace(session=session, app=app, challenge=challenge, handler=handler,
                           args=args, read=read, file=file, account=account)


def click(ctx, preview, **options):
    call = ctx.challenge.invocation
    ctx.session.decide(call.execution_id, call.id, True, ticket=preview.ticket, **options)


@pytest.mark.parametrize("tool", ["gmail_send", "sheets_export"])
def test_exact_preview_then_uncertain_dispatch_only_once(monkeypatch, tmp_path, tool):
    ctx = setup(monkeypatch, tmp_path, tool)
    s = ctx.session
    s.decide(s.submission_id, ctx.challenge.invocation.id, True)
    ctx.handler.assert_not_called()
    ctx.app.run()
    assert not ctx.app.exception
    preview = s.google_preview(ctx.challenge)
    code = ctx.app.code[0].value
    if tool == "gmail_send":
        assert all(value in code for value in ("a@example.org", "Private summary", "Report"))
    else:
        assert all(value in code for value in ("Offline workbook", "Sales", "A1:B2", "=A2", "42"))
    assert any(ctx.account.email in entry.value for entry in ctx.app.text)
    ctx.app.button(key=f"approve_{preview.ticket}").click().run()
    assert not ctx.app.exception
    ctx.app.run()
    click(ctx, preview)
    ctx.handler.assert_called_once()
    assert s.assignment.state.approval_status == "approved"
    assert not s.assignment.state.recovery_counts and not s.pending()
    assert not s.assignment.summary.verified
    assert "External outcome unconfirmed" in s.review_notice
    assert len(monkeypatch.offline_auth.claims) == 1


@pytest.mark.parametrize("label", ["Reject", "Cancel"])
def test_negative_buttons_retire_request(monkeypatch, tmp_path, label):
    ctx = setup(monkeypatch, tmp_path)
    ctx.app.run()
    preview = ctx.session.google_preview(ctx.challenge)
    ctx.app.button(key=f"{label}_{ctx.challenge.invocation.id}").click().run()
    assert not ctx.app.exception
    click(ctx, preview)
    assert not ctx.session.pending()
    assert ctx.session.assignment.state.approval_status == "denied"
    ctx.handler.assert_not_called()


@pytest.mark.parametrize("change", [
    "different_user", "reconnect", "disconnect", "expired", "wrong_ticket",
    "no_claim", "changed_claim", "logout", "different_target", "body", "employee",
])
def test_changed_context_never_runs(monkeypatch, tmp_path, change):
    ctx = setup(monkeypatch, tmp_path)
    s = ctx.session
    preview = s.google_preview(ctx.challenge)
    if change == "different_user":
        s.google._connection = ctx.account.model_copy(update={"owner_id": uuid4()})
    elif change == "reconnect":
        s.google._connection = ctx.account.model_copy(update={"connection_id": uuid4()})
    elif change == "disconnect":
        s.google.clear()
    elif change == "expired":
        monkeypatch.setattr(review, "utc_now", lambda: preview.expires)
    elif change == "wrong_ticket":
        preview = replace(preview, ticket=uuid4())
    elif change == "no_claim":
        s._claim = None
    elif change == "changed_claim":
        s._claim = replace(s._claim)
    elif change == "logout":
        s.clear()
    elif change == "different_target":
        ctx.args["to"] = ("different@example.org",)
    elif change == "employee":
        s._claim = replace(s._claim, employee="research_analyst")
    else:
        ctx.args["body"] = "Changed"
    click(ctx, preview)
    ctx.handler.assert_not_called()


@pytest.mark.parametrize("changed", [True, False])
def test_attachment_readback_before_dispatch(monkeypatch, tmp_path, changed):
    ctx = setup(monkeypatch, tmp_path, attachment=True)
    preview = ctx.session.google_preview(ctx.challenge)
    assert preview.attachment == ctx.file
    assert ctx.session.google_preview(ctx.challenge) is preview
    ctx.read.assert_called_once()
    if changed:
        ctx.read.return_value = b"offline test BYTEs"
    click(ctx, preview)
    assert ctx.read.call_count == 2
    assert ctx.handler.call_count == int(not changed)


def test_simultaneous_clicks(monkeypatch, tmp_path):
    ctx = setup(monkeypatch, tmp_path)
    preview = ctx.session.google_preview(ctx.challenge)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: click(ctx, preview), range(4)))
    ctx.handler.assert_called_once()


def test_duplicate_and_resolved_destination(monkeypatch, tmp_path):
    ctx = setup(monkeypatch, tmp_path)
    session = ctx.session
    challenge = challenge_for("sheets_export", SHEET)[-1]
    call = challenge.invocation
    claim = Claim(session._actor, call.execution_id, "data_analyst")
    resolve = Mock(return_value="Private workbook")
    gate = review.GoogleReviews(session._auth, session.google, claim, Mock(), resolve)
    preview = gate.prepare(challenge)
    assert preview.destination_title == "Private workbook"
    resolve.return_value = "Renamed"
    assert not gate.consume(challenge, preview.ticket, claim)
    assert not gate.prepare(challenge)
    repeated = replace(challenge, invocation=call.model_copy(update={"task_id": uuid4(), "id": uuid4()}))
    assert not gate.prepare(repeated)
    unresolved = review.GoogleReviews(session._auth, session.google, claim, Mock())
    assert not unresolved.prepare(challenge)


def test_approved_handler_receives_exact_arguments_once(monkeypatch, tmp_path):
    ctx = setup(monkeypatch, tmp_path)
    ctx.handler.side_effect = lambda inputs, task: MailReceipt(
        message_id="offline", digest=sha256(inputs.model_dump_json().encode()).hexdigest())
    preview = ctx.session.google_preview(ctx.challenge)
    click(ctx, preview)
    click(ctx, preview)
    ctx.handler.assert_called_once()
    assert ctx.handler.call_args.args[0].model_dump_json() == preview.challenge.arguments_json
    assert ctx.session.assignment.summary.executed == (ctx.challenge.invocation.task_id,)
    assert not ctx.session.assignment.summary.verified  # No live receipt.


def test_no_google_preview_without_production_permissions(monkeypatch, tmp_path):
    profile = employees.EMPLOYEES
    ctx = setup(monkeypatch, tmp_path)
    role = "executive_assistant"
    monkeypatch.setattr(employees, "EMPLOYEES", {
        **profile, role: profile[role].model_copy(update={
            "allowed_tools": profile[role].allowed_tools - {"gmail_send"},
        }),
    })
    assert ctx.session.google_preview(ctx.challenge) is None
    ctx.session.decide(ctx.session.submission_id, ctx.challenge.invocation.id, True,
                       ticket=uuid4())
    ctx.handler.assert_not_called()


def test_expired_preview_never_rearms_on_rerender(monkeypatch, tmp_path):
    ctx = setup(monkeypatch, tmp_path)
    preview = ctx.session.google_preview(ctx.challenge)
    monkeypatch.setattr(review, "utc_now", lambda: preview.expires)
    assert not ctx.session.google_preview(ctx.challenge)
    assert not ctx.session.google_preview(ctx.challenge)
    click(ctx, preview)
    ctx.handler.assert_not_called()
