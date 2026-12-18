-- Generate with scripts.diagnose_storage_read. Run as one SQL Editor selection.
-- Synthetic owner claims only. No token, persistent role changes or writes.
begin read only;
do $$
declare
    a public.ghost_artifacts%rowtype;
    o storage.objects%rowtype;
    expected text;
    wire_path text;
    results jsonb;
begin
    select * into strict a from public.ghost_artifacts
    where execution_id = '__FIXTURE__'::uuid;
    select * into strict o from storage.objects
    where bucket_id = 'ghost-artifacts' and split_part(name,'/',2) = a.execution_id::text;

    expected := a.owner_id::text || '/' || a.execution_id::text || '/'
                || a.artifact_id::text || '.' || a.file_type;
    wire_path := replace(replace('__WIRE_PATH__', '{owner}', a.owner_id::text),
                         '{artifact}', a.artifact_id::text);
    results := jsonb_build_object(
        'httpx_matches_storage', wire_path = '/storage/v1/object/' || o.bucket_id || '/' || o.name,
        'download_hash_matches', nullif('__COPY_DIGEST__','') = a.sha256,
        'passed_record', a.verification = 'passed',
        'read_policy_present', exists(select from pg_policies where schemaname = 'storage'
            and tablename = 'objects' and policyname = 'ghost_artifact_read'
            and cmd = 'SELECT' and 'authenticated' = any(roles)),
        'test_a', exists(select from auth.users where id = a.owner_id
                          and email = 'ghost-test-a@example.com'),
        'object_owner', o.owner_id = a.owner_id::text,
        'exact_key', convert_to(o.name,'UTF8') = convert_to(expected,'UTF8'),
        'bucket_once', o.name not like 'ghost-artifacts/%',
        'owner_segment', split_part(o.name,'/',1) = a.owner_id::text,
        'execution_segment', split_part(o.name,'/',2) = a.execution_id::text,
        'artifact_segment', split_part(split_part(o.name,'/',3),'.',1) = a.artifact_id::text,
        'xlsx', a.file_type = 'xlsx' and right(o.name,5) = '.xlsx',
        'url_safe', o.name ~ '^[0-9a-f/-]+[.]xlsx$',
        'size_metadata', o.metadata->>'size' = a.size_bytes::text,
        'version_recorded', o.version is not null
    );

    perform set_config('request.jwt.claims', json_build_object(
        'sub',a.owner_id,'role','authenticated','is_anonymous',false)::text,true);
    set local role authenticated;
    perform set_config('storage.operation','storage.object.get_authenticated',true);
    results := results || jsonb_build_object(
        'owner_claim', auth.uid() = a.owner_id and auth.jwt()->>'is_anonymous' = 'false',
        'rls_active', row_security_active('storage.objects'::regclass),
        'artifact_visible', exists(select from public.ghost_artifacts f
            where f.owner_id = auth.uid() and f.execution_id = a.execution_id
              and f.artifact_id = a.artifact_id and f.verification = 'passed'),
        'operation_context', current_setting('storage.operation',true) = 'storage.object.get_authenticated',
        'operation_matches', storage.allow_only_operation('storage.object.get_authenticated'),
        'key_visible', exists(select from storage.objects s
            where s.bucket_id = 'ghost-artifacts' and s.name = expected)
    );
    perform set_config('storage.operation','object.get_authenticated',true);
    results := results || jsonb_build_object(
        'short_operation_matches', storage.allow_only_operation('storage.object.get_authenticated')
    );
    perform set_config('storage.operation','storage.object.list',true);
    results := results || jsonb_build_object(
        'list_denied', not exists(select from storage.objects s
            where s.bucket_id = 'ghost-artifacts' and s.name = expected)
    );
    perform set_config('ghost.fixture_result', results::text, true);
end $$;
select current_setting('ghost.fixture_result')::jsonb as diagnostic;
rollback;
