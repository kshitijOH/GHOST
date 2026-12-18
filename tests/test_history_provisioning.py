"""No network or psql. Check the operator handoff using synthetic settings only."""

from unittest.mock import Mock
from types import SimpleNamespace

import pytest

from ghost import config
from scripts import provision_history as script


@pytest.fixture
def operator(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("SUPABASE_URL", "https://fixture.supabase.co")
    monkeypatch.setenv("GHOST_WRITER_HOST", "aws-0-test-1.pooler.supabase.com")
    monkeypatch.setenv("GHOST_WRITER_PASSWORD", "offline_marker_" * 3)
    monkeypatch.delenv("GHOST_HISTORY_ENABLED", raising=False)
    monkeypatch.setattr(script, "CA", tmp_path / "ca")
    script.CA.touch()
    monkeypatch.setattr(script.acceptance, "MANIFEST", tmp_path / "runs")
    monkeypatch.setattr(script, "sys", SimpleNamespace(
        argv=["test"], stdin=Mock(), stdout=Mock()))
    proc = Mock(return_value=SimpleNamespace(stdout="t\n"))
    monkeypatch.setattr(script.subprocess, "run", proc)
    monkeypatch.setattr(script.acceptance, "main", Mock(return_value=1))
    return proc


def test_operator_separation_and_cleanup(operator, monkeypatch):
    def exercise(args):
        assert args == ["accept"]
        script.acceptance.MANIFEST.write_text("[]")
        return 0

    monkeypatch.setattr(script.acceptance, "main", exercise)
    monkeypatch.setattr(script.acceptance, "cleanup_sql", lambda: "cleanup fixture only")
    assert script.main() == 0
    provision, cleanup = operator.call_args_list
    command = provision.args[0]
    assert command[-1] == r"\password ghost_history_backend"
    assert "client_grants_preserved" in command[-3]
    assert "-W" in command and "PGPASSWORD" not in provision.kwargs["env"]
    assert provision.kwargs["env"]["PGSSLMODE"] == "verify-full"
    assert "offline_marker" not in str(operator.call_args_list)
    assert cleanup.args[0][-1] == "cleanup fixture only"


def test_operator_guard_failure_stops(operator):
    operator.side_effect = RuntimeError("sensitive diagnostic")
    assert script.main() == 1
    script.acceptance.main.assert_not_called()
    operator.assert_called_once()


def test_no_duplicate_provisioning(operator):
    script.acceptance.MANIFEST.touch()
    assert script.main() == 1
    operator.assert_not_called()
