"""Session-local Supabase email authentication. No token persistence or JWT decoding."""

import re
from contextlib import contextmanager
from threading import RLock
from time import time
from uuid import UUID

import httpx
from pydantic import SecretStr
from supabase_auth import SyncGoTrueClient
from supabase_auth.errors import AuthApiError

from ghost.hosting import allowed_owners, hosted
from ghost.config import load_settings
from ghost.memory.recent import HistoryItem, recent
from ghost.memory.assignments import insert_assignment, matches_history

UNAVAILABLE = "Could not verify your account. Check connectivity and sign in again."
EXPIRED = "Your session expired or is no longer valid. Please sign in again."
REGISTRATION = "Check your email for a confirmation link if required, then sign in."


def _settings() -> tuple[str, str]:
    settings = load_settings()
    if not settings.supabase_url or not settings.supabase_key:
        raise ValueError("Missing authentication configuration.")
    url = settings.supabase_url.get_secret_value()
    key = settings.supabase_key.get_secret_value()
    if not (re.fullmatch(r"https://[a-z0-9]+\.supabase\.co/?", url)
            and re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key)):
        raise ValueError("Invalid authentication configuration.")
    return url.rstrip("/") + "/auth/v1", key


def configured() -> bool:
    try:
        _settings()
    except (ValueError, RuntimeError):
        return False
    return True


def _http() -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=False, trust_env=False)


def _client() -> SyncGoTrueClient:
    url, key = _settings()
    return SyncGoTrueClient(
        url=url, headers={"apikey": key}, auto_refresh_token=False,
        persist_session=False, http_client=_http(),
    )


class AuthSession:
    """One login per instance. A cleared instance cannot be reused by a later login."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._token: SecretStr | None = None
        self._expires = 0
        self._owner: UUID | None = None
        self._used = False
        self.message = ""

    def _clear(self, message: str) -> None:
        self._token = self._owner = None
        self._expires = 0
        self.message = message

    def authenticate(self, email: str, password: str, *, register: bool = False) -> None:
        with self._lock:
            if self._used:
                return
            self._used = True
            if register and hosted():
                self.message = "Registration is disabled."
                return
            email = email.strip()
            if (len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
                    or not password or len(password) > 1024):
                self.message = "Enter a valid email address and password."
                return
            try:
                with _client() as client:
                    credentials = {"email": email, "password": password}
                    if register:
                        result = client.sign_up(credentials)
                        if result.session:
                            client.sign_out({"scope": "local"})
                        self.message = REGISTRATION
                        return
                    session = client.sign_in_with_password(credentials).session
                    if not session or not session.access_token or not session.expires_at:
                        self._clear(EXPIRED)
                        return
                    self._token = SecretStr(session.access_token)
                    self._expires = session.expires_at
                # Only verify() may establish identity. Never trust the login payload.
            except AuthApiError as exc:
                if exc.status == 429:
                    self._clear("Too many authentication requests. Wait before trying again.")
                elif exc.status >= 500:
                    self._clear(UNAVAILABLE)
                elif register:
                    self._clear("Check your email and password requirements, or try signing in.")
                else:
                    self._clear("Check your email, password and email confirmation.")
            except Exception:
                # SDK and transport errors can include private request or response data.
                self._clear(UNAVAILABLE)

    def active_for(self, owner: UUID) -> bool:
        """Local invalidation check only. Protected operations still call verify()."""
        with self._lock:
            return bool(self._token and self._owner == owner and time() < self._expires
                        and (not hosted() or owner in allowed_owners()))

    def verify(self) -> UUID | None:
        """Ask Supabase for the current user and reject changes to the login identity."""
        with self._lock:
            if not self._token:
                return None
            if time() >= self._expires:
                self._clear(EXPIRED)
                return None
            try:
                with _client() as client:
                    user = client.get_user(self._token.get_secret_value()).user
                if ("is_anonymous" not in user.model_fields_set or user.is_anonymous is not False
                        or user.role != "authenticated" or user.aud != "authenticated"
                        or not user.email or not user.email_confirmed_at or user.deleted_at):
                    self._clear(EXPIRED)
                    return None
                owner = UUID(user.id)
                if hosted() and owner not in allowed_owners():
                    self._clear("This workspace is restricted to invited users.")
                    return None
                if (self._owner and self._owner != owner) or time() >= self._expires:
                    self._clear(EXPIRED)
                    return None
                self._owner = owner
                return owner
            except AuthApiError as exc:
                self._clear(EXPIRED if exc.status in (401, 403) else UNAVAILABLE)
            except Exception:
                self._clear(UNAVAILABLE)
            return None

    @contextmanager
    def _history_client(self, owner: UUID):
        with self._lock:
            if not self.active_for(owner):
                raise ValueError("No active owner.")
            url, key = _settings()
            with _http() as client:
                client.headers.update({
                    "apikey": key,
                    "Authorization": f"Bearer {self._token.get_secret_value()}",
                })
                yield client, url.removesuffix("/auth/v1")

    def assignment_exists(self, owner: UUID, execution: UUID) -> bool | None:
        """Check a reconnect against the exact owner key, outside the history page limit."""
        try:
            with self._history_client(owner) as (client, project):
                keys = {"owner_id": str(owner), "execution_id": str(execution)}
                response = client.get(f"{project}/rest/v1/ghost_assignments", params={
                    "select": "owner_id,execution_id",
                    **{key: f"eq.{value}" for key, value in keys.items()},
                })
                if response.status_code == 200:
                    rows = response.json()
                    if rows == []:
                        return False
                    if rows == [keys]:
                        return True
        except (httpx.HTTPError, ValueError, RuntimeError):
            pass
        return None

    def claim_assignment(self, owner: UUID, execution: UUID, employee: str) -> bool:
        """Use only the verified session. The database derives ownership from its JWT."""
        try:
            with self._history_client(owner) as (client, project):
                return insert_assignment(client, project, owner, execution, employee)
        except (httpx.HTTPError, ValueError, RuntimeError):
            # The server may have inserted the row even if confirmation was lost.
            return False

    def recent_history(self) -> tuple[HistoryItem, ...] | None:
        """Empty means no assignments. None means access or retrieval failed."""
        owner = self.verify()
        if not owner:
            return None
        try:
            with self._history_client(owner) as (client, project):
                return recent(client, project, owner)
        except (httpx.HTTPError, ValueError, RuntimeError):
            return None

    def check_history(self, execution: UUID, other: UUID, employee: str, payload: dict) -> bool:
        """Verify known test runs with ordinary user permissions. Never export the token."""
        owner = self.verify()
        if not owner or not isinstance(execution, UUID) or not isinstance(other, UUID):
            return False
        try:
            with self._history_client(owner) as (client, project):
                return matches_history(client, project, owner, employee, execution, other, payload)
        except (httpx.HTTPError, ValueError, RuntimeError):
            return False

    def invalidate(self) -> None:
        with self._lock:
            self._clear(self.message or EXPIRED)

    def logout(self) -> None:
        with self._lock:
            token = self._token
            self._clear("Signed out.")
            if token:
                try:
                    with _client() as client:
                        # The SDK's sign_out delegates to this same user-token endpoint.
                        # Explicit JWT avoids a refresh or retaining a refresh token.
                        client.admin.sign_out(token.get_secret_value(), scope="local")
                except Exception:
                    self.message = "Signed out locally. Remote sign-out could not be confirmed."
