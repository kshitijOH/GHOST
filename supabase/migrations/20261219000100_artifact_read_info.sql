-- Only change the existing SELECT predicate. Preserve role, command and INSERT policy.
begin;
do $$
begin
    if not exists (
        select from pg_policies
        where schemaname = 'storage' and tablename = 'objects'
          and policyname = 'ghost_artifact_read' and cmd = 'SELECT'
          and roles = array['authenticated']::name[]
    ) or not exists (
        select from storage.buckets where id = 'ghost-artifacts' and public is false
    ) then
        raise exception 'Unexpected private bucket or policy target';
    end if;
end $$;

alter policy ghost_artifact_read on storage.objects
using (
    bucket_id = 'ghost-artifacts'
    and (
        storage.allow_only_operation('storage.object.get_authenticated')
        or storage.allow_only_operation('object.get_authenticated_info')
    )
    and (select auth.jwt() ->> 'is_anonymous') = 'false'
    and exists (
        select from public.ghost_artifacts a
        where a.owner_id = (select auth.uid()) and a.verification = 'passed'
          and storage.objects.name = a.owner_id::text || '/' || a.execution_id::text
              || '/' || a.artifact_id::text || '.' || a.file_type
    )
);
commit;
