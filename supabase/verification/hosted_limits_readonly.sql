-- Post-migration metadata only. Expected one row, all true. No usage or user data.
with f as (
    select * from pg_proc where oid =
        'ghost_private.reserve_provider_request(uuid,uuid,text)'::regprocedure
), t as (
    select * from pg_class where oid = 'ghost_private.provider_usage'::regclass
)
select f.prosecdef and f.proowner = 'postgres'::regrole
        and f.proconfig = array['search_path=pg_catalog, pg_temp'] as restricted_function,
    t.relrowsecurity and not exists (
        select from pg_policy where polrelid = t.oid
    ) as private_table,
    has_function_privilege('ghost_finalizer', f.oid, 'EXECUTE')
        and has_schema_privilege('ghost_finalizer', f.pronamespace, 'USAGE')
        and not exists (select from aclexplode(coalesce(f.proacl, acldefault('f', f.proowner)))
                        where grantee not in (f.proowner, 'ghost_finalizer'::regrole))
        as restricted_callers,
    not exists (
        select from pg_roles r
        where rolname in ('anon','authenticated','service_role','authenticator','ghost_history_backend')
        and has_function_privilege(r.oid, f.oid, 'EXECUTE')
    ) as clients_excluded,
    not exists (
        select from pg_roles r where rolname in
            ('anon','authenticated','service_role','authenticator','ghost_history_backend','ghost_finalizer')
        and (has_any_column_privilege(r.oid, t.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
            or has_table_privilege(r.oid, t.oid, 'DELETE,TRUNCATE,TRIGGER'))
    ) as no_direct_access
from f, t;
