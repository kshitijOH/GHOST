-- After migration only. Run each SELECT separately to see every result.
-- Reads PostgreSQL metadata only. No user rows or authentication claims.

-- 1. Four ordinary tables. All should have rls_enabled = true.
select c.relname as table_name, pg_get_userbyid(c.relowner) as table_owner,
       c.relrowsecurity as rls_enabled, c.relforcerowsecurity as forced_rls
from pg_catalog.pg_class c
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relkind = 'r'
  and c.relname in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
order by c.relname;

-- 2. Check keys, owner-bound references, checks and validation status.
select c.relname as table_name, k.conname, k.convalidated,
       pg_get_constraintdef(k.oid) as definition
from pg_catalog.pg_constraint k
join pg_catalog.pg_class c on c.oid = k.conrelid
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
order by c.relname, k.conname;

-- 3. Check the recent-history index and all primary and unique indexes.
select tablename, indexname, indexdef
from pg_catalog.pg_indexes
where schemaname = 'public'
  and tablename in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
order by tablename, indexname;

-- 4. Four SELECT policies and one INSERT policy, all for authenticated.
select tablename, policyname, permissive, roles, cmd, qual, with_check
from pg_catalog.pg_policies
where schemaname = 'public'
  and tablename in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
order by tablename, policyname;

-- 5. Effective client privileges, including inherited and PUBLIC grants.
-- Eight rows. Only authenticated may read. Neither role may bypass RLS,
-- insert whole rows, update, delete, truncate, create triggers or reference.
select r.rolname, c.relname as table_name, r.rolsuper, r.rolbypassrls,
       pg_has_role(r.oid, c.relowner, 'USAGE') as inherits_owner,
       has_table_privilege(r.oid, c.oid, 'SELECT') as can_read,
       has_table_privilege(r.oid, c.oid, 'INSERT') as full_insert,
       has_any_column_privilege(r.oid, c.oid, 'UPDATE') as can_update,
       has_table_privilege(r.oid, c.oid, 'DELETE') as can_delete,
       has_table_privilege(r.oid, c.oid, 'TRUNCATE') as can_truncate,
       has_table_privilege(r.oid, c.oid, 'TRIGGER') as can_trigger,
       has_any_column_privilege(r.oid, c.oid, 'REFERENCES') as can_reference,
       has_any_column_privilege(r.oid, c.oid, 'SELECT') as any_read
from pg_catalog.pg_roles r
cross join pg_catalog.pg_class c
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and r.rolname in ('anon', 'authenticated')
  and c.relname in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
order by r.rolname, c.relname;

-- 6. Exactly two rows, authenticated on ghost_assignments only.
select r.rolname, c.relname as table_name, a.attname as insertable_column
from pg_catalog.pg_roles r
cross join pg_catalog.pg_class c
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
join pg_catalog.pg_attribute a on a.attrelid = c.oid
where n.nspname = 'public' and r.rolname in ('anon', 'authenticated')
  and c.relname in ('ghost_assignments', 'ghost_outcomes', 'ghost_verifications', 'ghost_artifacts')
  and a.attnum > 0 and not a.attisdropped
  and has_column_privilege(r.oid, c.oid, a.attnum, 'INSERT')
order by r.rolname, c.relname, a.attname;
