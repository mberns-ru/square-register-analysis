"""The API end to end: FastAPI's TestClient -> endpoints -> services -> PostgREST -> PostgreSQL.

Sign-in uses the fake auth backend, which issues real JWTs signed for the local PostgREST; every data request is
verified and filtered by the database exactly as with Supabase. Numbers are checked against the same services run
on the original CSVs, so the API is shown to report what the app reports."""

from __future__ import annotations

import sys
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from endpoints import deps
from services import overview, reports
from services.ingestion import make_ctx
from tests.conftest import LAST_90
from tests.db.conftest import make_jwt, new_user
from tests.db.test_app_db import HybridClient, register
from tests.fake_supabase import FakeAuth, FakeBackend


class TokenAuth(FakeAuth):
    """Fake sign-in that hands out tokens the local PostgREST accepts (like Supabase Auth)."""

    def _session(self):
        return SimpleNamespace(access_token=make_jwt(self.user["id"]), refresh_token=f"refresh-{self.user['id']}",
                               expires_in=3600)

    def sign_in_with_password(self, creds):
        res = super().sign_in_with_password(creds)
        return SimpleNamespace(user=res.user, session=self._session())

    def refresh_session(self, token):
        uid = token.removeprefix("refresh-")
        self.user = next(u for u in self.b.users.values() if u["id"] == uid)
        return SimpleNamespace(session=self._session())


@pytest.fixture
def api(monkeypatch, postgrest_url):
    backend = FakeBackend()

    def public():
        c = HybridClient(backend, postgrest_url)
        c.auth = TokenAuth(backend)
        return c
    monkeypatch.setenv("SUPABASE_URL", "https://fake.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_fake")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from tests.fake_supabase import FakeStorage
    storage = FakeStorage()
    monkeypatch.setattr(sys.modules[__name__], "STORAGE", storage)
    monkeypatch.setattr(deps, "make_user_client", lambda token: _token_client(postgrest_url, token))
    monkeypatch.setattr(deps, "make_public_client", public)
    return SimpleNamespace(client=TestClient(main.create_app()), backend=backend, url=postgrest_url, storage=storage)


STORAGE = None  # the FakeStorage of the running test (set by the `api` fixture)


def _token_client(url, token):
    from postgrest import SyncPostgrestClient
    client = SyncPostgrestClient(url, headers={"Authorization": f"Bearer {token}"})
    if STORAGE is not None:
        client.storage = STORAGE
    return client


def bearer(uid):
    return {"Authorization": f"Bearer {make_jwt(uid)}"}


@pytest.fixture
def people(committed, saved):
    """The round-trip business (all 24 months saved) with a manager, a viewer, an admin and an outsider."""
    bid, tag = saved["business_id"], uuid.uuid4().hex[:8]
    p = {"owner": saved["owner"], "bid": bid}
    for role in ("manager", "viewer"):
        uid = new_user(committed, role.title(), None, email=f"{role}-{tag}@example.com")
        committed.execute("insert into public.business_members values (%s, %s, %s)", (bid, uid, role))
        p[role] = uid
    p["admin"] = new_user(committed, "Ada", None, email=f"admin-{tag}@example.com")
    committed.execute("update public.profiles set app_role = 'admin' where id = %s", (p["admin"],))
    p["outsider"] = new_user(committed, "Out", f"Outside Cafe {tag}", email=f"out-{tag}@example.com")
    p["tag"] = tag
    return p


# Signing in ----------------------------------------------------------------------------------------
def test_sign_in_then_use_the_token(api, people):
    register(api.backend, people["owner"], "roundtrip@example.com", "Robin Park")
    r = api.client.post("/api/auth/signin", json={"email": "roundtrip@example.com", "password": "correct-horse"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account"]["businesses"][0]["role"] == "owner" and body["tokens"]["token_type"] == "bearer"
    me = api.client.get("/api/me", headers={"Authorization": f"Bearer {body['tokens']['access_token']}"})
    assert me.status_code == 200 and me.json()["email"] == "roundtrip@example.com"
    refreshed = api.client.post("/api/auth/refresh", json={"refresh_token": body["tokens"]["refresh_token"]})
    assert refreshed.status_code == 200 and refreshed.json()["access_token"]


def test_bad_credentials_and_bad_input(api, people):
    register(api.backend, people["owner"], "roundtrip@example.com")
    assert api.client.post("/api/auth/signin", json={"email": "roundtrip@example.com", "password": "nope"}).status_code == 401
    r = api.client.post("/api/auth/signup", json={"email": "x@example.com", "password": "short", "confirm": "short",
                                                  "full_name": "X", "business_name": "Y"})
    assert r.status_code == 400 and "at least 8" in r.json()["detail"]


@pytest.mark.parametrize("token", ["forged", make_jwt(None), make_jwt(str(uuid.uuid4()), ttl=-60),
                                   make_jwt(str(uuid.uuid4()), secret="someone-elses-secret-0123456789abcdef")])
def test_unusable_tokens_are_401(api, token):
    r = api.client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text


# Access --------------------------------------------------------------------------------------------
def test_businesses_the_caller_cant_see_are_404(api, people):
    for bid in (people["bid"], str(uuid.uuid4())):  # someone else's, and one that doesn't exist: same answer
        r = api.client.get(f"/api/businesses/{bid}/overview", headers=bearer(people["outsider"]))
        assert r.status_code == 404 and r.json()["detail"] == "Business not found."


@pytest.mark.parametrize("role, read, upload, edit_expenses, team", [
    ("owner", 200, 422, 200, 201), ("manager", 200, 422, 200, 403), ("viewer", 200, 422, 403, 403),
    ("admin", 200, 403, 403, 201), ("outsider", 404, 404, 404, 404),
])
def test_role_matrix_over_http(api, people, committed, role, read, upload, edit_expenses, team):
    h, base = bearer(people[role]), f"/api/businesses/{people['bid']}"
    assert api.client.get(f"{base}/overview", headers=h).status_code == read
    assert api.client.post(f"{base}/uploads", headers=h).status_code == upload  # 422 = allowed, but no files
    assert api.client.put(f"{base}/expenses", headers=h, json=[]).status_code == edit_expenses
    extra = new_user(committed, "Extra", None, email=f"extra-{uuid.uuid4().hex[:6]}@example.com")
    email = committed.execute("select email from auth.users where id = %s", (extra,)).fetchone()[0]
    assert api.client.post(f"{base}/team", headers=h, json={"email": email, "role": "viewer"}).status_code == team


# Numbers match the app's ---------------------------------------------------------------------------
def test_overview_matches_the_services_on_the_csvs(api, people, dataset):
    r = api.client.get(f"/api/businesses/{people['bid']}/overview", headers=bearer(people["viewer"]))
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["range"]["start"], o["range"]["end"]) == (LAST_90[0].isoformat(), LAST_90[1].isoformat())
    ctx = make_ctx(dataset, *LAST_90)
    h = overview.headline(ctx.daily, ctx.daily_all, ctx.start, ctx.end, reports_book_empty())
    assert o["net_sales"] == pytest.approx(h.net) and o["transactions"] == h.transactions
    assert o["prior_net_sales"] == pytest.approx(h.prior_net) and o["pace"]["ratio"] == pytest.approx(overview.pace(h).ratio)
    assert len(o["daily_net_sales"]["points"]) == 90
    assert [p["x"] for p in o["payment_methods"]["points"]] == [k for k, _ in overview.tender_mix(ctx.tx)]


def reports_book_empty():
    from services.expenses import empty_book
    return empty_book()


def test_every_page_endpoint_answers(api, people, dataset):
    h, base = bearer(people["viewer"]), f"/api/businesses/{people['bid']}"
    for path in ("items", "refunds", "seasonality", "forecast", "forecast/staffing", "forecast/prep", "reports/pnl",
                 "reports/quality", "uploads", "team", "expenses", "analyst/questions"):
        r = api.client.get(f"{base}/{path}", headers=h)
        assert r.status_code == 200, (path, r.text)
    q = api.client.get(f"{base}/reports/quality", headers=h).json()["transactions"]
    assert (q["bad_dates"], q["duplicates"], q["voided"]) == (1, 1, dataset["tx_report"].voided)
    f = api.client.get(f"{base}/forecast?horizon=14", headers=h).json()
    assert f["origin"] == "2026-08-31" and len(f["points"]) == 14
    assert api.client.get(f"{base}/forecast?model=prophet", headers=h).status_code == 422
    rng = api.client.get(f"{base}/overview?start=2026-07-10&end=2026-07-01", headers=h)
    assert rng.status_code == 422


def test_monthly_report_and_csv_match_the_app(api, people, dataset):
    from endpoints.reports import REPORT_COLORS
    import pandas as pd
    h, base = bearer(people["owner"]), f"/api/businesses/{people['bid']}"
    html = api.client.get(f"{base}/reports/monthly/2026-07.html", headers=h)
    expected = reports.month_report_html(dataset["tx"], dataset["items"], pd.Period("2026-07", "M"),
                                         reports.full_month_pl(dataset["daily"], reports_book_empty()), REPORT_COLORS)
    assert html.status_code == 200 and html.headers["content-type"].startswith("text/html") and html.text == expected
    csv = api.client.get(f"{base}/reports/daily.csv?start=2026-07-01&end=2026-07-31", headers=h)
    assert csv.status_code == 200 and csv.text.count("\n") == 32  # header + 31 days
    assert api.client.get(f"{base}/reports/monthly/July.html", headers=h).status_code == 422


# Writing ------------------------------------------------------------------------------------------
def test_upload_through_the_api_then_read_it(api, committed, data_dir, dataset):
    owner = new_user(committed, "Kai", f"Api Cafe {uuid.uuid4().hex[:6]}")
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s", (owner,)).fetchone()[0])
    base, h = f"/api/businesses/{bid}", bearer(owner)
    assert api.client.get(f"{base}/overview", headers=h).status_code == 404  # no data yet
    files = [("transactions", (p.name, p.read_bytes(), "text/csv")) for p in sorted((data_dir / "transactions").glob("*2026-07-01-*.csv"))]
    files += [("items", (p.name, p.read_bytes(), "text/csv")) for p in sorted((data_dir / "items").glob("*2026-07-01-*.csv"))]
    r = api.client.post(f"{base}/uploads", headers=h, files=files)
    assert r.status_code == 200, r.text
    assert [(x["kind"], x["error"]) for x in r.json()] == [("transactions", None), ("items", None)]
    o = api.client.get(f"{base}/overview?start=2026-07-01&end=2026-07-31", headers=h).json()
    tx = dataset["tx"]  # the same month from the CSVs: payments only (refunds and voided sales aren't transactions)
    july = tx[(tx["Day"] >= "2026-07-01") & (tx["Day"] <= "2026-07-31") & tx["Event Type"].eq("Payment")]
    assert o["transactions"] == len(july) and o["net_sales"] == pytest.approx(
        tx[(tx["Day"] >= "2026-07-01") & (tx["Day"] <= "2026-07-31")]["Net Sales"].sum())
    # The cache was refreshed by the upload: a second upload of an earlier month shows up immediately
    more = [("transactions", (p.name, p.read_bytes(), "text/csv"))
            for p in sorted((data_dir / "transactions").glob("*2026-06-01-*.csv"))]
    assert api.client.post(f"{base}/uploads", headers=h, files=more).status_code == 200
    assert api.client.get(f"{base}/overview?start=2026-06-01&end=2026-06-30", headers=h).json()["transactions"] > 0
    kinds = sorted(u["kind"] for u in api.client.get(f"{base}/uploads", headers=h).json())
    assert kinds == ["items", "transactions", "transactions"]  # July items + July and June transactions


def test_expenses_round_trip_and_draft(api, people):
    h, base = bearer(people["manager"]), f"/api/businesses/{people['bid']}"
    rows = [{"category": "Rent", "description": "Lease", "vendor": "Landlord", "amount": 3000, "frequency": "Monthly",
             "start_date": "2026-01-01", "status": "Confirmed"},
            {"category": "Supplies", "description": "Cups (receipt: c.pdf)", "amount": 72, "start_date": "2026-08-15",
             "status": "Document-backed"}]
    saved = api.client.put(f"{base}/expenses", headers=h, json=rows)
    assert saved.status_code == 200 and [r["status"] for r in saved.json()] == ["Confirmed", "Confirmed"]
    assert api.client.get(f"{base}/expenses", headers=bearer(people["viewer"])).json() == saved.json()
    bad = api.client.put(f"{base}/expenses", headers=h, json=[{**rows[0], "amount": -5}])
    assert bad.status_code == 422
    d = api.client.post(f"{base}/expenses/draft", headers=h, json={"text": "two boxes of lids at $18.50 each from Restaurant Depot"})
    assert d.status_code == 200 and d.json()["priced_total"] == 37.0 and d.json()["vendor"] == "Restaurant Depot"
    api.client.put(f"{base}/expenses", headers=h, json=[])  # leave the shared business as we found it


def test_analyst_answers_and_logs(api, people):
    h, base = bearer(people["viewer"]), f"/api/businesses/{people['bid']}"
    r = api.client.post(f"{base}/analyst/ask", headers=h, json={"question": "Top 5 items in Q2 2026"})
    assert r.status_code == 200 and r.json()["engine"] == "rule-based" and r.json()["tables"]
    assert any(q["question"] == "Top 5 items in Q2 2026" for q in api.client.get(f"{base}/analyst/questions", headers=h).json())
    assert api.client.post(f"{base}/analyst/ask", headers=h, json={"question": "x", "provider": "claude"}).status_code == 422


def test_team_and_admin_errors_have_the_right_status(api, people, committed):
    h, base = bearer(people["owner"]), f"/api/businesses/{people['bid']}"
    taken = committed.execute("select email from auth.users where id = %s", (people["viewer"],)).fetchone()[0]
    assert api.client.post(f"{base}/team", headers=h, json={"email": taken, "role": "viewer"}).status_code == 409
    assert api.client.post(f"{base}/team", headers=h, json={"email": "nobody-x@example.com", "role": "viewer"}).status_code == 404
    last = api.client.patch(f"{base}/team/{people['owner']}", headers=h, json={"role": "viewer"})
    assert last.status_code == 400 and "at least one owner" in last.json()["detail"]
    assert api.client.delete(f"{base}/team/{people['viewer']}", headers=h).status_code == 204
    assert api.client.get("/api/admin/users", headers=h).status_code == 403
    users = api.client.get("/api/admin/users", headers=bearer(people["admin"]))
    assert users.status_code == 200 and any(u["user_id"] == people["owner"] for u in users.json())
    own = api.client.put(f"/api/admin/users/{people['admin']}/role", headers=bearer(people["admin"]), json={"role": "user"})
    assert own.status_code == 403


def test_analyst_models_and_choosing_one(api, people, monkeypatch):
    import sys

    import config
    from tests.test_analyst_openai import FakeOpenAI, oa_reply
    h, base = bearer(people["viewer"]), f"/api/businesses/{people['bid']}"
    assert api.client.get("/api/analyst/models").status_code == 401  # signed-in only
    assert api.client.get("/api/analyst/models", headers=h).json() == []  # no keys: the built-in planner answers
    monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
    monkeypatch.setitem(sys.modules, "openai", FakeOpenAI([oa_reply("from OpenAI")]).module)
    routes = [m["route"] for m in api.client.get("/api/analyst/models", headers=h).json()]
    openai_route = next(r for r in config.get_settings().llm_choices if r.startswith("openai:"))
    assert routes == [openai_route]
    r = api.client.post(f"{base}/analyst/ask", headers=h, json={"question": "How was July?", "provider": openai_route})
    assert r.status_code == 200 and r.json()["text"] == "from OpenAI"
    pricey = api.client.post(f"{base}/analyst/ask", headers=h, json={"question": "x", "provider": "openai:some-unlisted-model"})
    assert pricey.status_code == 422 and "isn't available" in pricey.json()["detail"]


def test_forecast_models_over_the_api(api, people):
    h, base = bearer(people["viewer"]), f"/api/businesses/{people['bid']}"
    listed = api.client.get("/api/models").json()
    assert set(listed["forecasters"]) == {"seasonal_blend", "gradient_boosting", "ensemble"}
    assert set(listed["detectors"]) == {"robust_zscore", "weekday_zscore"}
    hw = api.client.get(f"{base}/forecast?model=ensemble&horizon=14", headers=h)
    assert hw.status_code == 200 and hw.json()["model"] == "ensemble" and len(hw.json()["points"]) == 14
    table = api.client.get(f"{base}/forecast/compare", headers=h).json()
    assert sorted(r[0] for r in table["rows"]) == ["ensemble", "gradient_boosting", "seasonal_blend"]
    assert api.client.get(f"{base}/forecast?model=holt_winters", headers=h).status_code == 422  # no longer offered
