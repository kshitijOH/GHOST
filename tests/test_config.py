"""Exercise local configuration using only isolated test values."""

import logging
import os

import pytest

from ghost import config


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(config, "ENV_FILE", path)
    for name in config.Settings.__annotations__:
        monkeypatch.delenv(name.upper(), raising=False)
    return path


def test_missing_settings(env_file):
    assert all(value is None for value in vars(config.load_settings()).values())
    env_file.write_text("GEMINI_API_KEY=\n")
    assert config.load_settings().gemini_api_key is None


def test_process_precedence(env_file, monkeypatch):
    env_file.write_text("GEMINI_MODEL=local\nTAVILY_API_KEY=fixture\n")
    monkeypatch.setenv("GEMINI_MODEL", "process")
    settings = config.load_settings()
    assert settings.gemini_model == "process"
    assert settings.tavily_api_key.get_secret_value() == "fixture"
    assert "TAVILY_API_KEY" not in os.environ
    monkeypatch.setenv("TAVILY_API_KEY", "")
    assert config.load_settings().tavily_api_key is None


def test_masked_credentials(env_file, caplog):
    names = ("GEMINI_API_KEY", "TAVILY_API_KEY", "SUPABASE_KEY", "SUPABASE_URL")
    env_file.write_text("".join(f"{name}=test-marker\n" for name in names))
    settings = config.load_settings()
    logging.warning("%s %r %r", settings, settings, vars(settings))
    assert "test-marker" not in caplog.text
    for name in names:
        value = getattr(settings, name.lower())
        assert value.get_secret_value() == "test-marker"
        assert "test-marker" not in str(ValueError(value))


def test_invalid_encoding(env_file, caplog):
    env_file.write_bytes(b"GEMINI_API_KEY=test-marker\xff")
    with pytest.raises(RuntimeError, match="Cannot read") as error:
        config.load_settings()
    assert "test-marker" not in str(error.value) + caplog.text
