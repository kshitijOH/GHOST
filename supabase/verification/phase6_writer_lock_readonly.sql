-- Optional second session while A sleeps. Tests only the lock, not a second writer call.
begin read only;
set local search_path = pg_catalog;
with key_value as (
    select hashtextextended('ea91085a-a42e-43be-8025-497c16593ba2',0) as k
)
select case when exists (
    select from pg_locks where pid<>pg_backend_pid() and locktype='advisory'
      and database=(select oid from pg_database where datname=current_database())
      and granted and mode='ExclusiveLock' and objsubid=1
      and classid::bigint=((k >> 32) & 4294967295) and objid::bigint=(k & 4294967295)
) and not pg_try_advisory_xact_lock(k)
then 'LOCK HELD' else 'INCONCLUSIVE' end as lock_probe from key_value;
rollback;
