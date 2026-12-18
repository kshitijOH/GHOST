-- PostgreSQL 17. Read-only. No role changes, user data or function invocation.
select current_user = 'postgres' and session_user = current_user as editor_ok,
       exists (select from pg_catalog.pg_auth_members
               where roleid = w.oid and member = 'postgres'::regrole
                 and admin_option and not inherit_option and not set_option) as admin_only,
       pg_catalog.pg_has_role(session_user,w.oid,'SET') as can_set,
       pg_catalog.pg_has_role(session_user,w.oid,'USAGE') as inherits_writer,
       not (w.rolcanlogin or w.rolsuper or w.rolbypassrls or w.rolcreaterole
            or w.rolcreatedb or w.rolreplication or w.rolinherit) as writer_restricted,
       not exists (select from pg_catalog.pg_roles c
                   where c.rolname in ('anon','authenticated','authenticator','service_role')
                     and (pg_catalog.pg_has_role(c.oid,w.oid,'MEMBER')
                          or pg_catalog.pg_has_role(c.oid,'postgres','MEMBER')))
           as clients_excluded
from pg_catalog.pg_roles w where w.rolname='ghost_finalizer';
