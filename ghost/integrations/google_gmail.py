"""Single-use Gmail send adapter. No mailbox read access or delivery claims."""

from __future__ import annotations

from base64 import urlsafe_b64encode
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from hashlib import sha256
from threading import Lock
from typing import TYPE_CHECKING
from uuid import UUID

from httpx import Client
from pydantic import Field

from ghost.core.budget import RequestBudget, active_scope
from ghost.core.models import Record, utc_now
from ghost.integrations.google_actions import GMAIL_SEND, GmailSend, preview_digest
from ghost.integrations.google_oauth import GoogleSession
from ghost.memory.storage import MIME_TYPES
from ghost.tools.registry import ToolSpec

if TYPE_CHECKING:
    from ghost.integrations.google_approval import Preview

_SEND = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


class MailReceipt(Record):
    message_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,256}$", repr=False)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)

    def matches(self, action: GmailSend) -> bool:
        return self.digest == sha256(action.model_dump_json().encode()).hexdigest()


GMAIL = ToolSpec(
    name="gmail_send", category="email", available=True,
    description="Gmail plain text email with to (comma-separated addresses), subject and body. "
                "Optional artifact_id of an existing verified private document. Approval required.",
    input_schema=GmailSend, output_schema=MailReceipt, side_effect="external_write",
    requires_approval=True, pass_task_id=True, request_timeout_ms=10000,
)


def _encode(action: GmailSend, preview: Preview, content: bytes | None) -> str:
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = preview.account.email
    message["To"] = ", ".join(action.to)
    message["Subject"] = action.subject
    message.set_content(action.body.encode(), maintype="text", subtype="plain", cte="base64")
    message.set_param("charset", "utf-8")
    file = preview.attachment
    if file:
        major, minor = MIME_TYPES[file.file_type].split("/")
        message.add_attachment(content, maintype=major, subtype=minor,
                               filename=f"{file.artifact_id}.{file.file_type}")
    raw = message.as_bytes()
    # Reject ambiguous addresses or header normalization that changes the preview.
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    if (parsed["To"].defects or parsed["From"].defects
            or tuple(a.addr_spec for a in parsed["To"].addresses) != action.to
            or str(parsed["From"]) != preview.account.email
            or str(parsed["Subject"]) != action.subject):
        raise ValueError("Message headers changed.")
    return urlsafe_b64encode(raw).decode("ascii")


class Gmail:
    def __init__(self, google: GoogleSession):
        self.google = google
        self.sends = RequestBudget(1)
        self._lock = Lock()
        self._permit = None

    def available(self) -> bool:
        account = self.google.connection
        return bool(account and GMAIL_SEND in account.capabilities and self.sends.remaining)

    def arm(self, preview: Preview, content: bytes | None) -> None:
        with self._lock:
            self._permit = (preview, content)

    def disarm(self) -> None:
        with self._lock:
            self._permit = None

    def send(self, action: GmailSend, task_id: UUID) -> MailReceipt:
        with self._lock:
            permit, self._permit = self._permit, None
        if not permit:
            raise PermissionError
        preview, content = permit
        account, challenge = preview.account, preview.challenge
        if (challenge.invocation.task_id != task_id or challenge.invocation.tool != GMAIL.name
                or action.model_dump_json() != challenge.arguments_json
                or preview_digest(account.owner_id, account, challenge,
                                  attachment=preview.attachment, content=content) != preview.digest):
            raise PermissionError
        raw = _encode(action, preview, content)
        with self.google.feature_access(account, GMAIL_SEND) as token:
            with Client(timeout=10, trust_env=False, follow_redirects=False) as client:
                scope = active_scope.get()
                if scope:
                    scope.check_time()
                if utc_now() >= preview.expires:
                    raise PermissionError
                self.sends.charge()
                response = client.post(_SEND, params={"fields": "id"}, json={"raw": raw},
                                       headers={"Authorization": "Bearer " + token})
                if response.status_code != 200:
                    raise ValueError("Gmail acceptance unconfirmed.")
                return MailReceipt(message_id=response.json()["id"],
                                   digest=sha256(challenge.arguments_json.encode()).hexdigest())
