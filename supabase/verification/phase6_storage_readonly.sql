-- Expect a single private bucket and only the two reviewed authenticated policies.
select id, public, file_size_limit, allowed_mime_types from storage.buckets
where id = 'ghost-artifacts';

select tablename, policyname, roles, cmd, qual, with_check from pg_policies
where schemaname = 'storage' and tablename in ('objects', 'buckets')
order by policyname;
