"""Check a fresh import without credentials or installed dependencies."""

import subprocess
import sys
from pathlib import Path
from unittest import TestCase


class ImportSmokeTest(TestCase):
    def test_offline_import(self) -> None:
        """Reject socket activity during import."""
        script = """
import sys


def reject_network(event, args):
    if event.startswith("socket."):
        raise AssertionError(event)


sys.addaudithook(reject_network)
import ghost
from ghost.config import load_settings

assert callable(load_settings)
"""
        subprocess.run(
            [sys.executable, "-B", "-S", "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env={},
            check=True,
            timeout=10,
        )
