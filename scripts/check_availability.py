"""Read-only readiness probes. No app imports, .env loading or provider SDKs."""

import http.client
import os
import re
import ssl
import time
from collections.abc import Callable
from urllib.parse import unquote

TIMEOUT = 10
BODY_LIMIT = 8192
ATTEMPTS = 2
RETRY_DELAY = 5
TRANSIENT = {"timeout", "connection", "http_502", "http_503", "http_504"}
APP_HOST = "ghost-ai-employee.streamlit.app"
HEALTH_PATH = "/_stcore/health"
GATEWAY = "authentication_gateway_unconfirmed"
GATEWAY_PREFIX = "https://share.streamlit.io/-/auth/app?redirect_uri="


def _is_gateway(response: http.client.HTTPResponse) -> bool:
    """Match one literal gateway route and one exact, once-decoded target."""
    locations = response.headers.get_all("Location", [])
    if len(locations) != 1:
        return False
    location = locations[0]
    if not location.isascii() or not location.startswith(GATEWAY_PREFIX):
        return False
    target = location[len(GATEWAY_PREFIX):]
    return unquote(target) == f"https://{APP_HOST}{HEALTH_PATH}"


def _request(host: str, path: str, key: str | None = None) -> str:
    """One direct TLS request. HTTPSConnection never follows redirects."""
    database = key is not None
    mime = "application/json" if database else "text/plain"
    headers = {"Accept": mime, "Cache-Control": "no-cache"}
    if key is not None:
        headers["apikey"] = key

    connection = http.client.HTTPSConnection(
        host, timeout=TIMEOUT, context=ssl.create_default_context()
    )
    try:
        connection.request("GET", path, headers=headers)
        with connection.getresponse() as response:
            status = response.status
            if 300 <= status < 400:
                if (not database and host == APP_HOST and path == HEALTH_PATH
                        and status == 303 and _is_gateway(response)):
                    return GATEWAY
                return "redirect_rejected"
            if status in (401, 403):
                return "access_denied"
            if status == 429:
                return "rate_limited"
            if status != 200:
                return f"http_{status}"
            content_type = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            body = response.read(BODY_LIMIT + 1)
            if len(body) > BODY_LIMIT:
                return "oversized_unconfirmed"
            if response.length:
                return "incomplete_unconfirmed"
            if content_type == mime and body == (b"1" if database else b"ok"):
                return "ready"
            if not database and content_type == "text/html":
                page = b" ".join(body.lower().split())
                if b"this app has gone to sleep" in page and b"wake it" in page:
                    return "sleeping"
            return "readiness_unconfirmed"
    finally:
        connection.close()


def supabase() -> str:
    url = os.getenv("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_KEY", "")
    match = re.fullmatch(r"https://([a-z0-9]{1,63}\.supabase\.co)/?", url)
    if not match or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        return "invalid_configuration"
    return _request(match[1], "/rest/v1/rpc/ghost_health_check", key)


def streamlit() -> str:
    url = os.getenv("STREAMLIT_APP_URL", "")
    if url not in (f"https://{APP_HOST}", f"https://{APP_HOST}/"):
        return "invalid_configuration"
    return _request(APP_HOST, HEALTH_PATH)


def check(name: str, probe: Callable[[], str]) -> str:
    for attempt in range(1, ATTEMPTS + 1):
        started = time.monotonic()
        try:
            result = probe()
        except ssl.SSLError:
            result = "tls_failure"
        except TimeoutError:
            result = "timeout"
        except (ConnectionError, OSError):
            result = "connection"
        except http.client.HTTPException:
            result = "protocol_failure"
        except Exception:
            # Isolate probes and never echo provider exceptions or configuration.
            result = "internal_failure"
        elapsed = int((time.monotonic() - started) * 1000)
        print(f"{name} attempt={attempt} status={result} elapsed_ms={elapsed}", flush=True)
        if result not in TRANSIENT or attempt == ATTEMPTS:
            return result
        time.sleep(RETRY_DELAY)
    return "internal_failure"


def main() -> int:
    database = check("Supabase", supabase)
    runtime = check("Streamlit", streamlit)
    if runtime == GATEWAY:
        print("::warning::Streamlit authentication gateway detected. "
              "Runtime readiness is unconfirmed. Check the hosted app manually.")

    if database == "ready" and runtime == "ready":
        verdict = "Fully verified"
    elif database == "ready" and runtime == GATEWAY:
        verdict = "Partially verified"
    else:
        verdict = "Failed"
    print(f"Availability: {verdict}")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as report:
                report.write(f"## GHOST availability — {verdict}\n\n"
                             f"- Supabase: `{database}`\n- Streamlit: `{runtime}`\n\n")
                if runtime == GATEWAY:
                    report.write("**Warning:** Streamlit runtime readiness is unconfirmed. "
                                 "Check the hosted app manually.\n")
        except OSError:
            print("::warning::Could not write the availability summary.")
    return 1 if verdict == "Failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
