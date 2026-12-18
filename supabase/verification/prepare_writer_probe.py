"""Print the opt-in PG17 rollback probe locally. No database connection."""

from pathlib import Path

ROOT = Path(__file__).parent


def prepare() -> str:
    """Keep the original no-grant harness intact and add a nested rollback boundary."""
    sql = (ROOT / "phase6_writer_a_rollback.sql").read_text()
    start = "    stage := 'SET LOCAL ROLE ghost_finalizer';"
    end = "    perform set_config('ghost.writer_a','PASS',true);"
    if sql.count(start) != 1 or sql.count(end) != 1 or not sql.rstrip().endswith("rollback;"):
        raise ValueError("Unexpected harness layout")
    sql = sql.replace("declare\n", "declare\n    original_membership pg_auth_members%rowtype;\n", 1)
    sql = sql.replace(start, """    stage := 'check PG17 role authority';
    if session_user <> 'postgres' or current_setting('server_version_num')::int / 10000 <> 17
       or pg_has_role(session_user,'ghost_finalizer','SET')
       or pg_has_role(session_user,'ghost_finalizer','USAGE')
       or not exists (select from pg_auth_members where roleid='ghost_finalizer'::regrole
                      and member='postgres'::regrole and admin_option
                      and not inherit_option and not set_option)
       or exists (select from pg_roles where rolname in
                  ('anon','authenticated','authenticator','service_role')
                  and (pg_has_role(oid,'postgres','MEMBER')
                       or pg_has_role(oid,'ghost_finalizer','MEMBER')))
    then raise exception 'Unexpected role authority'; end if;
    select * into strict original_membership from pg_auth_members
      where roleid='ghost_finalizer'::regrole or member='ghost_finalizer'::regrole;
    if original_membership.grantor='postgres'::regrole then
        raise exception 'Existing grantor conflict';
    end if;
    begin
    stage := 'temporary SET only';
    grant ghost_finalizer to postgres with set true, inherit false, admin false granted by postgres;
    if not pg_has_role(session_user,'ghost_finalizer','SET')
       or pg_has_role(session_user,'ghost_finalizer','USAGE')
       or not exists (select from pg_auth_members m where m = original_membership)
       or not exists (select from pg_auth_members where roleid='ghost_finalizer'::regrole
                      and member='postgres'::regrole and grantor='postgres'::regrole
                      and set_option and not inherit_option and not admin_option)
    then raise exception 'Unexpected temporary rights'; end if;
""" + start)
    return sql.replace(end, """    stage := 'rollback temporary membership and fixtures';
    raise exception using errcode='GH501', message='End verification subtransaction';
    exception when sqlstate 'GH501' then
        if stage <> 'rollback temporary membership and fixtures' then raise; end if;
    end;
    if pg_has_role(session_user,'ghost_finalizer','SET')
       or pg_has_role(session_user,'ghost_finalizer','USAGE')
       or (select count(*) from pg_auth_members where roleid='ghost_finalizer'::regrole
           or member='ghost_finalizer'::regrole) <> 1
       or not exists (select from pg_auth_members m where m = original_membership)
       or exists (select from public.ghost_assignments where execution_id=job)
    then raise exception 'Rollback verification failed'; end if;
""" + end)


if __name__ == "__main__":
    print(prepare())
