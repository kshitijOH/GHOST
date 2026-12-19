"""Server-only session connections. No credentials, client or pool cached in Streamlit."""

import os
import re
import ssl
from tempfile import NamedTemporaryFile
from contextlib import contextmanager
from pathlib import Path

from ghost.hosting import hosted
from ghost.config import load_settings
from ghost.memory.history import HistoryWriter

ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / "supabase/verification/phase6_backend_readonly.sql"
CA = ROOT / ".secrets/supabase-ca.crt"
LOGIN = "ghost_history_backend"


class BackendUnavailable(RuntimeError):
    """Never propagate connection strings, exception details or query parameters."""


@contextmanager
def _root_certificate():
    if not hosted():
        if not CA.is_file() or CA.is_symlink():
            raise BackendUnavailable
        yield str(CA)
        return
    pem = os.environ.get("GHOST_SUPABASE_CA_PEM", "").strip()
    if not re.fullmatch(r"-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\s]+-----END CERTIFICATE-----", pem):
        raise BackendUnavailable
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=pem)
    # libpq reads the CA during connect. Unlink the private temporary file immediately after.
    with NamedTemporaryFile(mode="w", encoding="ascii") as cert:
        cert.write(pem + "\n")
        cert.flush()
        yield cert.name


def _open():
    import psycopg

    settings = load_settings()
    url = settings.supabase_url.get_secret_value() if settings.supabase_url else ""
    project = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co/?", url)
    host = settings.ghost_writer_host
    secret = settings.ghost_writer_password
    if not project or not host or not secret:
        raise BackendUnavailable
    ref = project[1]
    if host == f"db.{ref}.supabase.co":
        username = LOGIN
    elif re.fullmatch(r"aws-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com", host):
        username = f"{LOGIN}.{ref}"
    else:
        raise BackendUnavailable
    # Reject libpq overrides rather than accidentally using another endpoint or identity.
    if any(name in os.environ for name in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR",
                                            "PGOPTIONS", "PGSSLCERT", "PGSSLKEY")):
        raise BackendUnavailable
    with _root_certificate() as ca:
        return psycopg.connect(
            host=host, port=5432, dbname="postgres", user=username,
            password=secret.get_secret_value(), sslmode="verify-full", sslrootcert=ca,
            gssencmode="disable", connect_timeout=8, prepare_threshold=None, autocommit=False,
            application_name="ghost_history", tcp_user_timeout=15000,
        )


def _check(connection):
    if connection.autocommit or not connection.pgconn.ssl_in_use:
        raise BackendUnavailable
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL search_path = pg_catalog, pg_temp")
        cursor.execute("SET LOCAL statement_timeout = '8s'")
        cursor.execute("SELECT session_user, current_user")
        if cursor.fetchone() != (LOGIN, LOGIN):
            raise BackendUnavailable
        cursor.execute(CHECKS.read_text(encoding="utf-8"))
        if cursor.fetchall() != [(True,) * 7]:
            raise BackendUnavailable
        cursor.execute("SET LOCAL ROLE ghost_finalizer")
        cursor.execute("SELECT current_user")
        if cursor.fetchone() != ("ghost_finalizer",):
            raise BackendUnavailable


@contextmanager
def connect_writer():
    """Require a fresh verified connection; the caller owns one atomic transaction."""
    try:
        with _open() as connection:
            _check(connection)
            yield connection
    except Exception:
        raise BackendUnavailable("History database operation unavailable.") from None


def approved_writer() -> HistoryWriter | None:
    # Deployment-only opt-in. Configuring the connection alone never enables writes.
    if os.environ.get("GHOST_HISTORY_ENABLED") == "1":
        return HistoryWriter(connect_writer)
    return None
