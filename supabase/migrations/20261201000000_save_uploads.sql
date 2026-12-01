-- =====================================================================================================
-- Saving uploads and expenses from the app.
--
-- The raw schema isn't exposed through the Data API, so uploads go through core.ingest_upload(): one call saves
-- the batch, the rows as received, the rejected rows and the core rows in a single transaction. It runs with
-- the caller's permissions (SECURITY INVOKER), so row-level security decides who may upload (owners, managers).
--
-- Re-uploading the same period replaces the earlier upload of that period: transactions are updated in place,
-- rows that are no longer in the file are removed, and line items are reloaded.
-- =====================================================================================================

create or replace function core.ingest_upload(
    p_business      uuid,
    p_kind          text,
    p_file_name     text,
    p_period_start  date,
    p_period_end    date,
    p_raw           jsonb,   -- [{column: value, ...}] every row as received, in file order
    p_rejected      jsonb,   -- [{row_number, reason, data}] rows the app's cleaning rejected
    p_rows          jsonb    -- cleaned rows (see the column lists below), each with row_number
)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_tz        text;
    v_batch     uuid;
    v_old       uuid[];
    v_saved     integer := 0;
    v_removed   integer := 0;
    v_linked    integer := 0;
begin
    if p_kind not in ('transactions', 'items') then
        raise exception 'unknown upload kind: %', p_kind using errcode = '22023';
    end if;
    select timezone into v_tz from public.businesses where business_id = p_business;
    if v_tz is null then  -- not visible to the caller (row-level security) or doesn't exist
        raise exception 'business not found' using errcode = '42501';
    end if;

    -- Earlier uploads of the same period (or the same file name when there is no period) get replaced.
    select coalesce(array_agg(batch_id), '{}') into v_old
    from raw.upload_batches
    where business_id = p_business and kind = p_kind
      and ((p_period_start is not null and period_start = p_period_start and period_end is not distinct from p_period_end)
           or (p_period_start is null and period_start is null and file_name = p_file_name));

    insert into raw.upload_batches (business_id, kind, file_name, period_start, period_end, row_count)
    values (p_business, p_kind, p_file_name, p_period_start, p_period_end, jsonb_array_length(p_raw))
    returning batch_id into v_batch;

    if p_kind = 'transactions' then
        insert into raw.transaction_rows (batch_id, row_number, data)
        select v_batch, n::integer, r from jsonb_array_elements(p_raw) with ordinality as t(r, n);
    else
        insert into raw.item_rows (batch_id, row_number, data)
        select v_batch, n::integer, r from jsonb_array_elements(p_raw) with ordinality as t(r, n);
    end if;

    insert into raw.rejected_rows (batch_id, row_number, reason, data)
    select v_batch, (r ->> 'row_number')::integer, r ->> 'reason', r -> 'data'
    from jsonb_array_elements(p_rejected) as t(r);

    if p_kind = 'transactions' then
        -- Dimensions first (foreign keys); Square IDs are natural keys within the business.
        insert into core.customers (business_id, customer_id)
        select distinct p_business, x.customer_id from jsonb_to_recordset(p_rows) as x(customer_id text)
        where x.customer_id is not null
        on conflict do nothing;
        insert into core.deposits (business_id, deposit_id)
        select distinct p_business, x.deposit_id from jsonb_to_recordset(p_rows) as x(deposit_id text)
        where x.deposit_id is not null
        on conflict do nothing;
        insert into core.staff (business_id, staff_id, staff_name)
        select distinct p_business, x.staff_id, x.staff_id from jsonb_to_recordset(p_rows) as x(staff_id text)
        where x.staff_id is not null
        on conflict do nothing;

        insert into core.transactions (
            business_id, transaction_id, payment_id, event_type, status, sold_at, gross_sales, discounts,
            service_charges, net_sales, gift_card_sales, tax, tip, partial_refunds, total_collected, fees, net_total,
            card_amount, cash_amount, gift_card_amount, other_tender_amount, source, channel, location,
            dining_option, refund_reason, customer_id, deposit_id, staff_id, batch_id)
        select p_business, x.transaction_id, x.payment_id, x.event_type, x.status, x.sold_local at time zone v_tz,
               x.gross_sales, x.discounts, x.service_charges, x.net_sales, x.gift_card_sales, x.tax, x.tip,
               x.partial_refunds, x.total_collected, x.fees, x.net_total, x.card_amount, x.cash_amount,
               x.gift_card_amount, x.other_tender_amount, x.source, x.channel, x.location, x.dining_option,
               x.refund_reason, x.customer_id, x.deposit_id, x.staff_id, v_batch
        from jsonb_to_recordset(p_rows) as x(
            transaction_id text, payment_id text, event_type text, status text, sold_local timestamp,
            gross_sales numeric, discounts numeric, service_charges numeric, net_sales numeric,
            gift_card_sales numeric, tax numeric, tip numeric, partial_refunds numeric, total_collected numeric,
            fees numeric, net_total numeric, card_amount numeric, cash_amount numeric, gift_card_amount numeric,
            other_tender_amount numeric, source text, channel text, location text, dining_option text,
            refund_reason text, customer_id text, deposit_id text, staff_id text)
        on conflict (business_id, transaction_id) do update set
            payment_id = excluded.payment_id, event_type = excluded.event_type, status = excluded.status,
            sold_at = excluded.sold_at, gross_sales = excluded.gross_sales, discounts = excluded.discounts,
            service_charges = excluded.service_charges, net_sales = excluded.net_sales,
            gift_card_sales = excluded.gift_card_sales, tax = excluded.tax, tip = excluded.tip,
            partial_refunds = excluded.partial_refunds, total_collected = excluded.total_collected,
            fees = excluded.fees, net_total = excluded.net_total, card_amount = excluded.card_amount,
            cash_amount = excluded.cash_amount, gift_card_amount = excluded.gift_card_amount,
            other_tender_amount = excluded.other_tender_amount, source = excluded.source,
            channel = excluded.channel, location = excluded.location, dining_option = excluded.dining_option,
            refund_reason = excluded.refund_reason, customer_id = excluded.customer_id,
            deposit_id = excluded.deposit_id, staff_id = excluded.staff_id, batch_id = excluded.batch_id;
        get diagnostics v_saved = row_count;

        -- Rows of the replaced upload that aren't in the new file
        delete from core.transactions where business_id = p_business and batch_id = any (v_old);
        get diagnostics v_removed = row_count;
        v_linked := core.link_refunds(p_business);
    else
        delete from core.line_items where business_id = p_business and batch_id = any (v_old);
        get diagnostics v_removed = row_count;

        -- Items whose transaction isn't loaded (yet) can't be stored: record them as rejected.
        insert into raw.rejected_rows (batch_id, row_number, reason, data)
        select v_batch, x.row_number,
               case when coalesce(trim(x.item_name), '') = '' then 'Missing item name'
                    else 'Transaction not loaded (upload that month''s transactions export first)' end,
               p_raw -> (x.row_number - 1)
        from jsonb_to_recordset(p_rows) as x(row_number integer, transaction_id text, item_name text)
        where coalesce(trim(x.item_name), '') = ''
           or not exists (select 1 from core.transactions t
                          where t.business_id = p_business and t.transaction_id = x.transaction_id);

        insert into core.line_items (
            business_id, transaction_id, sold_at, event_type, item_name, category, price_point, quantity,
            gross_sales, discounts, net_sales, tax, dining_option, batch_id)
        select p_business, x.transaction_id, x.sold_local at time zone v_tz, x.event_type, x.item_name, x.category,
               x.price_point, x.quantity, x.gross_sales, x.discounts, x.net_sales, x.tax, x.dining_option, v_batch
        from jsonb_to_recordset(p_rows) as x(
            transaction_id text, sold_local timestamp, event_type text, item_name text, category text,
            price_point text, quantity numeric, gross_sales numeric, discounts numeric, net_sales numeric,
            tax numeric, dining_option text)
        where coalesce(trim(x.item_name), '') <> ''
          and exists (select 1 from core.transactions t
                      where t.business_id = p_business and t.transaction_id = x.transaction_id);
        get diagnostics v_saved = row_count;
    end if;

    delete from raw.upload_batches where batch_id = any (v_old);
    update raw.upload_batches
    set rejected_count = (select count(*) from raw.rejected_rows r where r.batch_id = v_batch)
    where batch_id = v_batch;

    return jsonb_build_object(
        'batch_id', v_batch, 'saved', v_saved, 'removed', v_removed, 'replaced_uploads', cardinality(v_old),
        'linked_refunds', v_linked,
        'rejected', (select count(*) from raw.rejected_rows r where r.batch_id = v_batch));
end;
$$;


-- Replace a business's expense book with the given rows (the app edits the book as one table).
create or replace function core.replace_expenses(p_business uuid, p_rows jsonb)
returns integer
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_saved integer;
begin
    delete from core.expenses where business_id = p_business;
    insert into core.expenses (business_id, incurred_on, ends_on, frequency, category, vendor, description, amount,
                               status, document_path)
    select p_business, x.incurred_on, x.ends_on, x.frequency, x.category, x.vendor, x.description, x.amount,
           x.status, x.document_path
    from jsonb_to_recordset(p_rows) as x(incurred_on date, ends_on date, frequency text, category text, vendor text,
                                         description text, amount numeric, status text, document_path text);
    get diagnostics v_saved = row_count;
    return v_saved;
end;
$$;


-- Upload history for the Data quality card (raw itself stays unexposed); row-level security applies.
create view core.upload_history with (security_invoker = true) as
select b.batch_id, b.business_id, b.kind, b.file_name, b.period_start, b.period_end, b.row_count,
       b.rejected_count, b.uploaded_at,
       coalesce((select jsonb_object_agg(s.reason, s.n)
                 from (select r.reason, count(*) as n from raw.rejected_rows r
                       where r.batch_id = b.batch_id group by r.reason) s), '{}'::jsonb) as rejected_reasons
from raw.upload_batches b;


revoke execute on function core.ingest_upload(uuid, text, text, date, date, jsonb, jsonb, jsonb),
    core.replace_expenses(uuid, jsonb) from public, anon;
grant execute on function core.ingest_upload(uuid, text, text, date, date, jsonb, jsonb, jsonb),
    core.replace_expenses(uuid, jsonb) to authenticated, service_role;
revoke all on core.upload_history from anon;
grant select on core.upload_history to authenticated, service_role;
