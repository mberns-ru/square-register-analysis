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
    -- as Supabase defines it: an empty setting (after a request ends) means nobody
    select coalesce(nullif(current_setting('request.jwt.claim.sub', true), ''),
                    nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid
$$;

create function auth.role() returns text language sql stable as $$
    select nullif(coalesce(current_setting('request.jwt.claim.role', true),
                           current_setting('request.jwt.claims', true)::jsonb ->> 'role'), '')
$$;

grant execute on function auth.uid(), auth.role() to anon, authenticated, service_role;

-- Supabase Storage, as far as the receipts migration needs: buckets, objects (row-level security on, as in
-- Supabase) and the API roles' table privileges. File bytes live outside Postgres in Supabase; not modelled here.
create schema storage;
grant usage on schema storage to anon, authenticated, service_role;
create table storage.buckets (
    id                  text primary key,
    name                text not null,
    public              boolean not null default false,
    file_size_limit     bigint,
    allowed_mime_types  text[]
);
create table storage.objects (
    id          uuid primary key default gen_random_uuid(),
    bucket_id   text references storage.buckets (id),
    name        text not null,
    owner       uuid default auth.uid(),
    metadata    jsonb,
    created_at  timestamptz not null default now(),
    unique (bucket_id, name)
);
alter table storage.objects enable row level security;
grant select, insert, update, delete on storage.objects to authenticated;
grant select on storage.buckets to authenticated;
