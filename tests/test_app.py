"""Validate the development preview without starting a server."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from ghost import config


def test_preview_without_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    for name in config.Settings.__annotations__:
        monkeypatch.delenv(name.upper(), raising=False)
    path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(path)).run(timeout=10)
    assert not app.exception
    assert not app.error
    assert app.title[0].value == "GHOST — Autonomous Digital Employee"
    assert app.subheader[0].value == "From a high-level objective to verified work."
    assert app.info[0].value == (
        "In development. This preview shows the project scaffold only. "
        "Task execution, research and external integrations are unavailable."
    )
    assert not app.button
