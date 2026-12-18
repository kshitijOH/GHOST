-- PostgreSQL 17. Operator review required. No password or runtime activation.
begin;
set local search_path = pg_catalog, pg_temp;
set local lock_timeout = '3s';
create role ghost_history_backend login noinherit nocreatedb nocreaterole
    noreplication nobypassrls connection limit 2 password null;
grant ghost_finalizer to ghost_history_backend
    with set true, inherit false, admin false granted by postgres;

do $guard$
declare
    backend constant oid := 'ghost_history_backend'::regrole;
    writer constant oid := 'ghost_finalizer'::regrole;
    fn constant oid := 'ghost_private.finalize_history(uuid,uuid,text,jsonb)'::regprocedure;
begin
    if current_user <> 'postgres' or not pg_has_role(backend,writer,'SET')
       or pg_has_role(backend,writer,'USAGE')
       or not has_database_privilege(backend,current_database(),'CONNECT')
       or has_database_privilege(backend,current_database(),'CREATE')
       or has_schema_privilege(backend,'public','CREATE')
       or has_schema_privilege(backend,'ghost_private','USAGE,CREATE')
       or has_function_privilege(backend,fn,'EXECUTE')
       or exists (select from pg_auth_members where member=backend
                  and (roleid<>writer or admin_option or inherit_option or not set_option))
       or exists (select from pg_roles where not rolsuper
                  and rolname not in ('postgres','ghost_finalizer','ghost_history_backend')
                  and (pg_has_role(oid,backend,'MEMBER') or pg_has_role(oid,writer,'MEMBER')
                       or has_function_privilege(oid,fn,'EXECUTE')))
       or exists (select from pg_class where relnamespace='public'::regnamespace
                  and relname in ('ghost_assignments','ghost_outcomes','ghost_verifications','ghost_artifacts')
                  and (not relrowsecurity or has_any_column_privilege(backend,oid,'SELECT,INSERT,UPDATE,REFERENCES')
                       or has_table_privilege(backend,oid,'DELETE,TRUNCATE,TRIGGER')))
    then raise exception 'Unexpected backend privileges'; end if;
end;
$guard$;
commit;
