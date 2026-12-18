-- After provisioning only. Also checked on each restricted connection.
-- Expect exactly one row, all true. No history data or function invocation.
with target as (
    select p.*, n.nspowner, n.nspacl
    from pg_catalog.pg_proc p join pg_catalog.pg_namespace n on n.oid=p.pronamespace
    where n.nspname='ghost_private' and p.proname='finalize_history'
      and p.proargtypes='2950 2950 25 3802'::oidvector -- uuid, uuid, text, jsonb
), history as (
    select * from pg_catalog.pg_class
    where relnamespace='public'::regnamespace and relkind='r'
      and relname in ('ghost_assignments','ghost_outcomes','ghost_verifications','ghost_artifacts')
), clients as (
    select * from pg_catalog.pg_roles
    where rolname in ('anon','authenticated','authenticator','service_role')
)
select
    b.rolcanlogin and not b.rolinherit and not b.rolsuper and not b.rolbypassrls
        and not b.rolcreaterole and not b.rolcreatedb and not b.rolreplication
        and b.rolconnlimit=2 and pg_has_role(b.oid,w.oid,'SET')
        and not pg_has_role(b.oid,w.oid,'USAGE')
        and not has_database_privilege(b.oid,current_database(),'CREATE')
        and not has_schema_privilege(b.oid,'public','CREATE')
        and not has_schema_privilege(b.oid,f.pronamespace,'USAGE,CREATE')
        and not has_function_privilege(b.oid,f.oid,'EXECUTE')
        and (select count(*)=1 and bool_and(roleid=w.oid and set_option
             and not inherit_option and not admin_option and grantor='postgres'::regrole)
             from pg_catalog.pg_auth_members where member=b.oid)
        and not exists (select from history h
            where has_any_column_privilege(b.oid,h.oid,'SELECT,INSERT,UPDATE,REFERENCES')
               or has_table_privilege(b.oid,h.oid,'DELETE,TRUNCATE,TRIGGER'))
        as backend_restricted,
    f.proowner='postgres'::regrole and f.nspowner=f.proowner and f.prosecdef
        and f.proconfig=array['search_path=pg_catalog, pg_temp']
        and md5(replace(f.prosrc,chr(13),''))='6f0e82ecedfe7845b268b5c435dc4c5a' as reviewed_function,
    not w.rolcanlogin and not w.rolinherit and not w.rolsuper and not w.rolbypassrls
        and not w.rolcreaterole and not w.rolcreatedb and not w.rolreplication
        and not exists (select from pg_catalog.pg_auth_members where member=w.oid)
        and has_schema_privilege(w.oid,f.pronamespace,'USAGE')
        and not has_schema_privilege(w.oid,f.pronamespace,'CREATE')
        and has_function_privilege(w.oid,f.oid,'EXECUTE') as writer_restricted,
    (select count(*)=4 and bool_and(not rolsuper and not rolcreaterole
        and not pg_has_role(oid,w.oid,'MEMBER')
        and not pg_has_role(oid,b.oid,'MEMBER')
        and not pg_has_role(oid,f.proowner,'MEMBER')
        and not has_function_privilege(oid,f.oid,'EXECUTE')
        and not has_schema_privilege(oid,f.pronamespace,'USAGE,CREATE'))
        from clients) as clients_excluded,
    not exists (select from pg_catalog.pg_roles r
        where not r.rolsuper and r.oid not in (f.proowner,w.oid)
          and ((r.oid<>b.oid and pg_has_role(r.oid,w.oid,'MEMBER'))
               or pg_has_role(r.oid,b.oid,'MEMBER') and r.oid<>b.oid
               or has_function_privilege(r.oid,f.oid,'EXECUTE')
               or has_schema_privilege(r.oid,f.pronamespace,'CREATE')))
        and not exists (select from aclexplode(coalesce(f.proacl,acldefault('f',f.proowner)))
                        where grantee=0) as no_extra_callers,
    (select count(*)=4 and bool_and(h.relrowsecurity
        and not has_any_column_privilege(w.oid,h.oid,'SELECT,INSERT,UPDATE,REFERENCES')
        and not has_table_privilege(w.oid,h.oid,'DELETE,TRUNCATE,TRIGGER'))
        from history h) as rls_and_no_direct_writer_access,
    (select count(*)=8 and bool_and(not c.rolbypassrls
        and not pg_has_role(c.oid,h.relowner,'MEMBER')
        and not has_any_column_privilege(c.oid,h.oid,'UPDATE,REFERENCES')
        and not has_table_privilege(c.oid,h.oid,'INSERT,DELETE,TRUNCATE,TRIGGER')
        and has_table_privilege(c.oid,h.oid,'SELECT')=(c.rolname='authenticated')
        and has_any_column_privilege(c.oid,h.oid,'SELECT')=(c.rolname='authenticated')
        and not exists (
            select from pg_catalog.pg_attribute a where a.attrelid=h.oid
              and a.attnum>0 and not a.attisdropped
              and has_column_privilege(c.oid,h.oid,a.attnum,'INSERT') is distinct from
                 (c.rolname='authenticated' and h.relname='ghost_assignments'
                  and a.attname in ('employee_id','execution_id'))))
        from history h cross join clients c where c.rolname in ('anon','authenticated'))
        as client_grants_preserved
from target f cross join pg_catalog.pg_roles w cross join pg_catalog.pg_roles b
where w.rolname='ghost_finalizer' and b.rolname='ghost_history_backend';
