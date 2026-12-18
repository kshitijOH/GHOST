"""Private copies of committed, verified artifacts. No service key or signed URL."""

from collections.abc import Callable
from hashlib import sha256

import httpx

from ghost.auth import AuthSession
from ghost.memory.recent import FileInfo

BUCKET = "ghost-artifacts"
PRIVATE_MAX_BYTES = 4 * 1024 * 1024
MIME_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


def object_path(row: FileInfo) -> str:
    return f"{BUCKET}/{row.owner_id}/{row.execution_id}/{row.artifact_id}.{row.file_type}"


def _matches(row: FileInfo, content: bytes) -> bool:
    return len(content) == row.size_bytes and sha256(content).hexdigest() == row.sha256


def _read(client: httpx.Client, url: str, row: FileInfo, *,
          report: Callable[[str], None] | None = None) -> bytes | None:
    """Only a missing key permits a retry. Reject unavailable or corrupted copies."""
    with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
        if report:
            report(f"Storage GET HTTP {response.status_code}")
        if response.status_code == 404:
            return None
        if response.status_code == 400:
            response.read()
            error = response.json()
            if isinstance(error, dict) and error.get("error") == "NoSuchKey":
                return None
        if response.status_code != 200:
            raise ValueError("Unavailable copy")
        mime = response.headers.get("content-type", "").split(";")[0]
        if mime != MIME_TYPES[row.file_type]:
            if report:
                report("MIME normalization mismatch" if mime.strip().lower() == MIME_TYPES[row.file_type]
                       else "MIME missing or unexpected")
            raise ValueError("Unavailable copy")
        content = bytearray()
        for part in response.iter_bytes(chunk_size=65536):
            if len(content) + len(part) > row.size_bytes:
                if report:
                    report("Received more bytes than recorded")
                raise ValueError("Oversized copy")
            content.extend(part)
        if not _matches(row, content):
            if report:
                report("Size mismatch" if len(content) != row.size_bytes else "SHA-256 mismatch")
            raise ValueError("Unverified copy")
        return bytes(content)


def transfer(auth: AuthSession, row: FileInfo, *, upload: bytes | None = None,
             retry: bool = False, report: Callable[[str], None] | None = None) -> bytes | None:
    """Confirm identity, committed metadata and actual stored bytes on every action."""
    try:
        row = FileInfo.model_validate(row)
        if row.size_bytes > PRIVATE_MAX_BYTES:
            return None
        if auth.verify() != row.owner_id or (upload is not None and not _matches(row, upload)):
            return None
        if report:
            report("Identity and size limit passed")
        with auth._history_client(row.owner_id) as (client, project):
            response = client.get(f"{project}/rest/v1/ghost_artifacts", params={
                "select": ",".join(FileInfo.model_fields),
                "owner_id": f"eq.{row.owner_id}", "execution_id": f"eq.{row.execution_id}",
                "artifact_id": f"eq.{row.artifact_id}",
            })
            if report:
                report(f"Metadata GET HTTP {response.status_code}")
            response.raise_for_status()
            rows = response.json()
            if (response.status_code != 200 or not isinstance(rows, list)
                    or len(rows) != 1 or FileInfo.model_validate(rows[0]) != row):
                return None
            if report:
                report("Exact metadata matched")
            url = f"{project}/storage/v1/object/{object_path(row)}"
            if upload is not None:
                if retry:
                    existing = _read(client, url, row)
                    if existing is not None:
                        return existing
                try:
                    result = client.post(
                        url, headers={"x-upsert": "false"}, data={"cacheControl": "0"},
                        files={"file": (f"{row.artifact_id}.{row.file_type}", upload,
                                        MIME_TYPES[row.file_type])},
                    )
                    if result.status_code in (401, 403, 413, 429):
                        return None
                except httpx.TransportError:
                    # A lost response may follow a committed insert. Never resend here.
                    pass
            return _read(client, url, row, report=report)
    except httpx.TransportError as exc:
        if report:
            report("Transport timeout" if isinstance(exc, httpx.TimeoutException) else "Transport failure")
        return None
    except (ValueError, RuntimeError, httpx.HTTPError):
        return None
