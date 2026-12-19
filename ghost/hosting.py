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


def ready() -> bool:
    required = ("GEMINI_API_KEY", "GEMINI_MODEL", "TAVILY_API_KEY", "SUPABASE_URL",
                "SUPABASE_KEY", "GHOST_WRITER_HOST", "GHOST_WRITER_PASSWORD",
                "GHOST_SUPABASE_CA_PEM")
    return bool(os.environ.get("GHOST_HOSTED") == "1" and allowed_owners()
                and os.environ.get("GHOST_HISTORY_ENABLED") == "1"
                and os.environ.get("GHOST_STORAGE_ENABLED") == "1"
                and all(os.environ.get(name, "").strip() for name in required)
                and not os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
                and not os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET"))
