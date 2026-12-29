-- Apply once after review. No replacement of pre-existing functions.
begin;
set local search_path = pg_catalog, pg_temp;

create function public.ghost_health_check()
returns integer
language sql
stable
security invoker
set search_path = pg_catalog, pg_temp
as $health$
    select 1;
$health$;

-- Supabase default privileges may include explicit grants beyond PUBLIC.
revoke all on function public.ghost_health_check()
    from public, anon, authenticated, authenticator, service_role,
         ghost_history_backend, ghost_finalizer;
grant execute on function public.ghost_health_check() to anon;

do $review$
declare
    probe oid := 'public.ghost_health_check()'::regprocedure;
begin
    if exists (
        select 1 from pg_proc p
        cross join lateral aclexplode(p.proacl) a
        where p.oid = probe and a.grantee <> p.proowner
          and (a.grantee <> 'anon'::regrole or a.is_grantable)
    ) or not has_function_privilege('anon', probe, 'EXECUTE')
      or exists (
        select 1 from pg_roles r
        where r.rolname in ('authenticated', 'authenticator', 'service_role',
                            'ghost_history_backend', 'ghost_finalizer')
          and has_function_privilege(r.oid, probe, 'EXECUTE')
    ) then
        raise exception 'Unexpected health function permissions';
    end if;
end
$review$;

commit;
