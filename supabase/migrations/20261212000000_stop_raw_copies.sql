-- Stop storing a raw copy of every uploaded row.
--
-- core.ingest_upload() saved each row twice: as received (JSON, in raw.transaction_rows / raw.item_rows) and
-- cleaned (core.transactions / core.line_items). Nothing reads the raw copy, and it was most of the database's
-- size. The function below is the one from 20261201000000_save_uploads.sql without those two inserts; everything
-- else is unchanged: row counts per upload, replacing an earlier upload of the same period, and rejected rows
-- (raw.rejected_rows keeps the rejected rows as received, so the Data page can still say what was skipped and why).
--
-- The raw row tables stay, empty, so their policies and grants are untouched. TRUNCATE hands their disk space
-- back straight away (unlike DELETE, no VACUUM FULL needed afterwards).

create or replace function core.ingest_upload(
    p_business      uuid,
    p_kind          text,
    p_file_name     text,
    p_period_start  date,
    p_period_end    date,
    p_raw           jsonb,   -- [{column: value, ...}] every row as received, in file order (counted, and
                             -- kept only for item rows rejected here; not stored)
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

truncate table raw.transaction_rows, raw.item_rows;
