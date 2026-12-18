"""Build read-only SQL locally. No provider calls, credentials or fixture writes."""

from hashlib import sha256
from pathlib import Path
from uuid import UUID

import httpx

from ghost.memory.recent import FileInfo
from ghost.memory.storage import BUCKET, PRIVATE_MAX_BYTES, object_path

ROOT = Path(__file__).resolve().parents[1]


def diagnostic():
    execution = UUID((ROOT / ".secrets/phase6-storage.id").read_text().strip())
    # Derive the wire path with the real builder and HTTPX. SQL supplies the two
    # unknown typed UUIDs from the committed row, never user-entered path text.
    owner, artifact = UUID(int=1), UUID(int=2)
    row = FileInfo(owner_id=owner, artifact_id=artifact, execution_id=execution,
                   task_id=UUID(int=3), file_type="xlsx", size_bytes=1,
                   sha256="0" * 64, verification="passed")
    request = httpx.Request("GET", f"https://offline.invalid/storage/v1/object/{object_path(row)}")
    wire = request.url.raw_path.decode("ascii")
    if wire != f"/storage/v1/object/{BUCKET}/{owner}/{execution}/{artifact}.xlsx":
        raise ValueError("Unexpected HTTPX path or encoding")
    template = wire.replace(str(owner), "{owner}").replace(str(artifact), "{artifact}")
    folder = ROOT / "outputs"
    copy = folder / "storage-readback.xlsx"
    digest = ""
    if folder.is_symlink() or copy.is_symlink():
        raise ValueError("Refusing linked copy")
    if copy.exists():
        if not copy.is_file() or not 0 < copy.stat().st_size <= PRIVATE_MAX_BYTES:
            raise ValueError("Invalid local copy")
        digest = sha256(copy.read_bytes()).hexdigest()
    sql = (ROOT / "supabase/verification/phase6_storage_fixture_readonly.sql").read_text()
    return (sql.replace("__FIXTURE__", str(execution)).replace("__WIRE_PATH__", template)
            .replace("__COPY_DIGEST__", digest))


if __name__ == "__main__":
    print(diagnostic())
