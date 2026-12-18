-- Post-change synthetic RLS check only. Substitute the existing execution UUID.
begin read only;
do $$
declare
    a public.ghost_artifacts%rowtype;
    key_name text;
    op text;
    visible boolean;
    subject uuid;
    anonymous_user boolean;
begin
    select * into strict a from public.ghost_artifacts
    where execution_id = '__FIXTURE__'::uuid and file_type = 'xlsx';
    key_name := a.owner_id::text || '/' || a.execution_id::text || '/'
                || a.artifact_id::text || '.xlsx';
    set local role authenticated;
    if not row_security_active('storage.objects'::regclass) then
        raise exception 'RLS inactive';
    end if;
    for subject, anonymous_user in
        select a.owner_id, false union all select a.owner_id, true
        union all select gen_random_uuid(), false
    loop
        perform set_config('request.jwt.claims', json_build_object(
            'sub',subject,'role','authenticated','is_anonymous',anonymous_user)::text,true);
        foreach op in array array[
            'storage.object.get_authenticated', 'object.get_authenticated_info',
            'storage.object.list', 'storage.object.sign', 'storage.object.sign_many',
            'storage.object.get_public', 'object.head_authenticated_info', ''
        ] loop
            perform set_config('storage.operation',op,true);
            select exists(select from storage.objects
                where bucket_id = 'ghost-artifacts' and name = key_name) into visible;
            if visible is distinct from (
                subject = a.owner_id and not anonymous_user
                and op in ('storage.object.get_authenticated', 'object.get_authenticated_info')
            ) then
                raise exception 'Unexpected visibility for operation %', op;
            end if;
        end loop;
    end loop;
    perform set_config('ghost.read_info_result','PASS',true);
end $$;
select current_setting('ghost.read_info_result') as synthetic_rls;
rollback;
