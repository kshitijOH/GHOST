"""Local Google OAuth for one authenticated dashboard login. No persistent grants."""

from contextlib import contextmanager
import base64
import hashlib
import re
import secrets
from datetime import timedelta
from threading import RLock
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
from google.oauth2 import id_token
from pydantic import SecretStr

from ghost.hosting import hosted
from ghost.auth import AuthSession
from ghost.config import load_settings
from ghost.core.models import utc_now
from ghost.integrations.google_actions import DRIVE_FILE, GMAIL_SEND, REDIRECT_URI, GoogleConnection
from ghost.integrations.google_callback import Callback

_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
_REVOKE = "https://oauth2.googleapis.com/revoke"
_TOKEN = "https://oauth2.googleapis.com/token"
_FAILED = "Google connection unconfirmed. Check the selected account and consent, then reconnect."
_EXPIRED = "Google access expired. Connect again to continue."


def _credentials() -> tuple[str, str]:
    if hosted():
        raise ValueError("Local Google integration only.")
    settings = load_settings()
    if settings.google_oauth_client_id and settings.google_oauth_client_secret:
        client = settings.google_oauth_client_id.get_secret_value()
        secret = settings.google_oauth_client_secret.get_secret_value()
        if (re.fullmatch(r"[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client)
                and re.fullmatch(r"[A-Za-z0-9_-]{16,256}", secret)):
            return client, secret
    raise ValueError("Invalid Google OAuth settings.")


def configured() -> bool:
    try:
        _credentials()
        return True
    except (ValueError, RuntimeError):
        return False


def _http() -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=False, trust_env=False)


def _exchange(flow: Callback, code: str, owner: UUID) -> tuple[GoogleConnection, SecretStr]:
    client_id, secret = _credentials()
    if flow.client_id != client_id:
        raise ValueError("Changed client.")
    started = utc_now()
    with _http() as client:
        response = client.post(_TOKEN, data={
            "code": code, "grant_type": "authorization_code", "client_id": client_id,
            "client_secret": secret, "code_verifier": flow.verifier, "redirect_uri": REDIRECT_URI,
        })
        response.raise_for_status()
        grant = response.json()
        token = grant["access_token"]
        seconds = grant["expires_in"]
        scopes = frozenset(grant["scope"].split())
        if (response.status_code != 200 or grant["token_type"].lower() != "bearer"
                or not isinstance(token, str) or not token or not token.isascii()
                or type(seconds) is not int or seconds <= 0
                or "openid" not in scopes or not scopes.intersection({"email", _EMAIL_SCOPE})
                or scopes.difference({"openid", "email", _EMAIL_SCOPE}) != flow.scopes):
            raise ValueError("Unexpected Google grant.")

        def certs(url, method):
            # google-auth supplies its own fixed Google certificate endpoint.
            result = client.request(method, url)
            result.raise_for_status()
            return SimpleNamespace(status=result.status_code, data=result.content)

        claims = id_token.verify_oauth2_token(grant["id_token"], certs, audience=client_id)
        expected_hash = base64.urlsafe_b64encode(
            hashlib.sha256(token.encode()).digest()[:16]
        ).decode().rstrip("=")
        if (claims["aud"] != client_id or claims.get("azp", client_id) != client_id
                or claims["email_verified"] is not True
                or not secrets.compare_digest(claims["nonce"], flow.nonce)
                or not secrets.compare_digest(claims.get("at_hash", expected_hash), expected_hash)):
            raise ValueError("Invalid Google identity.")
        return GoogleConnection(
            owner_id=owner, connection_id=uuid4(), subject=claims["sub"], email=claims["email"],
            expires_at=started + timedelta(seconds=min(seconds, 3600)), capabilities=flow.scopes,
        ), SecretStr(token)


class GoogleSession:
    """Owned by DashboardSession. No public access token or shared client cache."""

    def __init__(self, auth: AuthSession, owner: UUID):
        self._auth = auth
        self._owner = owner
        self._lock = RLock()
        self._flow: Callback | None = None
        self._connection: GoogleConnection | None = None
        self._token: SecretStr | None = None
        self.notice = ""

    @contextmanager
    def feature_access(self, account: GoogleConnection, scope: str):
        """Pin the verified owner and grant through the synchronous Sheets operation."""
        with self._lock:
            if (not self._token or not account or account.owner_id != self._owner
                    or scope not in account.capabilities or self._auth.verify() != self._owner
                    or self.connection != account):
                raise PermissionError
            yield self._token.get_secret_value()

    def cancel(self) -> None:
        with self._lock:
            flow, self._flow = self._flow, None
            if flow:
                flow.close()
            self.notice = ""

    def clear(self) -> None:
        with self._lock:
            self._token = self._connection = None
            self.cancel()

    def _current(self) -> None:
        if hosted() or not self._auth.active_for(self._owner):
            self.clear()
        elif self._connection and utc_now() >= self._connection.expires_at:
            self.clear()
            self.notice = _EXPIRED
        elif self._flow and self._flow.expired:
            self.cancel()
            self.notice = "Google consent timed out. Start a new connection."

    @property
    def connection(self) -> GoogleConnection | None:
        with self._lock:
            self._current()
            return self._connection

    @property
    def launch_url(self) -> str | None:
        with self._lock:
            self._current()
            return self._flow.launch_url if self._flow else None

    def begin(self, scope: str) -> None:
        with self._lock:
            self._current()
            if self._flow or scope not in (DRIVE_FILE, GMAIL_SEND):
                return
            if self._auth.verify() != self._owner:
                self.clear()
                return
            scopes = self._connection.capabilities if self._connection else frozenset()
            if scope in scopes:
                return
            try:
                self._flow = Callback(_credentials()[0], scopes | {scope})
                self.notice = ""
            except OSError:
                self.notice = "Local Google connection port unavailable. Finish other connections first."
            except (ValueError, RuntimeError):
                self.notice = "Check the local Google OAuth configuration."

    def finish(self) -> None:
        with self._lock:
            self._current()
            flow = self._flow
            if not flow:
                return
            code = flow.consume()
            if code is None:
                self.notice = "Waiting for Google. Complete consent in the other tab first."
                return
            self.cancel()
            if not code:
                self.notice = "Google access was declined or expired."
                return
            try:
                if self._auth.verify() != self._owner:
                    self.clear()
                    return
                account, token = _exchange(flow, code, self._owner)
                if self._auth.verify() != self._owner:
                    self.clear()
                    return
                if (flow.expired or account.expires_at <= utc_now()
                        or (self._connection and self._connection.subject != account.subject)):
                    raise ValueError("Account mismatch or expired consent.")
                self._connection, self._token = account, token
            except Exception:
                # Provider exceptions can contain codes, claims and HTTP bodies.
                self.notice = _FAILED

    def disconnect(self, connection_id: UUID, *, confirmed: bool = False) -> None:
        with self._lock:
            account = self.connection
            if (confirmed is not True or not account or self._flow
                    or account.connection_id != connection_id or not self._token):
                return
            if self._auth.verify() != self._owner:
                self.clear()
                return
            token = self._token
            self.clear()
            self.notice = ("Disconnected locally. Google revocation unconfirmed. "
                           "Remove access in Google Account → Security → Third-party connections.")
            try:
                with _http() as client:
                    if client.post(_REVOKE, data={"token": token.get_secret_value()}).status_code == 200:
                        self.notice = "Disconnected. Google accepted the revocation request."
            except httpx.HTTPError:
                pass  # Keep the local-only notice. Do not automatically repeat revocation.
