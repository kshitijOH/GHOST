"""Read optional settings without changing the process environment."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ghost.hosting import hosted

if TYPE_CHECKING:
    from pydantic import SecretStr

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


@dataclass(frozen=True, repr=False)
class Settings:
    """Keep settings out of display output and mask individual credentials."""

    gemini_api_key: "SecretStr | None"
    gemini_model: str | None
    tavily_api_key: "SecretStr | None"
    supabase_url: "SecretStr | None"
    supabase_key: "SecretStr | None"
    gemini_fallback_model: str | None = None
    ghost_writer_host: str | None = None
    ghost_writer_password: "SecretStr | None" = None
    google_oauth_client_id: "SecretStr | None" = None
    google_oauth_client_secret: "SecretStr | None" = None


def load_settings() -> Settings:
    """Use the project .env only for names absent from the environment."""
    from dotenv import dotenv_values
    from pydantic import SecretStr

    try:
        local = {}
        if not hosted():
            with ENV_FILE.open(encoding="utf-8") as source:
                local = dotenv_values(stream=source, interpolate=False)
    except FileNotFoundError:
        local = {}
    except (OSError, UnicodeError):
        raise RuntimeError("Cannot read the project .env file.") from None

    def value(name: str) -> str | None:
        return os.environ.get(name, local.get(name)) or None

    def secret(name: str) -> SecretStr | None:
        raw = value(name)
        return SecretStr(raw) if raw else None

    return Settings(
        gemini_api_key=secret("GEMINI_API_KEY"),
        gemini_model=value("GEMINI_MODEL"),
        gemini_fallback_model=value("GEMINI_FALLBACK_MODEL"),
        tavily_api_key=secret("TAVILY_API_KEY"),
        ghost_writer_host=value("GHOST_WRITER_HOST"),
        ghost_writer_password=secret("GHOST_WRITER_PASSWORD"),
        google_oauth_client_id=secret("GOOGLE_OAUTH_CLIENT_ID"),
        google_oauth_client_secret=secret("GOOGLE_OAUTH_CLIENT_SECRET"),
        supabase_url=secret("SUPABASE_URL"),
        supabase_key=secret("SUPABASE_KEY"),
    )

# Fixed application-owned root. Tool arguments never select a directory.
OUTPUT_DIR = ENV_FILE.parent / "outputs"
