"""One-time Mac operator handoff. Only psql handles the administrator password."""

import os
import re
import subprocess
import sys

from ghost.config import load_settings
from ghost.memory.backend import CA, CHECKS, ROOT, approved_writer
from scripts import check_history_acceptance as acceptance

PSQL = "/opt/homebrew/opt/libpq/bin/psql"
MIGRATION = ROOT / "supabase/migrations/20261217000200_history_backend.sql"


def _operator():
    settings = load_settings()
    host = settings.ghost_writer_host or ""
    project = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co/?",
                           settings.supabase_url.get_secret_value())
    if (not project or not re.fullmatch(r"aws-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com", host)
            or not CA.is_file() or CA.is_symlink() or approved_writer() is not None):
        raise ValueError("Check local configuration")
    # Use a minimal child environment. No application secrets or libpq overrides.
    env = dict(PGHOST=host, PGPORT="5432", PGUSER=f"postgres.{project[1]}",
               PGDATABASE="postgres", PGSSLMODE="verify-full", PGSSLROOTCERT=str(CA),
               PGGSSENCMODE="disable", PGCONNECT_TIMEOUT="8", PSQL_HISTORY=os.devnull,
               PGPASSFILE=os.devnull, PATH="/usr/bin:/bin")
    return env


def _psql(env, *commands):
    # -W and the password meta-command use psql's own hidden terminal prompts.
    result = subprocess.run(
        [PSQL, "-X", "-W", "-qAt", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=sqlstate",
         *commands], env=env, stdout=subprocess.PIPE, text=True, check=True,
    )
    return result.stdout.strip()


def _guard():
    query = CHECKS.read_text().strip().removesuffix(";")
    return f"""do $verify$
    begin
        if (select count(*)=1 and bool_and(
            backend_restricted and reviewed_function and writer_restricted and
            clients_excluded and no_extra_callers and rls_and_no_direct_writer_access
            and client_grants_preserved) from ({query}) checks) is not true then
            raise exception 'Backend checks failed';
        end if;
    end;
    $verify$;"""


def main():
    stage = "local checks"
    try:
        if (not sys.stdin.isatty() or not sys.stdout.isatty() or len(sys.argv) != 1
                or acceptance.MANIFEST.exists() or acceptance.MANIFEST.is_symlink()):
            raise ValueError("Use a private terminal for a fresh run")
        env = _operator()
        password = load_settings().ghost_writer_password
        if not password or not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", password.get_secret_value()):
            print("Set a fresh 32–100 character password-manager secret in GHOST_WRITER_PASSWORD.")
            return 1
        stage = "migration, seven checks or restricted password setup"
        print("Creates ghost_history_backend once. Enter the project DB password at Password,")
        print("then the NEW restricted password twice when prompted by psql.")
        _psql(env, "-f", str(MIGRATION), "-c", _guard(), "-c", r"\password ghost_history_backend")
        print("Migration, seven permission checks and password command completed.")
        stage = "restricted acceptance"
        print("After ACCEPT enter test user A's password first, then B's.")
        status = acceptance.main(["accept"])
        if acceptance.MANIFEST.is_file() and not acceptance.MANIFEST.is_symlink():
            stage = "scoped fixture cleanup"
            print("Cleanup targets only this run's two test assignments. Enter the project DB password.")
            if _psql(env, "-c", acceptance.cleanup_sql()) != "t":
                raise ValueError("Cleanup unconfirmed")
            print("Cleanup verified: both fixture IDs absent in all four tables.")
        if status:
            print("Acceptance incomplete. Do not repeat provisioning.")
        return status
    except (Exception, KeyboardInterrupt):
        print(f"Stopped during {stage}. Do not rerun provisioning. Retain the test manifest.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
