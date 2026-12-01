-- Minimal stand-in for what a Supabase project provides before our migrations run, so they can be applied and
-- tested on plain PostgreSQL. Mirrors Supabase's behavior, not its full schema:
--   * the API roles: anon (signed out), authenticated (signed in), service_role (server jobs)
--   * auth.users with raw_user_meta_data (the sign-up form's fields)
--   * auth.uid() / auth.role() reading the request's JWT claims, as PostgREST sets them per request
-- Tests act as a user with:  set local role authenticated;
--                            select set_config('request.jwt.claims', '{"sub": "<uuid>", "role": "authenticated"}', true);

create role anon nologin noinherit;
create role authenticated nologin noinherit;
create role service_role nologin noinherit bypassrls;

create schema auth;
grant usage on schema auth to anon, authenticated, service_role;

create table auth.users (
    id                  uuid primary key default gen_random_uuid(),
    email               text unique,
    raw_user_meta_data  jsonb not null default '{}'::jsonb,
    created_at          timestamptz not null default now()
);

create function auth.uid() returns uuid language sql stable as $$
    select nullif(coalesce(current_setting('request.jwt.claim.sub', true),
                           current_setting('request.jwt.claims', true)::jsonb ->> 'sub'), '')::uuid
$$;

create function auth.role() returns text language sql stable as $$
    select nullif(coalesce(current_setting('request.jwt.claim.role', true),
                           current_setting('request.jwt.claims', true)::jsonb ->> 'role'), '')
$$;

grant execute on function auth.uid(), auth.role() to anon, authenticated, service_role;
