-- Run as a single read-only transaction in the same SQL Editor role as A.
-- No fixture, function invocation, grant or real user claim.
begin read only;
set local search_path = pg_catalog;
do $probe$
declare
    stage text := 'editor context';
begin
    if current_user <> 'postgres' then raise exception 'Wrong editor role'; end if;
    stage := 'claims setup';
    perform set_config('request.jwt.claims','{}',true);
    stage := 'SET LOCAL ROLE ghost_finalizer';
    set local role ghost_finalizer;
    if current_user <> 'ghost_finalizer' then raise exception 'Unexpected role'; end if;
    stage := 'restore postgres';
    set local role postgres;
    perform set_config('ghost.role_probe','PASS',true);
exception when others then
    perform set_config('ghost.role_probe','FAIL ' || stage || ' ' || sqlstate,true);
end
$probe$;
select current_setting('ghost.role_probe') as role_probe,
       current_setting('server_version_num')::int / 10000 as pg_major,
       session_user = current_user as same_session_role,
       pg_has_role(session_user,'ghost_finalizer',
           case when current_setting('server_version_num')::int >= 160000
                then 'SET' else 'MEMBER' end) as session_can_set,
       has_schema_privilege('ghost_finalizer','ghost_private','USAGE') as writer_usage,
       has_function_privilege('ghost_finalizer',
           'ghost_private.finalize_history(uuid,uuid,text,jsonb)','EXECUTE') as writer_execute;
rollback;
