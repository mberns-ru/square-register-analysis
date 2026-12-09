-- =====================================================================================================
-- Organisations, locations and per-person permissions.
--
--   Organisation  owns one or more locations (the existing "businesses"). Its people have an org role:
--                   owner   everything at every location; manages the organisation and its people
--                   admin   the same, except they can't delete locations or change org owners
--                   member  only what their location memberships give them
--   Location      everyone at a location reads its sales data and can upload sales data. Each membership keeps
--                 its role (owner / manager / viewer) plus a list of permissions for everything else:
--                   edit_expenses  add, change and delete expenses and receipts
--                   view_pnl       see expenses and profit & loss
--                   use_analyst    ask the AI analyst
--                   manage_team    add people to this location and change their access
--                 A role sets its preset when it is given (owner: everything, manager: all but manage_team,
--                 viewer: view_pnl + use_analyst); the switches can then be changed per person. Owners always
--                 have everything.
--
-- Owners always see and do everything. (Before this, viewers couldn't upload; now everyone can.)
-- Every existing business becomes a location in an organisation of its own, named after it, whose owners are
-- the business's owners. Who can do what at existing businesses doesn't change.
-- App admins keep their powers: read every location, manage any team or organisation, no data edits.
-- =====================================================================================================

-- 1. Tables ------------------------------------------------------------------------------------------
create table public.organisations (
    org_id      uuid primary key default gen_random_uuid(),
    name        text not null check (length(trim(name)) > 0),
    created_by  uuid references auth.users (id) on delete set null default auth.uid(),
    created_at  timestamptz not null default now()
);
create index on public.organisations (created_by);

create table public.org_members (
    org_id      uuid not null references public.organisations (org_id) on delete cascade,
    user_id     uuid not null references auth.users (id) on delete cascade,
    role        text not null default 'member' check (role in ('owner', 'admin', 'member')),
    created_at  timestamptz not null default now(),
    primary key (org_id, user_id)
);
create index on public.org_members (user_id);

-- An organisation can't be deleted while it still has locations.
alter table public.businesses add column org_id uuid references public.organisations (org_id) on delete restrict;

create or replace function private.role_preset(role text)
returns text[]
language sql immutable set search_path = ''
as $$
    select case role
        when 'owner'   then array['edit_expenses', 'manage_team', 'use_analyst', 'view_pnl']
        when 'manager' then array['edit_expenses', 'use_analyst', 'view_pnl']
        else                array['use_analyst', 'view_pnl']
    end;
$$;

alter table public.business_members add column permissions text[];
update public.business_members set permissions = private.role_preset(role);
alter table public.business_members
    alter column permissions set not null,
    add constraint business_members_permissions_known
        check (permissions <@ array['edit_expenses', 'view_pnl', 'use_analyst', 'manage_team']);

-- 2. Backfill: one organisation per existing business --------------------------------------------------
do $$
declare
    b record;
    o uuid;
begin
    for b in select business_id, name, created_by from public.businesses order by created_at loop
        insert into public.organisations (name, created_by) values (b.name, b.created_by) returning org_id into o;
        update public.businesses set org_id = o where business_id = b.business_id;
        insert into public.org_members (org_id, user_id, role, created_at)
            select o, m.user_id, case when m.role = 'owner' then 'owner' else 'member' end, m.created_at
            from public.business_members m where m.business_id = b.business_id;
    end loop;
end $$;
alter table public.businesses alter column org_id set not null;
create index on public.businesses (org_id);

-- 3. Who the caller is ---------------------------------------------------------------------------------
-- Organisations the caller belongs to (with one of `roles`, when given).
create or replace function private.my_orgs(roles text[] default null)
returns setof uuid
language sql stable security definer set search_path = ''
as $$
    select o.org_id from public.org_members o
    where o.user_id = (select auth.uid()) and (roles is null or o.role = any (roles));
$$;

-- Locations the caller runs through their organisation (org owner or admin).
create or replace function private.org_run_businesses()
returns setof uuid
language sql stable security definer set search_path = ''
as $$
    select b.business_id from public.businesses b
    join public.org_members o on o.org_id = b.org_id
    where o.user_id = (select auth.uid()) and o.role in ('owner', 'admin');
$$;

-- Org owners and admins count as owners of every location in their organisation. Policies refer to these by
-- OID, so every existing policy that uses them picks this up.
create or replace function private.is_member(b uuid, roles text[] default null)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.business_members m
        where m.business_id = b
          and m.user_id = (select auth.uid())
          and (roles is null or m.role = any (roles))
    ) or ((roles is null or 'owner' = any (roles)) and b in (select private.org_run_businesses()))
      or (roles is null and private.is_admin());
$$;

create or replace function private.my_businesses(roles text[] default null)
returns setof uuid
language sql stable security definer set search_path = ''
as $$
    select m.business_id from public.business_members m
    where m.user_id = (select auth.uid()) and (roles is null or m.role = any (roles))
    union
    select r from private.org_run_businesses() r where roles is null or 'owner' = any (roles)
    union
    select b.business_id from public.businesses b
    where roles is null and (select private.is_admin());
$$;

-- Locations where the caller has permission `perm` ('upload' is every member's). App admins read every location, so they get the
-- reading permissions (view_pnl, use_analyst) everywhere; managing teams is handled by their own policies.
create or replace function private.my_businesses_with(perm text)
returns setof uuid
language sql stable security definer set search_path = ''
as $$
    select m.business_id from public.business_members m
    where m.user_id = (select auth.uid()) and (m.role = 'owner' or perm = 'upload' or perm = any (m.permissions))
    union
    select r from private.org_run_businesses() r
    union
    select b.business_id from public.businesses b
    where perm in ('view_pnl', 'use_analyst') and (select private.is_admin());
$$;

-- Owners and admins of a location's organisation, or app admins: they manage everyone at that location.
create or replace function private.runs_business(b uuid)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select private.is_member(b, array['owner']) or private.is_admin();
$$;

revoke execute on function private.role_preset(text), private.my_orgs(text[]), private.org_run_businesses(),
    private.my_businesses_with(text), private.runs_business(uuid) from public, anon;
grant execute on function private.role_preset(text), private.my_orgs(text[]), private.org_run_businesses(),
    private.my_businesses_with(text), private.runs_business(uuid) to authenticated, service_role;

-- 4. Locations ------------------------------------------------------------------------------------------
-- A new location without an organisation gets one of its own (sign-up does this), with its creator as owner.
-- Adding a location to an existing organisation needs its owner or admin.
create or replace function private.place_location()
returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
    caller uuid := (select auth.uid());
begin
    if new.org_id is null then
        insert into public.organisations (name, created_by) values (new.name, new.created_by)
            returning org_id into new.org_id;  -- organisations_add_creator makes the creator its owner
    elsif caller is not null and not exists (
        select 1 from public.org_members o
        where o.org_id = new.org_id and o.user_id = caller and o.role in ('owner', 'admin')
    ) and not private.is_admin() then
        raise exception 'Only owners and admins of the organisation can add locations to it.' using errcode = '42501';
    end if;
    return new;
end;
$$;
create trigger businesses_place_location
    before insert on public.businesses
    for each row execute function private.place_location();

-- Locations move between organisations only through core.move_location().
revoke update on public.businesses from authenticated;
grant update (name, timezone) on public.businesses to authenticated;

-- Deleting a location: its owners or the organisation's owners (not org admins).
drop policy "owners delete business" on public.businesses;
create policy "owners delete business" on public.businesses for delete to authenticated
    using (exists (select 1 from public.business_members m
                   where m.business_id = businesses.business_id and m.user_id = (select auth.uid()) and m.role = 'owner')
           or org_id in (select private.my_orgs(array['owner'])));

-- 5. Location teams -------------------------------------------------------------------------------------
-- Role presets: a role that is given (or changed without new switches) brings its preset; owners always have
-- every permission.
create or replace function private.apply_role_preset()
returns trigger
language plpgsql set search_path = ''
as $$
begin
    if new.role = 'owner' or new.permissions is null
       or (tg_op = 'UPDATE' and new.role <> old.role and new.permissions is not distinct from old.permissions) then
        new.permissions := private.role_preset(new.role);
    end if;
    new.permissions := array(select distinct p from unnest(new.permissions) p order by p);
    return new;
end;
$$;
create trigger business_members_a_preset
    before insert or update on public.business_members
    for each row execute function private.apply_role_preset();

-- People with manage_team who don't run the location (aren't an owner of it or of its organisation) can't
-- touch owners or make owners, can't change their own access, and can only give permissions they have.
-- (Its name sorts after business_members_a_preset, so it sees the preset already applied.)
-- Changes made by other triggers and cascades (pg_trigger_depth() > 1) are left alone.
create or replace function private.guard_team()
returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
    caller uuid := (select auth.uid());
    b uuid := coalesce(new.business_id, old.business_id);
    mine text[];
begin
    if caller is null or pg_trigger_depth() > 1 or private.runs_business(b) then
        return coalesce(new, old);
    end if;
    select m.permissions into mine from public.business_members m where m.business_id = b and m.user_id = caller;
    if mine is null or not 'manage_team' = any (mine) then
        raise exception 'You don''t manage this team.' using errcode = '42501';
    end if;
    if tg_op <> 'INSERT' and old.role = 'owner' then
        raise exception 'Only owners can change or remove an owner.' using errcode = '42501';
    end if;
    if tg_op <> 'DELETE' and new.role = 'owner' then
        raise exception 'Only owners can make someone an owner.' using errcode = '42501';
    end if;
    if coalesce(new.user_id, old.user_id) = caller then
        raise exception 'You can''t change your own access. Ask an owner.' using errcode = '42501';
    end if;
    -- a role's preset is trimmed to what they have; asking for more than that is refused
    if tg_op <> 'DELETE' and new.permissions = private.role_preset(new.role) then
        new.permissions := array(select p from unnest(new.permissions) p where p = any (mine) order by p);
    end if;
    if tg_op <> 'DELETE' and not new.permissions <@ mine then
        raise exception 'You can only give permissions you have yourself.' using errcode = '42501';
    end if;
    return coalesce(new, old);
end;
$$;
create trigger business_members_b_guard
    before insert or update or delete on public.business_members
    for each row execute function private.guard_team();

-- Everyone at a location belongs to its organisation (as a member, unless they already have an org role).
create or replace function private.join_org()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
    insert into public.org_members (org_id, user_id)
    select b.org_id, new.user_id from public.businesses b where b.business_id = new.business_id
    on conflict do nothing;
    return new;
end;
$$;
create trigger business_members_join_org
    after insert on public.business_members
    for each row execute function private.join_org();

drop policy "owners add members" on public.business_members;
drop policy "owners change roles" on public.business_members;
drop policy "owners remove members" on public.business_members;
create policy "team managers add members" on public.business_members for insert to authenticated
    with check (business_id in (select private.my_businesses_with('manage_team')));
create policy "team managers change access" on public.business_members for update to authenticated
    using (business_id in (select private.my_businesses_with('manage_team')))
    with check (business_id in (select private.my_businesses_with('manage_team')));
create policy "team managers remove members" on public.business_members for delete to authenticated
    using (business_id in (select private.my_businesses_with('manage_team')));

-- 6. Organisation people ------------------------------------------------------------------------------
-- Org admins can't add, change or remove org owners, or make anyone an owner; nobody changes their own org
-- role; an organisation keeps at least one owner (unless it, or the account, is being deleted).
create or replace function private.guard_org()
returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
    caller uuid := (select auth.uid());
    o uuid := coalesce(new.org_id, old.org_id);
begin
    if caller is not null and pg_trigger_depth() = 1 and not private.is_admin() then
        if tg_op = 'UPDATE' and new.user_id = caller then
            raise exception 'You can''t change your own organisation role.' using errcode = '42501';
        end if;
        if not o in (select private.my_orgs(array['owner']))
           and ((tg_op <> 'INSERT' and old.role = 'owner') or (tg_op <> 'DELETE' and new.role = 'owner')) then
            raise exception 'Only organisation owners can add, change or remove owners.' using errcode = '42501';
        end if;
    end if;
    if tg_op <> 'INSERT' and old.role = 'owner'
       and (tg_op = 'DELETE' or new.role <> 'owner')
       and exists (select 1 from public.organisations g where g.org_id = old.org_id)
       and exists (select 1 from auth.users u where u.id = old.user_id)
       and not exists (select 1 from public.org_members m
                       where m.org_id = old.org_id and m.role = 'owner' and m.user_id <> old.user_id) then
        raise exception 'An organisation needs at least one owner. Make someone else an owner first.'
            using errcode = 'P0001';
    end if;
    return coalesce(new, old);
end;
$$;
create trigger org_members_guard
    before insert or update or delete on public.org_members
    for each row execute function private.guard_org();

-- Leaving the organisation means leaving all of its locations.
create or replace function private.leave_org_locations()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
    delete from public.business_members m
    using public.businesses b
    where b.business_id = m.business_id and b.org_id = old.org_id and m.user_id = old.user_id;
    return old;
end;
$$;
create trigger org_members_leave_locations
    after delete on public.org_members
    for each row execute function private.leave_org_locations();

-- Whoever creates an organisation owns it.
create or replace function private.add_org_creator()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
    if new.created_by is not null then
        insert into public.org_members (org_id, user_id, role) values (new.org_id, new.created_by, 'owner')
        on conflict do nothing;
    end if;
    return new;
end;
$$;
create trigger organisations_add_creator
    after insert on public.organisations
    for each row execute function private.add_org_creator();

alter table public.organisations enable row level security;
alter table public.org_members   enable row level security;

create policy "members read organisation" on public.organisations for select to authenticated
    using (org_id in (select private.my_orgs()) or (select private.is_admin()));
create policy "anyone signed in creates an organisation" on public.organisations for insert to authenticated
    with check (created_by = (select auth.uid()));
create policy "org managers rename" on public.organisations for update to authenticated
    using (org_id in (select private.my_orgs(array['owner', 'admin'])))
    with check (org_id in (select private.my_orgs(array['owner', 'admin'])));
create policy "org owners delete" on public.organisations for delete to authenticated
    using (org_id in (select private.my_orgs(array['owner'])));

create policy "see yourself and, as a manager, everyone" on public.org_members for select to authenticated
    using (user_id = (select auth.uid()) or org_id in (select private.my_orgs(array['owner', 'admin']))
           or (select private.is_admin()));
create policy "org managers add people" on public.org_members for insert to authenticated
    with check (org_id in (select private.my_orgs(array['owner', 'admin'])) or (select private.is_admin()));
create policy "org managers change roles" on public.org_members for update to authenticated
    using (org_id in (select private.my_orgs(array['owner', 'admin'])) or (select private.is_admin()))
    with check (org_id in (select private.my_orgs(array['owner', 'admin'])) or (select private.is_admin()));
create policy "org managers remove people, anyone leaves" on public.org_members for delete to authenticated
    using (org_id in (select private.my_orgs(array['owner', 'admin'])) or user_id = (select auth.uid())
           or (select private.is_admin()));

revoke all on public.organisations, public.org_members from anon, authenticated;
grant select, insert, delete on public.organisations to authenticated;
grant update (name) on public.organisations to authenticated;
grant select, insert, delete on public.org_members to authenticated;
grant update (role) on public.org_members to authenticated;

-- 7. Data policies follow permissions --------------------------------------------------------------------
do $$
declare
    t text;
    uploaders constant text := 'business_id in (select private.my_businesses_with(''upload''))';
    batch_uploaders constant text := 'batch_id in (select u.batch_id from raw.upload_batches u where u.business_id in '
                                     '(select private.my_businesses_with(''upload'')))';
    pnl_readers constant text := 'business_id in (select private.my_businesses_with(''view_pnl''))';
    expense_editors constant text := 'business_id in (select private.my_businesses_with(''edit_expenses''))';
begin
    foreach t in array array['raw.upload_batches', 'core.customers', 'core.deposits', 'core.staff',
                             'core.registers', 'core.transactions', 'core.line_items'] loop
        execute format('drop policy "editors insert" on %s', t);
        execute format('create policy "editors insert" on %s for insert to authenticated with check (%s)', t, uploaders);
        execute format('drop policy "editors update" on %s', t);
        execute format('create policy "editors update" on %s for update to authenticated using (%s) with check (%s)',
                       t, uploaders, uploaders);
        execute format('drop policy "editors delete" on %s', t);
        execute format('create policy "editors delete" on %s for delete to authenticated using (%s)', t, uploaders);
    end loop;
    foreach t in array array['raw.transaction_rows', 'raw.item_rows', 'raw.rejected_rows'] loop
        execute format('drop policy "editors insert" on %s', t);
        execute format('create policy "editors insert" on %s for insert to authenticated with check (%s)',
                       t, batch_uploaders);
        execute format('drop policy "editors update" on %s', t);
        execute format('create policy "editors update" on %s for update to authenticated using (%s) with check (%s)',
                       t, batch_uploaders, batch_uploaders);
        execute format('drop policy "editors delete" on %s', t);
        execute format('create policy "editors delete" on %s for delete to authenticated using (%s)',
                       t, batch_uploaders);
    end loop;

    execute format('drop policy "members read" on core.expenses');
    execute format('create policy "members read" on core.expenses for select to authenticated using (%s)', pnl_readers);
    execute format('drop policy "editors insert" on core.expenses');
    execute format('create policy "editors insert" on core.expenses for insert to authenticated with check (%s)',
                   expense_editors);
    execute format('drop policy "editors update" on core.expenses');
    execute format('create policy "editors update" on core.expenses for update to authenticated using (%s) with check (%s)',
                   expense_editors, expense_editors);
    execute format('drop policy "editors delete" on core.expenses');
    execute format('create policy "editors delete" on core.expenses for delete to authenticated using (%s)',
                   expense_editors);
end $$;

drop policy "members log questions" on core.analyst_questions;
create policy "members log questions" on core.analyst_questions for insert to authenticated
    with check (business_id in (select private.my_businesses_with('use_analyst')) and asked_by = (select auth.uid()));

drop policy "receipts: members view" on storage.objects;
drop policy "receipts: editors add" on storage.objects;
drop policy "receipts: editors replace" on storage.objects;
drop policy "receipts: editors delete" on storage.objects;
create policy "receipts: members view" on storage.objects for select to authenticated
    using (bucket_id = 'receipts'
           and private.receipt_business(name) in (select private.my_businesses_with('view_pnl')));
create policy "receipts: editors add" on storage.objects for insert to authenticated
    with check (bucket_id = 'receipts'
                and private.receipt_business(name) in (select private.my_businesses_with('edit_expenses')));
create policy "receipts: editors replace" on storage.objects for update to authenticated
    using (bucket_id = 'receipts'
           and private.receipt_business(name) in (select private.my_businesses_with('edit_expenses')))
    with check (bucket_id = 'receipts'
                and private.receipt_business(name) in (select private.my_businesses_with('edit_expenses')));
create policy "receipts: editors delete" on storage.objects for delete to authenticated
    using (bucket_id = 'receipts'
           and private.receipt_business(name) in (select private.my_businesses_with('edit_expenses')));

-- 8. Functions for the app (exposed through core) ----------------------------------------------------
-- The team of a location, now with each person's permissions.
drop function core.team(uuid);
create function core.team(p_business uuid)
returns table (user_id uuid, full_name text, email text, role text, permissions text[], joined_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
begin
    if not private.is_member(p_business) then
        raise exception 'Only members of this business can see its team.' using errcode = '42501';
    end if;
    return query
        select m.user_id, p.full_name, u.email::text, m.role, m.permissions, m.created_at
        from public.business_members m
        join auth.users u on u.id = m.user_id
        left join public.profiles p on p.id = m.user_id
        where m.business_id = p_business
        order by case m.role when 'owner' then 0 when 'manager' then 1 else 2 end, lower(coalesce(p.full_name, u.email));
end;
$$;

-- Adding by email: anyone who manages the team (the guard trigger limits what non-owners may give).
create or replace function core.add_member_by_email(p_business uuid, p_email text, p_role text)
returns uuid
language plpgsql volatile security definer set search_path = ''
as $$
declare
    v_user uuid;
begin
    if not (p_business in (select private.my_businesses_with('manage_team')) or private.is_admin()) then
        raise exception 'Only people who manage the team can add people to it.' using errcode = '42501';
    end if;
    if p_role not in ('owner', 'manager', 'viewer') then
        raise exception 'Role must be owner, manager or viewer.' using errcode = '22023';
    end if;
    select id into v_user from auth.users where lower(email) = lower(trim(p_email));
    if v_user is null then
        raise exception 'No account uses that email yet. Ask them to sign up first.' using errcode = 'P0002';
    end if;
    if exists (select 1 from public.business_members where business_id = p_business and user_id = v_user) then
        raise exception 'That person is already on the team.' using errcode = '23505';
    end if;
    insert into public.business_members (business_id, user_id, role) values (p_business, v_user, p_role);
    return v_user;
end;
$$;

-- What the caller may do at each location they can read: their role there and effective permissions.
create or replace function core.my_access()
returns table (business_id uuid, business_name text, org_id uuid, org_name text, org_role text,
               role text, permissions text[])
language sql stable security definer set search_path = ''
as $$
    with me as (select (select auth.uid()) as uid, private.is_admin() as admin)
    select b.business_id, b.name, g.org_id, g.name, o.role,
           case when m.role is not null then m.role
                when o.role in ('owner', 'admin') then 'owner' end,
           case when m.role = 'owner' or o.role in ('owner', 'admin') then private.role_preset('owner')
                when m.role is not null then m.permissions
                when me.admin then array['use_analyst', 'view_pnl'] end
    from public.businesses b
    cross join me
    join public.organisations g on g.org_id = b.org_id
    left join public.org_members o on o.org_id = b.org_id and o.user_id = me.uid
    left join public.business_members m on m.business_id = b.business_id and m.user_id = me.uid
    where m.user_id is not null or o.role in ('owner', 'admin') or me.admin
    order by g.name, b.name;
$$;

-- The organisations the caller belongs to.
create or replace function core.my_organisations()
returns table (org_id uuid, name text, my_role text, locations bigint)
language sql stable security definer set search_path = ''
as $$
    select g.org_id, g.name, o.role, (select count(*) from public.businesses b where b.org_id = g.org_id)
    from public.org_members o join public.organisations g on g.org_id = o.org_id
    where o.user_id = (select auth.uid())
    order by g.name;
$$;

create or replace function private.require_org_manager(p_org uuid)
returns void
language plpgsql stable security definer set search_path = ''
as $$
begin
    if not (p_org in (select private.my_orgs(array['owner', 'admin'])) or private.is_admin()) then
        raise exception 'Only owners and admins of the organisation can do that.' using errcode = '42501';
    end if;
end;
$$;

-- Everyone in an organisation, with their access at each of its locations.
create or replace function core.org_people(p_org uuid)
returns table (user_id uuid, email text, full_name text, org_role text, locations jsonb, joined_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
begin
    perform private.require_org_manager(p_org);
    return query
        select o.user_id, u.email::text, p.full_name, o.role,
               coalesce((select jsonb_agg(jsonb_build_object('business_id', b.business_id, 'name', b.name,
                                                             'role', m.role, 'permissions', m.permissions)
                                          order by b.name)
                         from public.business_members m join public.businesses b on b.business_id = m.business_id
                         where m.user_id = o.user_id and b.org_id = p_org), '[]'::jsonb),
               o.created_at
        from public.org_members o
        join auth.users u on u.id = o.user_id
        left join public.profiles p on p.id = o.user_id
        where o.org_id = p_org
        order by case o.role when 'owner' then 0 when 'admin' then 1 else 2 end, lower(coalesce(p.full_name, u.email));
end;
$$;

-- Add an existing account to the organisation by email (the API creates new accounts first, then calls this).
create or replace function core.org_add_member(p_org uuid, p_email text, p_role text default 'member')
returns uuid
language plpgsql volatile security definer set search_path = ''
as $$
declare
    v_user uuid;
begin
    perform private.require_org_manager(p_org);
    if p_role not in ('owner', 'admin', 'member') then
        raise exception 'Organisation role must be owner, admin or member.' using errcode = '22023';
    end if;
    select id into v_user from auth.users where lower(email) = lower(trim(p_email));
    if v_user is null then
        raise exception 'No account uses that email yet.' using errcode = 'P0002';
    end if;
    if exists (select 1 from public.org_members where org_id = p_org and user_id = v_user) then
        raise exception 'That person is already in the organisation.' using errcode = '23505';
    end if;
    insert into public.org_members (org_id, user_id, role) values (p_org, v_user, p_role);
    return v_user;
end;
$$;

-- Move a location to another organisation: the caller must own both (or be an app admin).
create or replace function core.move_location(p_business uuid, p_org uuid)
returns void
language plpgsql volatile security definer set search_path = ''
as $$
declare
    v_from uuid;
begin
    select org_id into v_from from public.businesses where business_id = p_business;
    if v_from is null then
        raise exception 'No such location.' using errcode = 'P0002';
    end if;
    if not private.is_admin() and not (v_from in (select private.my_orgs(array['owner']))
                                       and p_org in (select private.my_orgs(array['owner']))) then
        raise exception 'Only an owner of both organisations can move a location.' using errcode = '42501';
    end if;
    if not exists (select 1 from public.organisations where org_id = p_org) then
        raise exception 'No such organisation.' using errcode = 'P0002';
    end if;
    update public.businesses set org_id = p_org where business_id = p_business;
    insert into public.org_members (org_id, user_id)
        select p_org, m.user_id from public.business_members m where m.business_id = p_business
    on conflict do nothing;
end;
$$;

revoke execute on function core.team(uuid), core.add_member_by_email(uuid, text, text), core.my_access(),
    core.my_organisations(), core.org_people(uuid), core.org_add_member(uuid, text, text),
    core.move_location(uuid, uuid), private.require_org_manager(uuid), private.apply_role_preset(),
    private.guard_team(), private.join_org(), private.guard_org(), private.leave_org_locations(),
    private.add_org_creator(), private.place_location() from public, anon;
grant execute on function core.team(uuid), core.add_member_by_email(uuid, text, text), core.my_access(),
    core.my_organisations(), core.org_people(uuid), core.org_add_member(uuid, text, text),
    core.move_location(uuid, uuid), private.require_org_manager(uuid) to authenticated, service_role;
