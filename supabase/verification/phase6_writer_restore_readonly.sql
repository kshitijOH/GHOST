-- Run the same single SELECT before and after A. Compare the fingerprints.
with memberships as (
    select oid, roleid, member, grantor, admin_option, inherit_option, set_option
    from pg_catalog.pg_auth_members
    where roleid='ghost_finalizer'::regrole or member='ghost_finalizer'::regrole
), fixture as (
    select 'ea91085a-a42e-43be-8025-497c16593ba2'::uuid as job
)
select current_user='postgres' and session_user=current_user as editor_ok,
       (select count(*)=1 and bool_and(member='postgres'::regrole
             and roleid='ghost_finalizer'::regrole and grantor<>'postgres'::regrole
             and admin_option and not inherit_option and not set_option)
        from memberships) as admin_only,
       not pg_has_role(session_user,'ghost_finalizer','SET')
         and not pg_has_role(session_user,'ghost_finalizer','USAGE') as no_set_or_inherit,
       not exists (select from public.ghost_assignments where execution_id=job)
         and not exists (select from public.ghost_outcomes where execution_id=job)
         and not exists (select from public.ghost_verifications where execution_id=job)
         and not exists (select from public.ghost_artifacts where execution_id=job) as fixture_absent,
       (select md5(jsonb_agg(to_jsonb(m) order by oid)::text) from memberships m)
         as membership_fingerprint
from fixture;
