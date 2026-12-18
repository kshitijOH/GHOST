-- Run once in a SECOND SQL Editor session while A is sleeping.
begin;
set local search_path = pg_catalog;
set local lock_timeout = '1500ms';
set local statement_timeout = '6s';
do $test$
declare
    job constant uuid := 'ea91085a-a42e-43be-8025-497c16593ba2';
    k bigint := hashtextextended(job::text,0);
    holder integer;
    stage text := 'lock lookup';
    uid uuid;
    outcome text := 'INCONCLUSIVE: no overlapping session';
begin
    select pid into holder from pg_locks
    where locktype='advisory' and granted and mode='ExclusiveLock'
      and database=(select oid from pg_database where datname=current_database())
      and classid::bigint=((k >> 32) & 4294967295)
      and objid::bigint=(k & 4294967295) and objsubid=1 and pid<>pg_backend_pid();
    if holder is not null then
        select id into strict uid from auth.users where email='ghost-test-a@example.com';
        if exists (select from public.ghost_assignments where execution_id=job)
           or not exists (select from pg_proc
               where oid='ghost_private.finalize_history(uuid,uuid,text,jsonb)'::regprocedure
               and md5(replace(prosrc,chr(13),''))='6f0e82ecedfe7845b268b5c435dc4c5a')
        then raise exception 'Unexpected fixture or function'; end if;
        stage := 'SET LOCAL ROLE ghost_finalizer';
        set local role ghost_finalizer;
        stage := 'competing call';
        begin
            -- A's assignment is uncommitted. The lock must precede the lookup.
            perform ghost_private.finalize_history(uid,job,'data_analyst',
                '{"status":"failed","task_count":0,"completed_count":0,"duration_ms":1,"checks":[],"files":[]}'::jsonb);
            raise exception 'Unexpected concurrent write';
        exception
            when lock_not_available then
                if exists (select from pg_locks where pid=holder and locktype='advisory'
                    and granted and mode='ExclusiveLock' and objsubid=1
                    and classid::bigint=((k >> 32) & 4294967295)
                    and objid::bigint=(k & 4294967295)) then
                    outcome := 'PASS: competing call blocked';
                end if;
            when no_data_found then outcome := 'INCONCLUSIVE: assignment invisible or lock released';
        end;
        set local role postgres;
    end if;
    perform set_config('ghost.writer_b',outcome,true);
    raise notice 'GHOST writer B %',outcome;
exception when others then
    perform set_config('ghost.writer_b','FAIL ' || stage || ' ' || sqlstate,true);
    raise warning 'GHOST writer B FAIL %',sqlstate;
end
$test$;
select current_setting('ghost.writer_b') as writer_b;
rollback;
