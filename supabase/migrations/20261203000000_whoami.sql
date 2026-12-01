-- =====================================================================================================
-- core.whoami(): who the request's access token belongs to. The API uses it to identify callers without
-- holding the JWT secret: PostgREST verifies the token's signature and expiry before the function runs, so a
-- forged or expired token never gets an answer. Only the caller's own row is returned.
-- =====================================================================================================

create or replace function core.whoami()
returns table (user_id uuid, email text, full_name text, app_role text)
language sql stable security definer set search_path = ''
as $$
    select u.id, u.email::text, p.full_name, coalesce(p.app_role, 'user')
    from auth.users u left join public.profiles p on p.id = u.id
    where u.id = (select auth.uid());
$$;

revoke execute on function core.whoami() from public, anon;
grant execute on function core.whoami() to authenticated, service_role;
