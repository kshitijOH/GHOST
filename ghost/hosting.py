"""Server policy for the invite-only Community Cloud entry point."""

import os
from uuid import UUID


def hosted() -> bool:
    return os.environ.get("GHOST_HOSTED", "0") != "0"


def allowed_owners() -> frozenset[UUID]:
    try:
        return frozenset(UUID(item.strip()) for item in
                         os.environ.get("GHOST_ALLOWED_USER_IDS", "").split(","))
    except ValueError:
        return frozenset()


def settings_failures() -> tuple[str, ...]:
    """Only fixed operator-facing labels. Never include environment values."""
    required = ("GEMINI_API_KEY", "GEMINI_MODEL", "TAVILY_API_KEY", "SUPABASE_URL",
                "SUPABASE_KEY", "GHOST_WRITER_HOST", "GHOST_WRITER_PASSWORD",
                "GHOST_SUPABASE_CA_PEM")
    flags = ("GHOST_HOSTED", "GHOST_HISTORY_ENABLED", "GHOST_STORAGE_ENABLED")
    failures = [f"{key}:missing_or_blank" for key in (*required, *flags, "GHOST_ALLOWED_USER_IDS")
                if not os.environ.get(key, "").strip()]
    for key in flags:
        if os.environ.get(key, "").strip() and os.environ[key] != "1":
            failures.append(f"{key}:expected_1")
    if os.environ.get("GHOST_ALLOWED_USER_IDS", "").strip() and not allowed_owners():
        failures.append("GHOST_ALLOWED_USER_IDS:invalid_uuid_list")
    for key in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"):
        if os.environ.get(key):
            failures.append(f"{key}:forbidden")
    return tuple(failures)


def ready() -> bool:
    return not settings_failures()
