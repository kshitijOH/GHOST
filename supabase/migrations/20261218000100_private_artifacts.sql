-- Review before applying. Create the empty private bucket through Storage first.
begin;
do $$
begin
    if not exists (
        select 1 from storage.buckets
        where id = 'ghost-artifacts' and name = id and public is false
          and file_size_limit between 1 and 5000000
          and cardinality(allowed_mime_types) = 3
          and allowed_mime_types @> array[
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'application/pdf']
    ) or exists (select from storage.objects where bucket_id = 'ghost-artifacts') then
        raise exception 'Check empty private bucket, size and MIME limits';
    end if;
    -- Do not combine new grants with unknown permissive policies.
    if exists (select from pg_policies where schemaname = 'storage'
               and tablename in ('objects','buckets') and permissive = 'PERMISSIVE')
       or exists (select from pg_class where oid in ('storage.objects'::regclass,
                   'storage.buckets'::regclass, 'public.ghost_artifacts'::regclass)
                   and not relrowsecurity)
       or exists (select from pg_roles where rolname in ('anon','authenticated')
                  and (rolsuper or rolbypassrls)) then
        raise exception 'Review existing storage access before applying';
    end if;
end $$;

create policy ghost_artifact_create on storage.objects for insert to authenticated
with check (
    bucket_id = 'ghost-artifacts'
    and storage.allow_only_operation('storage.object.upload')
    and (select auth.jwt() ->> 'is_anonymous') = 'false'
    and exists (
        select from public.ghost_artifacts a
        where a.owner_id = (select auth.uid()) and a.verification = 'passed'
          and storage.objects.name = a.owner_id::text || '/' || a.execution_id::text
              || '/' || a.artifact_id::text || '.' || a.file_type
    )
);

create policy ghost_artifact_read on storage.objects for select to authenticated
using (
    bucket_id = 'ghost-artifacts'
    and storage.allow_only_operation('storage.object.get_authenticated')
    and (select auth.jwt() ->> 'is_anonymous') = 'false'
    and exists (
        select from public.ghost_artifacts a
        where a.owner_id = (select auth.uid()) and a.verification = 'passed'
          and storage.objects.name = a.owner_id::text || '/' || a.execution_id::text
              || '/' || a.artifact_id::text || '.' || a.file_type
    )
);
commit;
