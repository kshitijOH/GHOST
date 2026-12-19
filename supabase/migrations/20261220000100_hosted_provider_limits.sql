-- Apply once as postgres. The existing backend can only spend quota, never reset it.
begin;
set local search_path = pg_catalog, pg_temp;

create table ghost_private.provider_usage (
    provider text not null check (provider in ('gemini','tavily')),
    utc_day date not null,
    bucket text not null,
    attempts integer not null check (attempts > 0),
    primary key (provider, utc_day, bucket)
);
alter table ghost_private.provider_usage enable row level security;
revoke all on ghost_private.provider_usage from public, anon, authenticated,
    authenticator, service_role, ghost_history_backend, ghost_finalizer;

create function ghost_private.reserve_provider_request(
    subject_id uuid, run_id uuid, requested_provider text
) returns boolean
language plpgsql security definer
set search_path = pg_catalog, pg_temp
as $body$
declare
    today date := (statement_timestamp() at time zone 'UTC')::date;
    target text;
    ceiling integer;
begin
    if session_user <> 'ghost_history_backend'
        or requested_provider is null or requested_provider not in ('gemini','tavily')
        or not exists (select from public.ghost_assignments
                       where owner_id = subject_id and execution_id = run_id)
        or exists (select from public.ghost_outcomes
                   where owner_id = subject_id and execution_id = run_id) then
        raise exception 'Invalid quota context';
    end if;

    -- Always lock the shared row first. A denial aborts both increments.
    foreach target in array array['project', subject_id::text] loop
        ceiling := case when requested_provider = 'gemini'
            then case when target = 'project' then 12 else 4 end
            else case when target = 'project' then 6 else 2 end end;
        insert into ghost_private.provider_usage as usage_row
            (provider, utc_day, bucket, attempts)
            values (requested_provider, today, target, 1)
        on conflict (provider, utc_day, bucket) do update
            set attempts = usage_row.attempts + 1 where usage_row.attempts < ceiling;
        if not found then
            raise exception 'Quota exhausted';
        end if;
    end loop;
    return true;
end;
$body$;

revoke all on function ghost_private.reserve_provider_request(uuid,uuid,text)
    from public, anon, authenticated, authenticator, service_role, ghost_history_backend;
grant execute on function ghost_private.reserve_provider_request(uuid,uuid,text)
    to ghost_finalizer;

do $check$
begin
    if current_user <> 'postgres' or exists (
        select from pg_roles r where rolname in
            ('anon','authenticated','authenticator','service_role','ghost_history_backend')
        and (has_function_privilege(r.oid,
            'ghost_private.reserve_provider_request(uuid,uuid,text)', 'EXECUTE')
            or has_any_column_privilege(r.oid, 'ghost_private.provider_usage',
                                       'SELECT,INSERT,UPDATE,REFERENCES'))
    ) then
        raise exception 'Unexpected quota permissions';
    end if;
end;
$check$;
commit;
