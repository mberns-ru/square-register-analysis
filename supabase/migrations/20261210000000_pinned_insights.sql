-- =====================================================================================================
-- Pinned insights: a chart or table from the AI Analyst, pinned to the Dashboard or another page of a location.
--
-- Pins belong to the location and are shared with everyone who can see it, like the Dashboard they appear on.
--   read    anyone who can read the location (members, its organisation's owners/admins, app admins)
--   add     people at the location with the use_analyst switch (owners always), as themselves; an app admin's
--           read-only view of a business doesn't pin (pins are a change the whole team sees)
--   remove  whoever pinned it, and people who manage the location's team
-- The answer's text, bars and tables are stored as they were shown (small: a few rows each), so a pin shows the
-- same numbers until it is removed, even after newer uploads.
-- =====================================================================================================

create table core.pinned_insights (
    pin_id       uuid primary key default gen_random_uuid(),
    business_id  uuid not null references public.businesses (business_id) on delete cascade,
    page         text not null check (page in ('Overview', 'Items', 'Refunds', 'Seasonality', 'Forecast',
                                                'Expenses', 'Reports')),
    question     text not null check (length(question) between 1 and 1000),
    answer_text  text not null default '' check (length(answer_text) <= 20000),
    bars         jsonb not null default '[]'::jsonb check (jsonb_typeof(bars) = 'array'),
    tables       jsonb not null default '[]'::jsonb check (jsonb_typeof(tables) = 'array'
                                                           and pg_column_size(tables) < 512000),
    created_by   uuid references auth.users (id) on delete set null default auth.uid(),
    created_at   timestamptz not null default now()
);
create index on core.pinned_insights (business_id, page, created_at desc);
create index on core.pinned_insights (created_by);

alter table core.pinned_insights enable row level security;

create policy "members read pins" on core.pinned_insights for select to authenticated
    using (business_id in (select private.my_businesses()));
create policy "analyst users pin" on core.pinned_insights for insert to authenticated
    with check (business_id in (select private.my_businesses_with('use_analyst'))
                and business_id in (select private.my_businesses(array['owner', 'manager', 'viewer']))
                and created_by = (select auth.uid()));
create policy "pinner or team managers unpin" on core.pinned_insights for delete to authenticated
    using (business_id in (select private.my_businesses())
           and (created_by = (select auth.uid())
                or business_id in (select private.my_businesses_with('manage_team'))));

revoke all on core.pinned_insights from anon, authenticated;
grant select, insert, delete on core.pinned_insights to authenticated;
