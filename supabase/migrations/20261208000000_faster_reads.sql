-- Faster loading and saving for businesses with a lot of data.
--
-- 1. Row-level security checked membership once per row: every policy called private.is_member(business_id),
--    a function the planner can't inline, so reading 26,000 transactions ran 26,000 membership lookups, on every
--    page request. The policies below compare business_id with the caller's businesses, a set worked out once per
--    query (an InitPlan), so a page costs the same however many rows the business has. Who can see or change what
--    is unchanged: members (and admins) read, owners and managers write, as before.
-- 2. Indexes that match how the app pages through a business's rows, so a page is read from the index in order
--    instead of sorting every row of the business first.

-- The businesses the caller belongs to (with one of `roles`, when given). Admins read every business, so with
-- no role list they get all of them, as private.is_member() does.
create or replace function private.my_businesses(roles text[] default null)
returns setof uuid
language sql stable security definer set search_path = ''
as $$
    select m.business_id from public.business_members m
    where m.user_id = (select auth.uid()) and (roles is null or m.role = any (roles))
    union
    select b.business_id from public.businesses b
    where roles is null and (select private.is_admin());
$$;
revoke execute on function private.my_businesses(text[]) from public, anon;
grant execute on function private.my_businesses(text[]) to authenticated, service_role;

do $$
declare
    t text;
    readers constant text := 'business_id in (select private.my_businesses())';
    editors constant text := 'business_id in (select private.my_businesses(array[''owner'', ''manager'']))';
    batch_editors text;
begin
    foreach t in array array[
        'raw.upload_batches',
        'core.customers', 'core.deposits', 'core.staff', 'core.registers',
        'core.transactions', 'core.line_items', 'core.expenses', 'core.analyst_questions'
    ] loop
        execute format('drop policy "members read" on %s', t);
        execute format('create policy "members read" on %s for select to authenticated using (%s)', t, readers);
        if t <> 'core.analyst_questions' then
            execute format('drop policy "editors insert" on %s', t);
            execute format('create policy "editors insert" on %s for insert to authenticated with check (%s)',
                           t, editors);
        end if;
        execute format('drop policy "editors update" on %s', t);
        execute format('create policy "editors update" on %s for update to authenticated using (%s) with check (%s)',
                       t, editors, editors);
        execute format('drop policy "editors delete" on %s', t);
        execute format('create policy "editors delete" on %s for delete to authenticated using (%s)', t, editors);
    end loop;

    -- Raw rows belong to an upload batch; scope them through the batches the caller can see / edit.
    foreach t in array array['raw.transaction_rows', 'raw.item_rows', 'raw.rejected_rows'] loop
        batch_editors := format('batch_id in (select u.batch_id from raw.upload_batches u where u.%s)', editors);
        execute format('drop policy "members read" on %s', t);
        execute format('create policy "members read" on %s for select to authenticated using (batch_id in '
                       '(select u.batch_id from raw.upload_batches u where u.%s))', t, readers);
        execute format('drop policy "editors insert" on %s', t);
        execute format('create policy "editors insert" on %s for insert to authenticated with check (%s)',
                       t, batch_editors);
        execute format('drop policy "editors update" on %s', t);
        execute format('create policy "editors update" on %s for update to authenticated using (%s) with check (%s)',
                       t, batch_editors, batch_editors);
        execute format('drop policy "editors delete" on %s', t);
        execute format('create policy "editors delete" on %s for delete to authenticated using (%s)',
                       t, batch_editors);
    end loop;
end $$;

drop policy "members log questions" on core.analyst_questions;
create policy "members log questions" on core.analyst_questions for insert to authenticated
    with check (business_id in (select private.my_businesses()) and asked_by = (select auth.uid()));

-- Paging order the app uses: transactions by (sold_at, transaction_id) within a business and status, line
-- items by line_item_id within a business.
create index if not exists transactions_page_idx on core.transactions (business_id, status, sold_at, transaction_id);
create index if not exists line_items_page_idx on core.line_items (business_id, line_item_id);
