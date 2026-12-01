-- =====================================================================================================
-- Roles and team management.
--
--   Per business (unchanged):  owner    everything, manages the team, renames/deletes the business
--                              manager  uploads sales data, edits expenses
--                              viewer   reads only (and logs their own analyst questions)
--   App-wide (new):            admin    reads every business and manages any team; doesn't edit sales data or
--                                       expenses. Granted only by another admin (or with the SQL editor).
--
-- Passwords stay with Supabase Auth. Every rule below is enforced in the database, so it holds for the app,
-- the API and anything else using the publishable key.
-- =====================================================================================================

-- 1. App-wide role on the profile. Users may still change their own name, but not their role.
alter table public.profiles
    add column app_role text not null default 'user' check (app_role in ('user', 'admin'));
revoke update on public.profiles from authenticated;
grant update (full_name) on public.profiles to authenticated;

create or replace function private.is_admin()
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (select 1 from public.profiles p where p.id = (select auth.uid()) and p.app_role = 'admin');
$$;
revoke execute on function private.is_admin() from public, anon;
grant execute on function private.is_admin() to authenticated, service_role;

-- 2. Admins read every business: membership checks without a role list (the "members read" policies) also
--    pass for admins. Checks with roles (writes) are unchanged, so admins don't edit sales data or expenses.
--    Policies refer to this function by OID, so replacing its body updates every policy at once.
create or replace function private.is_member(b uuid, roles text[] default null)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.business_members m
        where m.business_id = b
          and m.user_id = (select auth.uid())
          and (roles is null or m.role = any (roles))
    ) or (roles is null and private.is_admin());
$$;

-- Admins manage any team and see every profile.
create policy "admins add members"    on public.business_members for insert to authenticated
    with check (private.is_admin());
create policy "admins change roles"   on public.business_members for update to authenticated
    using (private.is_admin()) with check (private.is_admin());
create policy "admins remove members" on public.business_members for delete to authenticated
    using (private.is_admin());
create policy "admins read profiles"  on public.profiles for select to authenticated
    using (private.is_admin());

-- 3. A business always keeps at least one owner (removing or demoting the last owner is refused). Deleting the
--    business itself, or the owner's account, still works: those cascades are allowed through.
create or replace function private.keep_an_owner()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
    if old.role = 'owner'
       and (tg_op = 'DELETE' or new.role <> 'owner' or new.business_id <> old.business_id)
       and exists (select 1 from public.businesses b where b.business_id = old.business_id)
       and exists (select 1 from auth.users u where u.id = old.user_id)
       and not exists (select 1 from public.business_members m
                       where m.business_id = old.business_id and m.role = 'owner' and m.user_id <> old.user_id)
    then
        raise exception 'A business needs at least one owner. Make someone else an owner first.'
            using errcode = 'P0001';
    end if;
    return coalesce(new, old);
end;
$$;
create trigger business_members_keep_an_owner
    before update or delete on public.business_members
    for each row execute function private.keep_an_owner();

-- 4. Team functions for the app (exposed through core). They run as their owner so they can read emails in
--    auth.users, and check the caller's rights themselves first.
create or replace function core.team(p_business uuid)
returns table (user_id uuid, full_name text, email text, role text, joined_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
begin
    if not private.is_member(p_business) then
        raise exception 'Only members of this business can see its team.' using errcode = '42501';
    end if;
    return query
        select m.user_id, p.full_name, u.email::text, m.role, m.created_at
        from public.business_members m
        join auth.users u on u.id = m.user_id
        left join public.profiles p on p.id = m.user_id
        where m.business_id = p_business
        order by case m.role when 'owner' then 0 when 'manager' then 1 else 2 end, lower(coalesce(p.full_name, u.email));
end;
$$;

create or replace function core.add_member_by_email(p_business uuid, p_email text, p_role text)
returns uuid
language plpgsql volatile security definer set search_path = ''
as $$
declare
    v_user uuid;
begin
    if not (private.is_member(p_business, array['owner']) or private.is_admin()) then
        raise exception 'Only owners can add people to the team.' using errcode = '42501';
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

-- 5. Admin functions
create or replace function core.admin_users()
returns table (user_id uuid, email text, full_name text, app_role text, businesses bigint, created_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
begin
    if not private.is_admin() then
        raise exception 'Admins only.' using errcode = '42501';
    end if;
    return query
        select u.id, u.email::text, p.full_name, coalesce(p.app_role, 'user'),
               (select count(*) from public.business_members m where m.user_id = u.id), u.created_at
        from auth.users u left join public.profiles p on p.id = u.id
        order by u.created_at;
end;
$$;

create or replace function core.set_app_role(p_user uuid, p_role text)
returns void
language plpgsql volatile security definer set search_path = ''
as $$
begin
    if not private.is_admin() then
        raise exception 'Admins only.' using errcode = '42501';
    end if;
    if p_role not in ('user', 'admin') then
        raise exception 'App role must be user or admin.' using errcode = '22023';
    end if;
    if p_user = (select auth.uid()) then
        raise exception 'You can''t change your own app role.' using errcode = '42501';
    end if;
    update public.profiles set app_role = p_role where id = p_user;
    if not found then
        raise exception 'No such user.' using errcode = 'P0002';
    end if;
end;
$$;

revoke execute on function core.team(uuid), core.add_member_by_email(uuid, text, text), core.admin_users(),
    core.set_app_role(uuid, text), private.keep_an_owner() from public, anon;
grant execute on function core.team(uuid), core.add_member_by_email(uuid, text, text), core.admin_users(),
    core.set_app_role(uuid, text) to authenticated, service_role;
