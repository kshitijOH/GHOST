"""One live Google review per claimed execution. No provider dispatch or OAuth tokens."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from threading import Lock
from uuid import UUID, uuid4

from ghost.auth import AuthSession
from ghost.core.models import utc_now
from ghost.integrations.google_actions import GmailSend, GoogleConnection, SheetExport, preview_digest
from ghost.integrations.google_oauth import GoogleSession
from ghost.memory.history import Claim
from ghost.memory.recent import FileInfo
from ghost.tools.registry import ApprovalChallenge

SCHEMAS = {"gmail_send": GmailSend, "sheets_export": SheetExport}


@dataclass(frozen=True, repr=False)
class Preview:
    ticket: UUID
    challenge: ApprovalChallenge
    account: GoogleConnection
    expires: datetime
    digest: str
    attachment: FileInfo | None
    destination_title: str | None


class GoogleReviews:
    """The instance and random ticket belong to one login and one confirmed claim."""

    def __init__(self, auth: AuthSession, google: GoogleSession, claim: Claim,
                 read_file: Callable[[UUID], tuple[FileInfo, bytes]],
                 resolve_title: Callable[[str], str] | None = None):
        self._auth = auth
        self._google = google
        self._claim = claim
        self._read_file = read_file
        self._resolve_title = resolve_title
        self._pending: Preview | None = None
        self._tasks: set[UUID] = set()
        self._actions: set[bytes] = set()
        self._lock = Lock()

    def _snapshot(self, challenge: ApprovalChallenge, ticket: UUID) -> tuple[Preview, bytes | None]:
        call = challenge.invocation
        owner = self._claim.owner
        account = self._google.connection
        if (not account or account.owner_id != owner or call.execution_id != self._claim.execution
                or call.tool not in SCHEMAS or not self._auth.active_for(owner)):
            raise ValueError("Unbound action.")
        expires = min(call.requested_at + timedelta(minutes=5), account.expires_at)
        if not call.requested_at <= utc_now() < expires:
            raise ValueError("Expired action.")
        action = SCHEMAS[call.tool].model_validate_json(challenge.arguments_json, strict=True)
        attachment = content = title = None
        if isinstance(action, GmailSend) and action.artifact_id:
            attachment, content = self._read_file(action.artifact_id)
        if isinstance(action, SheetExport):
            title = action.new_title
            if action.spreadsheet_id and self._resolve_title:
                title = self._resolve_title(action.spreadsheet_id)
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Unverified destination.")
        digest = preview_digest(owner, account, challenge, attachment=attachment, content=content)
        if self._google.connection != account or utc_now() >= expires:
            raise ValueError("Changed or expired connection.")
        return Preview(ticket, challenge, account, expires, digest, attachment, title), content

    def prepare(self, challenge: ApprovalChallenge) -> Preview | None:
        """Rerenders reuse the snapshot. Never silently replace a changed proposal."""
        with self._lock:
            prior = self._pending
            if prior:
                if (prior.challenge == challenge and self._google.connection == prior.account
                        and self._auth.active_for(self._claim.owner) and utc_now() < prior.expires):
                    return prior
                self._pending = None
                return None
            call = challenge.invocation
            key = sha256((call.tool + "\0" + challenge.arguments_json).encode()).digest()
            if call.task_id in self._tasks or key in self._actions:
                return None
            try:
                preview, _ = self._snapshot(challenge, uuid4())
            except Exception:
                return None  # Do not disclose provider or artifact errors.
            self._tasks.add(call.task_id)
            self._actions.add(key)
            self._pending = preview
            return preview

    def discard(self) -> None:
        with self._lock:
            self._pending = None

    def consume(self, challenge: ApprovalChallenge, ticket: UUID, claim: Claim
                ) -> tuple[Preview, bytes | None] | None:
        """Consume before revalidation, including failures and uncertain outcomes."""
        with self._lock:
            preview, self._pending = self._pending, None
            if (not preview or preview.ticket != ticket or claim is not self._claim
                    or preview.challenge != challenge or utc_now() >= preview.expires):
                return None
            try:
                if self._auth.verify() != claim.owner:
                    return None
                fresh, content = self._snapshot(challenge, ticket)
                return (fresh, content) if fresh == preview else None
            except Exception:
                return None
