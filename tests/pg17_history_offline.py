"""Optional test on a disposable socket-only PG17 cluster. No network or Supabase.
The auth schema, user tokens and HTTP layer are test fixtures. Transactions,
custom roles, policies and finalizer calls use the real local database.
"""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from pytest import MonkeyPatch

from ghost import auth, config
from ghost.memory import backend
from ghost.tools import excel
from scripts import check_history_acceptance as test
from tests.auth_support import OfflineAuth


def _bootstrap(root):
    """Only for a new, socket-only initdb -U bootstrap cluster under .venv."""
    with psycopg.connect(host=str(root), port=56437, dbname="postgres",
                         user="bootstrap", autocommit=True) as conn:
        if (conn.execute("show listen_addresses").fetchone() != ("",)
                or Path(conn.execute("show data_directory").fetchone()[0]) != root / "data"
                or conn.info.server_version // 10000 != 17
                or conn.execute("select 1 from pg_roles where rolname='postgres'").fetchone()):
            raise ValueError("Expected a new PG17 test cluster")
        conn.execute("create role postgres login createrole")
        conn.execute("create database ghost_test owner postgres")
    with psycopg.connect(host=str(root), port=56437, dbname="ghost_test",
                         user="postgres", autocommit=True) as conn:
        conn.execute("""
            create role anon;
            create role authenticated;
            create role authenticator;
            create role service_role;
            grant anon, authenticated to postgres with set true, inherit false;
            create schema auth;
            create table auth.users(id uuid primary key, email text unique);
            create function auth.jwt() returns jsonb language sql stable as
              'select current_setting(''request.jwt.claims'',true)::jsonb';
            create function auth.uid() returns uuid language sql stable as
              'select (auth.jwt()->>''sub'')::uuid';
            grant usage on schema auth to authenticated,anon;
            insert into auth.users values (gen_random_uuid(),'ghost-test-a@example.com'),
                                          (gen_random_uuid(),'ghost-test-b@example.com');
        """)
        for migration in ("20261216000100_assignment_history.sql",
                          "20261217000100_history_finalizer.sql",
                          "20261217000200_history_backend.sql"):
            conn.execute((backend.ROOT / "supabase/migrations" / migration).read_text())


def run(root):
    if (root.parent != backend.ROOT / ".venv" or not root.name.startswith("pgtest.")
            or root.stat().st_mode & 0o077 or not (root / ".s.PGSQL.56437").is_socket()
            or any(name.startswith("PG") for name in os.environ)):
        raise ValueError("Dedicated private cluster required")

    if sys.argv[2:] == ["--bootstrap"]:
        _bootstrap(root)

    def db(role):
        return psycopg.connect(host=str(root), port=56437, dbname="ghost_test", user=role,
                               connect_timeout=3, prepare_threshold=None)

    def writer():
        conn = db("ghost_history_backend")
        with conn.transaction():
            assert conn.execute("select current_user, session_user").fetchone() == (backend.LOGIN,) * 2
            assert conn.execute(backend.CHECKS.read_text()).fetchall() == [(True,) * 7]
        return conn

    # Setup and cleanup only. No privileged identity is used to submit or record.
    with db("postgres") as setup:
        assert setup.execute("show listen_addresses").fetchone() == ("",)
        assert setup.info.server_version // 10000 == 17
        if not setup.execute("select 1 from pg_roles where rolname='ghost_test_gateway'").fetchone():
            setup.execute("create role ghost_test_gateway login noinherit")
            setup.execute("grant authenticated to ghost_test_gateway with set true, inherit false")
        ids = [row[0] for row in setup.execute("select id from auth.users order by email")]
        assert len(ids) == 2

    with TemporaryDirectory(dir=root) as folder, MonkeyPatch.context() as patches:
        local = Path(folder)
        patches.setattr(test, "MANIFEST", local / "run.json")
        patches.setattr(config, "ENV_FILE", local / ".env")
        patches.setattr(config, "OUTPUT_DIR", local)
        patches.setattr(excel, "OUTPUT_DIR", local)
        service = OfflineAuth(patches)
        handle = service.handle

        def mock_gateway(request):
            if not request.url.path.startswith("/rest/v1/"):
                response = handle(request)
                if request.url.path.endswith("/token"):
                    list(service.users.values())[-1]["id"] = str(ids[len(service.users)-1])
                return response
            token = request.headers["authorization"].removeprefix("Bearer ")
            identity = service.users[token]["id"]
            table = request.url.path.split("/")[-1]
            with db("ghost_test_gateway") as gateway:
                gateway.execute("set local role authenticated")
                gateway.execute("select set_config('request.jwt.claims',%s,true)",
                                (json.dumps(dict(sub=identity,is_anonymous=False)),))
                if request.method == "POST":
                    fields = json.loads(request.content)
                    row = gateway.execute("""
                        insert into public.ghost_assignments(execution_id,employee_id)
                        values (%s,%s) returning owner_id, execution_id, employee_id
                    """, (fields["execution_id"],fields["employee_id"])).fetchone()
                    return httpx.Response(201, json=[dict(fields, owner_id=str(row[0]))])
                params = request.url.params
                cols = sql.SQL(",").join(map(sql.Identifier, params["select"].split(",")))
                query = sql.SQL("select {} from public.{} where execution_id in (%s,%s)").format(
                    cols, sql.Identifier(table))
                if "order" in params:
                    query += sql.SQL(" order by task_id")
                rows = gateway.execute(query, params["execution_id"][4:-1].split(","))
                values = [dict(zip(params["select"].split(","), row)) for row in rows]
                return httpx.Response(200, json=json.loads(json.dumps(values, default=str)))

        patches.setattr(service, "handle", mock_gateway)
        sessions = [service.login(), service.login()]
        runs = [uuid4(), uuid4()]
        test.MANIFEST.write_text(json.dumps(list(map(str, runs))))
        try:
            test.exercise(sessions, ids, runs, writer)
            assert not list(local.glob("**/*.xlsx"))
            with writer() as restricted:
                try:
                    restricted.execute("select * from public.ghost_outcomes")
                except psycopg.errors.InsufficientPrivilege:
                    restricted.rollback()
                else:
                    raise AssertionError("Unexpected read")
            print("Direct login table read denied")
        finally:
            with db("postgres") as cleanup:
                cleanup.autocommit = True
                result = cleanup.execute(test.cleanup_sql())
                while result.nextset():
                    pass
                assert result.fetchone() == (True,)
                print("Test rows absent in all four tables")
            for session in sessions:
                session.logout()


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
