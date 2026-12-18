-- Phase 6 history only. No executable state, approval decisions or file paths.
begin;

-- The dashboard submission UUID is reused as the execution UUID.
create table public.ghost_assignments (
    owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    execution_id uuid not null,
    employee_id text not null check (employee_id in (
        'research_analyst', 'data_analyst', 'document_specialist', 'executive_assistant'
    )),
    created_at timestamptz not null default now(),
    primary key (owner_id, execution_id)
);

create index ghost_assignments_recent
    on public.ghost_assignments (owner_id, created_at desc, execution_id);

-- One terminal summary. An interrupt is not a terminal outcome.
create table public.ghost_outcomes (
    owner_id uuid not null,
    execution_id uuid not null,
    status text not null check (status in (
        'completed', 'partial', 'failed', 'blocked', 'inconclusive'
    )),
    task_count integer not null check (task_count >= 0),
    completed_count integer not null check (completed_count between 0 and task_count),
    duration_ms bigint not null check (duration_ms >= 0),
    recorded_at timestamptz not null default now(),
    primary key (owner_id, execution_id),
    foreign key (owner_id, execution_id)
        references public.ghost_assignments (owner_id, execution_id) on delete cascade,
    check (status <> 'completed' or (task_count > 0 and completed_count = task_count))
);

-- Persist only the final verification per task, including blocked tasks.
create table public.ghost_verifications (
    owner_id uuid not null,
    execution_id uuid not null,
    task_id uuid not null,
    invocation_id uuid,
    status text not null check (status in (
        'passed', 'failed', 'inconclusive', 'not_applicable'
    )),
    evidence_ref uuid,
    recorded_at timestamptz not null default now(),
    primary key (owner_id, execution_id, task_id),
    foreign key (owner_id, execution_id)
        references public.ghost_outcomes (owner_id, execution_id) on delete cascade,
    check (status <> 'passed' or (invocation_id is not null and evidence_ref is not null)),
    unique (owner_id, execution_id, task_id, status)
);

-- The composite reference requires a passed check for this owner's exact task.
create table public.ghost_artifacts (
    owner_id uuid not null,
    execution_id uuid not null,
    task_id uuid not null,
    artifact_id uuid not null,
    verification text not null default 'passed' check (verification = 'passed'),
    file_type text not null check (file_type in ('xlsx', 'docx', 'pdf')),
    size_bytes integer not null check (size_bytes between 1 and 5000000),
    sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz not null default now(),
    primary key (owner_id, artifact_id),
    unique (owner_id, execution_id, task_id),
    foreign key (owner_id, execution_id, task_id, verification)
        references public.ghost_verifications (owner_id, execution_id, task_id, status)
        on delete cascade
);

-- Clear default client privileges before granting only the required operations.
revoke all on public.ghost_assignments, public.ghost_outcomes,
    public.ghost_verifications, public.ghost_artifacts from public, anon, authenticated;
grant select on public.ghost_assignments, public.ghost_outcomes,
    public.ghost_verifications, public.ghost_artifacts to authenticated;
grant insert (execution_id, employee_id) on public.ghost_assignments to authenticated;

alter table public.ghost_assignments enable row level security;
alter table public.ghost_outcomes enable row level security;
alter table public.ghost_verifications enable row level security;
alter table public.ghost_artifacts enable row level security;

-- Supabase anonymous sign-ins can also use the authenticated role.
-- Require an explicit non-anonymous claim and a matching authenticated UID.
create policy assignments_read on public.ghost_assignments
    for select to authenticated
    using (owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false');

create policy assignments_submit on public.ghost_assignments
    for insert to authenticated
    with check (owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false');

create policy outcomes_read on public.ghost_outcomes
    for select to authenticated
    using (owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false');

create policy verifications_read on public.ghost_verifications
    for select to authenticated
    using (owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false');

create policy artifacts_read on public.ghost_artifacts
    for select to authenticated
    using (owner_id = (select auth.uid()) and (select auth.jwt() ->> 'is_anonymous') = 'false');

commit;
