-- Longer time limit for signed-in users' queries.
--
-- Supabase stops any query run as the `authenticated` role after 8 seconds. Loading a business with a lot of
-- data through the API can take longer than that, so the load fails part way. Allow up to 30 seconds instead.
-- Signed-out (`anon`) queries keep Supabase's default; the app loads no data without a sign-in.

alter role authenticated set statement_timeout = '30s';

-- PostgREST (the API in front of the database) reads role settings when it loads its config: reload it now.
notify pgrst, 'reload config';
