"""Exclusive task-local file creation and verification for generated artifacts."""

import os
import re
import stat
from hashlib import sha256
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from ghost import config
from ghost.core.models import DocumentArtifact, ExcelArtifact

MAX_BYTES = 5_000_000


def save(root_dir: Path, task_id: UUID, filename: str, payload: bytes,
         verify: Callable[[bytes], None]) -> str:
    if (not isinstance(task_id, UUID) or not 0 < len(payload) <= MAX_BYTES
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.(xlsx|docx|pdf)", filename)):
        raise ValueError("Invalid artifact.")
    root_dir.mkdir(exist_ok=True)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    root = os.open(root_dir, flags)
    try:
        os.mkdir(task_id.hex, mode=0o700, dir_fd=root)
        folder = os.open(task_id.hex, flags, dir_fd=root)
        try:
            fd = os.open(filename, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "w+b") as file:
                    file.write(payload)
                    file.seek(0)
                    stored = file.read()
                    if stored != payload:
                        raise ValueError("Artifact write mismatch.")
                    verify(stored)
                    return sha256(stored).hexdigest()
            except Exception:
                os.unlink(filename, dir_fd=folder)
                raise
        finally:
            os.close(folder)
    finally:
        os.close(root)


def read_verified(artifact: DocumentArtifact | ExcelArtifact) -> bytes:
    """Read an authorised artifact through pinned directories, never a supplied path."""
    if not isinstance(artifact.task_id, UUID):
        raise ValueError("Invalid artifact task.")
    name = artifact.filename
    folder = artifact.task_id.hex
    if (not artifact.sha256 or not 0 < artifact.size_bytes <= MAX_BYTES
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.(xlsx|docx|pdf)", name)
            or not name.endswith("." + artifact.file_type)
            or artifact.relative_path != f"outputs/{folder}/{name}"):
        raise ValueError("Invalid artifact metadata.")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    root = os.open(config.OUTPUT_DIR, flags)
    try:
        task = os.open(folder, flags, dir_fd=root)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=task)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_size != artifact.size_bytes):
                    raise ValueError("Unexpected artifact file.")
                data = file.read(artifact.size_bytes + 1)
        finally:
            os.close(task)
    finally:
        os.close(root)
    if len(data) != artifact.size_bytes or sha256(data).hexdigest() != artifact.sha256:
        raise ValueError("Artifact changed.")
    return data
