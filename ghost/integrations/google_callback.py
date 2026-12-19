"""One short-lived loopback receiver per pending Google grant. No API calls."""

import base64
import hashlib
import secrets
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

from ghost.integrations.google_actions import IDENTITY_SCOPES, REDIRECT_URI

_ENDPOINT = urlsplit(REDIRECT_URI)
_COOKIE = "ghost_google_callback"


def _secret() -> str:
    return secrets.token_urlsafe(32)


def _equal(left: str, right: str) -> bool:
    return left.isascii() and secrets.compare_digest(left, right)


class Callback:
    """The browser receives a single-use start URL. Only the initiating session can finish."""

    def __init__(self, client_id: str, scopes: frozenset[str]):
        self.client_id = client_id
        self.scopes = scopes
        self.verifier = _secret()
        self.nonce = _secret()
        self._state = _secret()
        self._cookie = _secret()
        self._start = "/oauth2/start/" + _secret()
        self._deadline = monotonic() + 300
        self._lock = Lock()
        self._stop = Event()
        self._launched = False
        self._result: str | None = None
        self._server = _Receiver(("127.0.0.1", _ENDPOINT.port), _Handler)
        self._server.callback = self
        self._server.timeout = 0.15
        self._thread = Thread(target=self._listen, daemon=True)
        self._thread.start()

    @property
    def launch_url(self) -> str:
        return f"http://{_ENDPOINT.netloc}{self._start}"

    @property
    def expired(self) -> bool:
        return monotonic() >= self._deadline

    def _listen(self) -> None:
        with self._server:
            while not self._stop.is_set() and not self.expired:
                self._server.handle_request()
        if self.expired:
            with self._lock:
                self._result = None

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._result = None
        self._thread.join(timeout=2.5)

    def consume(self) -> str | None:
        """None means pending. Empty means denied or expired."""
        with self._lock:
            if self.expired or self._stop.is_set():
                return ""
            result = self._result
            if result is not None:
                self._stop.set()
                self._result = None
            return result

    def _authorization_url(self) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": self.client_id, "redirect_uri": REDIRECT_URI,
            "response_type": "code", "access_type": "online",
            "scope": " ".join((*IDENTITY_SCOPES, *sorted(self.scopes))),
            "prompt": "select_account consent", "state": self._state, "nonce": self.nonce,
            "code_challenge": challenge.decode().rstrip("="), "code_challenge_method": "S256",
        })

    def route(self, path: str, cookie: str) -> tuple[int, str, str]:
        """Return status, fixed destination and cookie. Never reflect provider data."""
        reject = (400, "", "")
        with self._lock:
            if self.expired or self._stop.is_set() or len(path) > 8192:
                return reject
            if not self._launched and _equal(path, self._start):
                self._launched = True
                return 303, self._authorization_url(), self._cookie
            if not self._launched or self._result is not None:
                return reject
            try:
                url = urlsplit(path)
                cookies = SimpleCookie(cookie)
                params = parse_qs(url.query, keep_blank_values=True, max_num_fields=16)
                if (url.path != _ENDPOINT.path or url.scheme or url.netloc or url.fragment
                        or _COOKIE not in cookies or not _equal(cookies[_COOKIE].value, self._cookie)
                        or any(len(v) != 1 for v in params.values())
                        or not _equal(params.get("state", [""])[0], self._state)
                        or params.get("iss", ["https://accounts.google.com"]) != ["https://accounts.google.com"]
                        or ("code" in params) == ("error" in params)):
                    return reject
            except (ValueError, CookieError):
                return reject
            self._result = params.get("code", [""])[0]
            return 303, "/oauth2/done", ""


class _Receiver(HTTPServer):
    callback: Callback

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address

    def handle_error(self, request, client_address):
        pass  # Never log callback data or tracebacks.


class _Handler(BaseHTTPRequestHandler):
    server: _Receiver

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self.send_response(code)
        self.end_headers()

    def do_GET(self):
        status, location, cookie = 400, "", ""
        if self.headers.get_all("Host") == [_ENDPOINT.netloc]:
            if self.path == "/oauth2/done":
                status = 200
            else:
                status, location, cookie = self.server.callback.route(
                    self.path, self.headers.get("Cookie", ""),
                )
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        if location:
            self.send_header("Location", location)
            self.send_header("Set-Cookie", f"{_COOKIE}={cookie}; Path={_ENDPOINT.path}; "
                             f"HttpOnly; SameSite=Lax; Max-Age={300 if cookie else 0}")
        self.end_headers()
        if status == 200:
            self.wfile.write(b"Return to GHOST and click Finish connection. You can close this tab.")
        elif status == 400:
            self.wfile.write(b"Invalid or expired Google connection request.")
