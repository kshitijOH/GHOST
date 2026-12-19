"""Offline Google action contracts. No credentials, OAuth client or dispatch."""

import json
import math
from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BeforeValidator, Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from ghost.core.models import Record, Text, Timestamp, utc_now
from ghost.memory.recent import FileInfo
from ghost.tools.registry import ApprovalChallenge

DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
IDENTITY_SCOPES = ("openid", "email")
REDIRECT_URI = "http://127.0.0.1:8765/oauth2/callback"

# Intentionally narrow: plain ASCII mailboxes only, no display names or lists.
Mailbox = Annotated[str, Field(
    max_length=254, pattern=(
        r"^[A-Za-z0-9_+%-]+(\.[A-Za-z0-9_+%-]+)*@"
        r"([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"
    ),
)]


def _exact(value: object) -> object:
    if isinstance(value, str) and value != value.strip():
        raise ValueError("Remove surrounding whitespace before preview.")
    return value


ExactText = Annotated[Text, BeforeValidator(_exact)]
Line = Annotated[ExactText, Field(max_length=150, pattern=r"^[^\x00-\x1f\x7f]+$")]


class GoogleConnection(Record):
    """Private snapshot supplied only by the server after identity verification."""

    owner_id: UUID
    connection_id: UUID
    subject: Annotated[str, Field(min_length=1, max_length=255, repr=False)]
    email: Mailbox = Field(repr=False)
    expires_at: Timestamp
    # Only granted feature scopes. Identity claims are verified separately.
    capabilities: frozenset[Literal[DRIVE_FILE, GMAIL_SEND]] = Field(min_length=1)


class GmailSend(Record):
    to: tuple[Mailbox, ...] = Field(min_length=1, max_length=5, repr=False)
    subject: Line = Field(repr=False)
    body: ExactText = Field(repr=False)
    artifact_id: UUID | None = None

    @field_validator("to", mode="before")
    @classmethod
    def recipients(cls, value):
        if isinstance(value, str):
            return tuple(part.strip() for part in value.split(","))
        return tuple(value) if isinstance(value, list) else value

    @field_validator("artifact_id", mode="before")
    @classmethod
    def from_scalar(cls, value):
        return UUID(value) if isinstance(value, str) else value

    @field_validator("to")
    @classmethod
    def distinct_recipients(cls, addresses: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(a.lower() for a in addresses)) != len(addresses):
            raise ValueError("Duplicate recipient.")
        return addresses


Cell = ExactText | StrictInt | StrictFloat | StrictBool


class SheetExport(Record):
    """New tab at A1, either in an app-authorized file or a new spreadsheet."""

    spreadsheet_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,200}$", repr=False)
    new_title: Line | None = Field(default=None, repr=False)
    tab: Annotated[Line, Field(max_length=100, pattern=r"^[^\\/?*\[\]:]+$")] = Field(repr=False)
    rows: tuple[tuple[Cell, ...], ...] = Field(min_length=1, max_length=500, repr=False)

    @field_validator("rows", mode="before")
    @classmethod
    def from_scalar(cls, value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except RecursionError:
                raise ValueError("Invalid JSON depth.") from None
            if not isinstance(value, list):
                raise ValueError("Expected an array.")
        if isinstance(value, list):
            if not all(isinstance(row, list) for row in value):
                raise ValueError("Expected a JSON array of rows.")
            return tuple(tuple(row) for row in value)
        return value

    @model_validator(mode="after")
    def validate_table(self) -> Self:
        if (self.spreadsheet_id is None) == (self.new_title is None):
            raise ValueError("Choose exactly one destination.")
        width = len(self.rows[0])
        if not 1 <= width <= 50 or any(len(row) != width for row in self.rows):
            raise ValueError("Expected a rectangular table of 1–50 columns.")
        for row in self.rows:
            for cell in row:
                if ((isinstance(cell, float) and not math.isfinite(cell))
                        or (isinstance(cell, int) and abs(cell) >= 2**53)):
                    raise ValueError("Number cannot be exported safely.")
        if len(self.model_dump_json().encode()) > 500_000:
            raise ValueError("Export exceeds the local size limit.")
        return self


def preview_digest(
    owner: UUID, connection: GoogleConnection, challenge: ApprovalChallenge, *,
    attachment: FileInfo | None = None, content: bytes | None = None,
) -> str:
    """Bind a registry preview to verified context. A digest never grants permission."""
    call = challenge.invocation
    connection = GoogleConnection.model_validate(connection)
    if (connection.owner_id != owner or connection.expires_at <= utc_now()
            or call.execution_id is None):
        raise ValueError("Inactive or mismatched connection.")
    if call.tool == "gmail_send" and GMAIL_SEND in connection.capabilities:
        action = GmailSend.model_validate_json(challenge.arguments_json, strict=True)
        expected = action.artifact_id
    elif call.tool == "sheets_export" and DRIVE_FILE in connection.capabilities:
        action = SheetExport.model_validate_json(challenge.arguments_json, strict=True)
        expected = None
    else:
        raise ValueError("Unavailable Google action.")
    if action.model_dump_json() != challenge.arguments_json:
        raise ValueError("Preview differs from validated arguments.")
    if expected is None:
        if attachment is not None or content is not None:
            raise ValueError("Unexpected attachment.")
    else:
        if attachment is None or content is None:
            raise ValueError("Missing attachment.")
        attachment = FileInfo.model_validate(attachment)
        if (attachment.owner_id != owner or attachment.artifact_id != expected
                or len(content) != attachment.size_bytes
                or sha256(content).hexdigest() != attachment.sha256):
            raise ValueError("Attachment verification failed.")
    payload = [
        "ghost-google-v1", str(owner), str(connection.connection_id),
        connection.subject, connection.email, call.model_dump(mode="json"),
        challenge.arguments_json, attachment.model_dump(mode="json") if attachment else None,
    ]
    return sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
