-- Run in full as postgres. No login, passwords, client grants or exposed RPC.
begin;
set local search_path = pg_catalog, pg_temp;
create role ghost_finalizer nologin noinherit nobypassrls;
create schema ghost_private;
revoke all on schema ghost_private from public, anon, authenticated;
grant usage on schema ghost_private to ghost_finalizer;

-- Only the trusted server may supply a freshly verified subject and claimed run.
-- Never expose this schema through PostgREST or grant role membership to clients.
create function ghost_private.finalize_history(
    subject_id uuid, run_id uuid, employee text, payload jsonb
) returns text
language plpgsql security definer
set search_path = pg_catalog, pg_temp
as $body$
declare
    owner_uuid uuid;
    stored jsonb;
    verdict text := payload->>'status';
    tasks integer := (payload->>'task_count')::integer;
    completed integer := (payload->>'completed_count')::integer;
    checks jsonb := payload->'checks';
    files jsonb := payload->'files';
    passed integer;
    result text := 'already_recorded';
begin
    -- Serialise concurrent finalisations without granting UPDATE on assignments.
    perform pg_advisory_xact_lock(hashtextextended(run_id::text, 0));
    select owner_id into strict owner_uuid from public.ghost_assignments
        where owner_id = subject_id and execution_id = run_id and employee_id = employee;

    if jsonb_typeof(checks) is distinct from 'array'
       or jsonb_typeof(files) is distinct from 'array'
       or jsonb_array_length(checks) <> tasks or jsonb_array_length(files) > completed then
        raise exception 'Invalid history shape';
    end if;
    select count(*) into passed from jsonb_array_elements(checks) c
        where c->>'status' = 'passed';
    if completed is distinct from passed
       or (verdict = 'partial' and (passed = 0 or passed >= tasks))
       or (verdict in ('failed','blocked','inconclusive') and passed <> 0) then
        raise exception 'Inconsistent history counts';
    end if;

    if not exists (select from public.ghost_outcomes
                   where owner_id = owner_uuid and execution_id = run_id) then
        insert into public.ghost_outcomes
            (owner_id, execution_id, status, task_count, completed_count, duration_ms)
            values (owner_uuid, run_id, verdict, tasks, completed, (payload->>'duration_ms')::bigint);
        insert into public.ghost_verifications
            (owner_id, execution_id, task_id, invocation_id, status, evidence_ref)
            select owner_uuid, run_id, c.task_id, c.invocation_id, c.status, c.evidence_ref
            from jsonb_to_recordset(checks) c(task_id uuid, invocation_id uuid,
                                             status text, evidence_ref uuid);
        insert into public.ghost_artifacts
            (owner_id, execution_id, task_id, artifact_id, file_type, size_bytes, sha256)
            select owner_uuid, run_id, f.task_id, f.artifact_id, f.file_type, f.size_bytes, f.sha256
            from jsonb_to_recordset(files) f(task_id uuid, artifact_id uuid,
                                             file_type text, size_bytes integer, sha256 text);
        result := 'recorded';
    end if;

    -- Compare every projected field on first write and replay. No upsert or partial repair.
    select jsonb_build_object(
        'status', o.status, 'task_count', o.task_count, 'completed_count', o.completed_count,
        'duration_ms', o.duration_ms,
        'checks', coalesce((
            select jsonb_agg(jsonb_build_object('task_id', v.task_id, 'status', v.status,
                'invocation_id', v.invocation_id, 'evidence_ref', v.evidence_ref) order by v.task_id)
            from public.ghost_verifications v
            where v.owner_id = owner_uuid and v.execution_id = run_id), '[]'::jsonb),
        'files', coalesce((
            select jsonb_agg(jsonb_build_object('task_id', a.task_id, 'artifact_id', a.artifact_id,
                'file_type', a.file_type, 'size_bytes', a.size_bytes, 'sha256', a.sha256)
                order by a.task_id)
            from public.ghost_artifacts a
            where a.owner_id = owner_uuid and a.execution_id = run_id), '[]'::jsonb)
    ) into strict stored from public.ghost_outcomes o
      where o.owner_id = owner_uuid and o.execution_id = run_id;
    if stored is distinct from payload then
        raise exception 'History mismatch';
    end if;
    return result;
end;
$body$;

revoke all on function ghost_private.finalize_history(uuid,uuid,text,jsonb)
    from public, anon, authenticated;
grant execute on function ghost_private.finalize_history(uuid,uuid,text,jsonb)
    to ghost_finalizer;

-- Check effective access before the transaction can make the function visible.
do $guard$
declare
    fn constant oid := 'ghost_private.finalize_history(uuid,uuid,text,jsonb)'::regprocedure;
    client name;
begin
    if current_user <> 'postgres' then
        raise exception 'Unexpected migration owner';
    end if;
    foreach client in array array['anon','authenticated','authenticator','service_role'] loop
        if has_schema_privilege(client, 'ghost_private', 'USAGE,CREATE')
           or has_function_privilege(client, fn, 'EXECUTE')
           or pg_has_role(client, 'ghost_finalizer', 'MEMBER')
           or pg_has_role(client, 'postgres', 'MEMBER') then
            raise exception 'Unexpected client access to history finalizer';
        end if;
    end loop;
    if exists (
        select from pg_roles r
        where r.rolname not in ('postgres','ghost_finalizer') and not r.rolsuper
          and (pg_has_role(r.oid, 'ghost_finalizer', 'MEMBER')
               or has_function_privilege(r.oid, fn, 'EXECUTE')
               or has_schema_privilege(r.oid, 'ghost_private', 'CREATE'))
    ) then
        raise exception 'Unexpected history finalizer grantee';
    end if;
    if exists (
        select from pg_auth_members where member = 'ghost_finalizer'::regrole
    ) or exists (
        select from pg_class c where c.relnamespace = 'public'::regnamespace
          and c.relname in ('ghost_assignments','ghost_outcomes','ghost_verifications','ghost_artifacts')
          and (not c.relrowsecurity
               or has_any_column_privilege('ghost_finalizer', c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
               or has_table_privilege('ghost_finalizer', c.oid, 'DELETE,TRUNCATE,TRIGGER'))
    ) then
        raise exception 'Unexpected direct history privileges or missing RLS';
    end if;
end;
$guard$;
commit;
