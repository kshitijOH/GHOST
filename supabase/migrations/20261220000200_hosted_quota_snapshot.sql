-- Backend only. No changes to reservations, limits, existing rows or client grants.
begin;
set local search_path = pg_catalog, pg_temp;

create function ghost_private.daily_provider_usage(subject_id uuid)
returns table (utc_day date, gemini_user integer, gemini_project integer,
               tavily_user integer, tavily_project integer)
language sql stable security definer
set search_path = pg_catalog, pg_temp
as $body$
    select d.today,
        coalesce(max(u.attempts) filter (where u.provider='gemini' and u.bucket=subject_id::text),0),
        coalesce(max(u.attempts) filter (where u.provider='gemini' and u.bucket='project'),0),
        coalesce(max(u.attempts) filter (where u.provider='tavily' and u.bucket=subject_id::text),0),
        coalesce(max(u.attempts) filter (where u.provider='tavily' and u.bucket='project'),0)
    from (select (statement_timestamp() at time zone 'UTC')::date as today) d
    left join ghost_private.provider_usage u on u.utc_day=d.today
        and u.bucket in (subject_id::text, 'project')
    where session_user = 'ghost_history_backend' and subject_id is not null
    group by d.today
$body$;

revoke all on function ghost_private.daily_provider_usage(uuid)
    from public, anon, authenticated, authenticator, service_role, ghost_history_backend;
grant execute on function ghost_private.daily_provider_usage(uuid) to ghost_finalizer;

do $check$
begin
    if current_user <> 'postgres' or exists (
        select from pg_roles r
        where rolname in ('anon','authenticated','authenticator','service_role','ghost_history_backend')
        and has_function_privilege(r.oid,'ghost_private.daily_provider_usage(uuid)','EXECUTE')
    ) or exists (
        select from pg_proc p, lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        where p.oid='ghost_private.daily_provider_usage(uuid)'::regprocedure
        and a.grantee not in (p.proowner,'ghost_finalizer'::regrole)
    ) then
        raise exception 'Unexpected snapshot permissions';
    end if;
end;
$check$;
commit;
