"""Exclusive task-local file creation and verification for generated artifacts."""

import os
import re
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

MAX_BYTES = 5_000_000


def save(root_dir: Path, task_id: UUID, filename: str, payload: bytes,
         verify: Callable[[bytes], None]) -> None:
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
                    verify(file.read())
            except Exception:
                os.unlink(filename, dir_fd=folder)
                raise
        finally:
            os.close(folder)
    finally:
        os.close(root)
