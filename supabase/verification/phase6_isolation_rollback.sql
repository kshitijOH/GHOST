-- Run the WHOLE file once in the GHOST SQL Editor as postgres.
-- Synthetic claims exercise PostgreSQL policies, not token validation.
begin;
set local search_path = pg_catalog;
set local lock_timeout = '2s';
set local statement_timeout = '15s';

do $test$
declare
    tables constant text[] := array['ghost_assignments','ghost_outcomes',
                                    'ghost_verifications','ghost_artifacts'];
    ids uuid[];
    runs uuid[] := array[gen_random_uuid(), gen_random_uuid()];
    uid uuid;
    job uuid;
    task uuid;
    spare uuid;
    pending uuid;
    t text;
    rel regclass;
    stage text := 'preflight';
    visible integer;
    own integer;
    original_role name := current_user;
begin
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

    for i in 1..2 loop
        stage := 'fixture ' || i;
        uid := ids[i];
        job := runs[i];
        task := gen_random_uuid();
        insert into public.ghost_assignments(execution_id, employee_id, owner_id)
            values (job, 'data_analyst', uid);
        insert into public.ghost_outcomes(owner_id, execution_id, status, task_count, completed_count, duration_ms)
            values (uid, job, 'completed', 1, 1, 1);
        insert into public.ghost_verifications(owner_id, execution_id, task_id, invocation_id, status, evidence_ref)
            values (uid, job, task, gen_random_uuid(), 'passed', gen_random_uuid());
        insert into public.ghost_artifacts(owner_id, execution_id, task_id, artifact_id, file_type, size_bytes, sha256)
            values (uid, job, task, gen_random_uuid(), 'pdf', 1, repeat('0',64));
    end loop;

    -- Only the designated client roles perform the checks below.
    for i in 1..3 loop
        uid := ids[least(i,2)];
        job := runs[least(i,2)];
        stage := 'identity ' || i;
        perform set_config('request.jwt.claims', json_build_object(
            'sub',uid,'role','authenticated','is_anonymous',i=3)::text,true);
        set local role authenticated;
        if current_user <> 'authenticated' or auth.uid() is distinct from uid
           or (auth.jwt()->>'is_anonymous') is distinct from (i=3)::text then
            raise exception 'Unexpected context';
        end if;
        foreach t in array tables loop
            stage := 'visibility ' || i || ' ' || t;
            if not row_security_active(format('public.%I',t)::regclass) then
                raise exception 'RLS inactive';
            end if;
            execute format('select count(*), count(*) filter (where owner_id=$1 and execution_id=$2)
                            from public.%I where execution_id=any($3)',t)
                into visible, own using uid, job, runs;
            if visible <> own or own <> (case when i=3 then 0 else 1 end) then
                raise exception 'Unexpected visibility';
            end if;
        end loop;
        if i=3 then
            stage := 'anonymous claim insert';
            begin
                insert into public.ghost_assignments(execution_id,employee_id)
                    values (gen_random_uuid(),'data_analyst');
                raise exception 'Unexpected grant';
            exception when insufficient_privilege then null;
            end;
            exit;
        end if;

        stage := 'owner default ' || i;
        pending := gen_random_uuid();
        insert into public.ghost_assignments(execution_id, employee_id)
            values (pending,'data_analyst');
        if not exists (select from public.ghost_assignments
                       where owner_id=uid and execution_id=pending) then
            raise exception 'Incorrect owner';
        end if;
        stage := 'spoof owner ' || i;
        begin
            insert into public.ghost_assignments(owner_id,execution_id,employee_id)
                values (ids[3-i],gen_random_uuid(),'data_analyst');
            raise exception 'Unexpected grant';
        exception when insufficient_privilege then null;
        end;
        stage := 'forge outcome ' || i;
        begin
            insert into public.ghost_outcomes(owner_id,execution_id,status,task_count,completed_count,duration_ms)
                values (uid,pending,'completed',1,1,1);
            raise exception 'Unexpected grant';
        exception when insufficient_privilege then null;
        end;
        spare := gen_random_uuid();
        stage := 'forge verification ' || i;
        begin
            insert into public.ghost_verifications(owner_id,execution_id,task_id,invocation_id,status,evidence_ref)
                values (uid,job,spare,gen_random_uuid(),'passed',gen_random_uuid());
            raise exception 'Unexpected grant';
        exception when insufficient_privilege then null;
        end;
        -- Provide a valid unused parent for the artifact denial probe.
        execute format('set local role %I',original_role);
        stage := 'artifact parent ' || i;
        if current_user <> original_role then raise exception 'Role restore failed'; end if;
        insert into public.ghost_verifications(owner_id,execution_id,task_id,invocation_id,status,evidence_ref)
            values (uid,job,spare,gen_random_uuid(),'passed',gen_random_uuid());
        set local role authenticated;
        stage := 'forge artifact ' || i;
        begin
            insert into public.ghost_artifacts(owner_id,execution_id,task_id,artifact_id,file_type,size_bytes,sha256)
                values (uid,job,spare,gen_random_uuid(),'pdf',1,repeat('0',64));
            raise exception 'Unexpected grant';
        exception when insufficient_privilege then null;
        end;
    end loop;

    stage := 'anon role';
    execute format('set local role %I',original_role);
    perform set_config('request.jwt.claims','{"role":"anon"}',true);
    set local role anon;
    if current_user <> 'anon' or auth.uid() is not null then raise exception 'Unexpected context'; end if;
    foreach t in array tables loop
        stage := 'anon read ' || t;
        begin
            execute format('select count(*) from public.%I where execution_id=any($1)',t)
                into visible using runs;
            raise exception 'Unexpected grant';
        exception when insufficient_privilege then null;
        end;
    end loop;
    stage := 'anon insert';
    begin
        insert into public.ghost_assignments(execution_id,employee_id)
            values (gen_random_uuid(),'data_analyst');
        raise exception 'Unexpected grant';
    exception when insufficient_privilege then null;
    end;
    execute format('set local role %I',original_role);
    perform set_config('ghost.test_result','PASS',true);
    raise notice 'GHOST isolation PASS';
exception when others then
    -- The enclosing exception block undoes fixtures before reporting failure.
    perform set_config('ghost.test_result','FAIL ' || stage || ' ' || sqlstate,true);
    raise warning 'GHOST isolation FAIL % %', stage, sqlstate;
end
$test$;
select current_setting('ghost.test_result') as isolation_result;
rollback;
