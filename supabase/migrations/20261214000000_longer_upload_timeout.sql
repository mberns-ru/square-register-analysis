-- Longer time limit for signed-in users' queries: 90 seconds instead of 30.
--
-- Saving an export (core.ingest_upload) is one statement, so the whole file saves or none of it does. It normally
-- takes a second or two, but when the database is busy a month of item sales took 15-34 s and was cancelled at 30 s
-- ("The read operation timed out" on the Data page). A limit set on the function itself doesn't help: Postgres
-- starts the clock with the caller's limit before the function runs. Supabase's gateway ends requests at about
-- 100 s, so 90 s is about as long as a request can usefully run; the app waits 95 s (models/db.py).

alter role authenticated set statement_timeout = '90s';

-- PostgREST (the API in front of the database) reads role settings when it loads its config: reload it now.
notify pgrst, 'reload config';
