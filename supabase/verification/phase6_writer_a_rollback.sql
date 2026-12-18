-- Run the WHOLE file once in the GHOST SQL Editor as postgres.
-- Synthetic claims exercise PostgreSQL policies, not token validation.
begin;
set local search_path = pg_catalog;
set local lock_timeout = '2s';
set local statement_timeout = '40s';

do $test$
declare
    tables constant text[] := array['ghost_assignments','ghost_outcomes',
                                    'ghost_verifications','ghost_artifacts'];
    ids uuid[];
    uid uuid;
    job constant uuid := 'ea91085a-a42e-43be-8025-497c16593ba2';
    task uuid := gen_random_uuid();
    payload jsonb;
    actor text;
    failed_table text;
    t text;
    rel regclass;
    stage text := 'preflight';
    original_role name := current_user;
begin
    stage := 'editor context';
    if original_role <> 'postgres' then raise exception 'Wrong editor role'; end if;
    stage := 'SET LOCAL ROLE ghost_finalizer';
    set local role ghost_finalizer;
    stage := 'restore postgres';
    set local role postgres;

    -- No fixtures until all four ordinary tables pass the side-effect checks.
    foreach t in array tables loop
        stage := 'preflight ' || t;
        rel := format('public.%I', t)::regclass;
        execute format('lock table public.%I in row exclusive mode', t);
        if not exists (select from pg_class where oid = rel and relkind = 'r'
                       and relrowsecurity and not relispartition)
           or exists (select from pg_trigger where tgrelid = rel and not tgisinternal)
           or exists (select from pg_rewrite where ev_class = rel)
           or exists (select from pg_inherits where inhparent = rel or inhrelid = rel)
           or exists (select from pg_attribute where attrelid = rel
                      and (attidentity <> '' or attgenerated <> ''))
           or exists (select from pg_attrdef where adrelid = rel
                      and pg_get_expr(adbin, adrelid) not in ('now()', 'auth.uid()', '''passed''::text'))
        then
            raise exception 'Unexpected relation or write hooks';
        end if;
    end loop;
    stage := 'confirmed test identities';
    select array_agg(id order by email) into ids from auth.users
    where email in ('ghost-test-a@example.com','ghost-test-b@example.com')
      and email_confirmed_at is not null and is_anonymous is false and deleted_at is null;
    if cardinality(ids) is distinct from 2 or ids[1] = ids[2] then
        raise exception 'Missing test identity';
    end if;
    stage := 'fixture safety';
    uid := ids[1];
    if original_role <> 'postgres' or exists (
        select from public.ghost_assignments where execution_id=job
    ) or not exists (
        select from pg_proc
        where oid='ghost_private.finalize_history(uuid,uuid,text,jsonb)'::regprocedure
        and proowner='postgres'::regrole and prosecdef
        and proconfig=array['search_path=pg_catalog, pg_temp']
        and md5(replace(prosrc,chr(13),''))='6f0e82ecedfe7845b268b5c435dc4c5a'
    ) then raise exception 'Unexpected setup'; end if;

    insert into public.ghost_assignments(owner_id,execution_id,employee_id)
        values (uid,job,'data_analyst');
    payload := jsonb_build_object(
        'status','completed','task_count',1,'completed_count',1,'duration_ms',1,
        'checks',jsonb_build_array(jsonb_build_object(
            'task_id',task,'invocation_id',gen_random_uuid(),
            'status','passed','evidence_ref',gen_random_uuid())),
        'files',jsonb_build_array(jsonb_build_object(
            'task_id',task,'artifact_id',gen_random_uuid(),'file_type','xlsx',
            'size_bytes',1,'sha256',repeat('0',64))));

    foreach actor in array array['anon','authenticated','ghost_finalizer'] loop
        stage := 'claims setup ' || actor;
        perform set_config('request.jwt.claims',case when actor='authenticated' then
            jsonb_build_object('role',actor,'sub',uid,'is_anonymous',false)::text
            else '{}' end,true);
        stage := 'SET LOCAL ROLE ' || actor;
        execute format('set local role %I',actor);
        if current_user <> actor then raise exception 'Role mismatch'; end if;
        stage := 'direct insert ' || actor;
        begin
            insert into public.ghost_outcomes
                (owner_id,execution_id,status,task_count,completed_count,duration_ms)
                values (uid,job,'completed',1,1,1);
            raise exception 'Unexpected direct insert';
        exception when insufficient_privilege then null;
        end;
        if actor <> 'ghost_finalizer' then
            stage := 'function denial ' || actor;
            begin
                perform ghost_private.finalize_history(uid,job,'data_analyst',payload);
                raise exception 'Unexpected access';
            exception when insufficient_privilege then null;
            end;
        end if;
        set local role postgres;
    end loop;

    stage := 'owner mismatch';
    set local role ghost_finalizer;
    begin
        perform ghost_private.finalize_history(ids[2],job,'data_analyst',payload);
        raise exception 'Accepted wrong owner';
    exception when no_data_found then null;
    end;
    stage := 'employee mismatch';
    begin
        perform ghost_private.finalize_history(uid,job,'research_analyst',payload);
        raise exception 'Accepted wrong employee';
    exception when no_data_found then null;
    end;

    stage := 'late artifact failure';
    begin
        perform ghost_private.finalize_history(uid,job,'data_analyst',
            jsonb_set(payload,'{files,0,size_bytes}','0'::jsonb));
        raise exception 'Accepted invalid artifact';
    exception when check_violation then
        get stacked diagnostics failed_table = table_name;
        if failed_table is distinct from 'ghost_artifacts' then raise; end if;
    end;
    set local role postgres;
    stage := 'no partial rows';
    if exists (select from public.ghost_outcomes where execution_id=job)
       or exists (select from public.ghost_verifications where execution_id=job)
       or exists (select from public.ghost_artifacts where execution_id=job)
    then raise exception 'Partial write'; end if;

    stage := 'first call';
    set local role ghost_finalizer;
    if ghost_private.finalize_history(uid,job,'data_analyst',payload)
        is distinct from 'recorded' then raise exception 'Missing first write'; end if;
    stage := 'exact replay';
    if ghost_private.finalize_history(uid,job,'data_analyst',payload)
        is distinct from 'already_recorded' then raise exception 'Replay failed'; end if;
    stage := 'conflicting replay';
    begin
        perform ghost_private.finalize_history(uid,job,'data_analyst',
            jsonb_set(payload,'{duration_ms}','2'::jsonb));
        raise exception 'Accepted changed outcome';
    exception when raise_exception then
        if sqlerrm <> 'History mismatch' then raise; end if;
    end;
    set local role postgres;
    stage := 'unchanged rows';
    if (select count(*) from public.ghost_outcomes where execution_id=job and duration_ms=1) <> 1
       or (select count(*) from public.ghost_verifications where execution_id=job) <> 1
       or (select count(*) from public.ghost_artifacts where execution_id=job) <> 1
    then raise exception 'Unexpected rows'; end if;

    -- Run B in a second session during this window. A alone cannot prove contention.
    perform pg_sleep(15);
    perform set_config('ghost.writer_a','PASS',true);
    raise notice 'GHOST writer A PASS';
exception when others then
    perform set_config('ghost.writer_a','FAIL ' || stage || ' ' || sqlstate,true);
    raise warning 'GHOST writer A FAIL % %',stage,sqlstate;
end
$test$;
select current_setting('ghost.writer_a') as writer_a;
rollback;
