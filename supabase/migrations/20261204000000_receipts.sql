-- =====================================================================================================
-- Receipt files (Supabase Storage).
--
-- A private bucket, "receipts", holds each business's files under a folder named by its business_id:
--     receipts/<business_id>/<random>-<file name>
-- core.expenses.document_path stores that path, which lets an expense be "Document-backed".
-- Access follows the expense rules: members view, owners and managers add, replace and delete. App admins can
-- view (as they read every business) but not change. The bucket itself caps files at 10 MB and allows images and
-- PDFs only, so Storage enforces that whatever client uploads.
-- =====================================================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('receipts', 'receipts', false, 10485760, array['image/png', 'image/jpeg', 'image/webp', 'application/pdf'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

-- The business a receipt path belongs to (null for anything that isn't "<uuid>/<file>").
create or replace function private.receipt_business(path text)
returns uuid
language sql immutable set search_path = ''
as $$
    select case when split_part(path, '/', 1) ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                     and split_part(path, '/', 2) <> ''
                then split_part(path, '/', 1)::uuid end;
$$;
revoke execute on function private.receipt_business(text) from public, anon;
grant execute on function private.receipt_business(text) to authenticated, service_role;

create policy "receipts: members view" on storage.objects for select to authenticated
    using (bucket_id = 'receipts' and private.is_member(private.receipt_business(name)));
create policy "receipts: editors add" on storage.objects for insert to authenticated
    with check (bucket_id = 'receipts'
                and private.is_member(private.receipt_business(name), array['owner', 'manager']));
create policy "receipts: editors replace" on storage.objects for update to authenticated
    using (bucket_id = 'receipts' and private.is_member(private.receipt_business(name), array['owner', 'manager']))
    with check (bucket_id = 'receipts'
                and private.is_member(private.receipt_business(name), array['owner', 'manager']));
create policy "receipts: editors delete" on storage.objects for delete to authenticated
    using (bucket_id = 'receipts' and private.is_member(private.receipt_business(name), array['owner', 'manager']));
