# Deploying

This branch changes the database, the app's entry point and adds an API. Do these in order. Nothing here happens
automatically: each step is done by someone with access to that service.

## 1. Supabase (database)

1. In **SQL Editor**, run each new migration in [`supabase/migrations`](supabase/migrations), in filename order
   (the three from October are already applied on the project):
   - `20261201000000_save_uploads.sql`: saving uploads and expenses
   - `20261202000000_roles_and_team.sql`: app admin role, team management, last-owner protection
   - `20261203000000_whoami.sql`: how the API identifies a caller
   - `20261204000000_receipts.sql`: the private `receipts` storage bucket and its access rules
   - `20261208000000_faster_reads.sql`: row-level security checked once per query instead of once per row
   - `20261209000000_organisations.sql`: organisations with locations, per-person permissions; every existing
     business becomes a location in its own organisation, and everyone at a location can now upload sales data
   - `20261210000000_pinned_insights.sql`: charts and tables pinned from the AI Analyst, saved per location
   - `20261211000000_longer_query_timeout.sql`: signed-in users' queries may run 30 s (Supabase's default is 8 s)
   - `20261212000000_stop_raw_copies.sql`: uploads store only the cleaned rows (and rejected rows), no raw copy
   - `20261213000000_items_stored_once.sql`: overlapping item exports no longer store a sale's items twice
2. **Project Settings → Data API → Exposed schemas** must include `public`, `core` and `analytics` (not `raw`).
3. **Advisors → Security Advisor** should show no new issues.
4. Make the first app admin: `update public.profiles set app_role = 'admin' where id = '<user id>';`
   (find the id under **Authentication → Users**). That admin can promote others on the Settings page.
5. If sign-up emails fail for people outside your Supabase team, see *Email delivery* in the README.

The Streamlit app starts saving to these tables as soon as it runs this branch with Supabase keys, so do step 1
before step 2.

## 2. The Streamlit app (Streamlit Community Cloud)

1. Merge the pull request into `main`.
2. **App settings → General → Main file path**: change `app.py` to `frontend/app.py`.
3. **App settings → Secrets** (same names as before; all optional except the Supabase pair):
   ```toml
   SUPABASE_URL = "https://YOUR-PROJECT-REF.supabase.co"
   SUPABASE_ANON_KEY = "sb_publishable_..."
   ANTHROPIC_API_KEY = "sk-ant-..."   # Claude for the analyst and receipts
   OPENAI_API_KEY = "sk-..."          # OpenAI models in the analyst's model picker
   SUPABASE_SERVICE_ROLE_KEY = "sb_secret_..."  # lets organisation owners create accounts (see below)
   # API_URL = "https://your-api.onrender.com"   # only to make the app work through the API (step 3)
   ```
4. Open the app, sign in, upload one month and check Overview and Data → Data quality.

**About `SUPABASE_SERVICE_ROLE_KEY`** (Supabase → Project Settings → API keys → secret key). It is optional:
without it, owners add people who already have an account, by email. With it, organisation owners and admins can
create an account for someone (email + temporary password). The key bypasses row-level security, so the app uses it
in one place only, [`models/auth_admin.py`](models/auth_admin.py), which can do nothing but create a user, and only
after the database has confirmed the caller is an owner or admin of the organisation. Keep it in server-side
secrets only (Streamlit Secrets, the API host's environment), never in `SUPABASE_ANON_KEY` (the app refuses it
there) or anything a browser loads. When the app runs through the API, set it on the API instead.

## 3. The API (optional; needed for other clients or to run the app through it)

The [`Dockerfile`](Dockerfile) builds it; [`render.yaml`](render.yaml) describes it for [Render](https://render.com):

1. Render → **New → Blueprint** → this repository (branch `main`).
2. Enter the secrets it asks for (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, optional AI keys and
   `SUPABASE_SERVICE_ROLE_KEY`).
3. Set `CORS_ORIGINS` to every browser origin that will call it (the Streamlit app's address is preset).
4. Check `https://<service>.onrender.com/health` and `/docs`.
5. To route the Streamlit app through it, add `API_URL` to the app's Secrets (step 2.3).

Any other host that runs a container works too: it only needs the environment variables and to route its
`PORT` to the container.

## 4. Before merging

- Have the team read the changes to [`docs/legal/privacy.md`](docs/legal/privacy.md) and
  [`docs/legal/terms.md`](docs/legal/terms.md): uploads, expenses, questions and receipts are now stored, app
  admins can see every business, and questions may go to OpenAI.
- Check the OpenAI model name in `LLM_CHOICES` (`config.py`) against your OpenAI account.
- The **tests** workflow must pass on the pull request.

## Rolling back

Point Streamlit Cloud's main file path back at `app.py` on the previous `main` commit. The new migrations only add
tables, columns, functions and policies, so the previous app keeps working with them in place.
