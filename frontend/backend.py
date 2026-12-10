"""Where a signed-in session's data comes from: directly from the services (DirectBackend), or through the FastAPI
backend over HTTP (ApiBackend, when API_URL is set). Both offer the same operations, so the pages don't care which.

Local mode (no accounts) uses neither: the pages read CSVs from the session.
"""

from __future__ import annotations

from datetime import date

import httpx
import pandas as pd

from services import auth, dataset, orgs, pins, users
from services import expenses as expense_svc
from services.analyst.answer import Answer
from services.analyst.llm.router import LLMRouter
from services.dataset import UploadResult
from services.ingestion import LoadReport, daily_table


class DirectBackend:
    """The services, with this session's Supabase client (row-level security applies to every call)."""

    api = False

    def __init__(self, client, llm_router: LLMRouter | None = None):
        self.client, self._llms = client, llm_router

    # accounts
    def sign_in(self, email, password):
        return auth.sign_in(self.client, email, password)

    def sign_up(self, email, password, confirm, full_name, business_name, redirect_to=None):
        return auth.sign_up(self.client, email, password, confirm, full_name, business_name, redirect_to)

    def send_reset_code(self, email):
        auth.send_reset_code(self.client, email)

    def reset_password(self, email, code, new_password, confirm):
        return auth.reset_password(self.client, email, code, new_password, confirm)

    def create_business(self, acct, name):
        auth.create_business(self.client, acct, name)

    def refresh(self, acct):
        auth.refresh_businesses(self.client, acct)

    def change_password(self, acct, new_password, confirm):
        auth.change_password(self.client, acct, new_password, confirm)

    def sign_out(self):
        auth.sign_out(self.client)

    # data
    def save_uploads(self, bid, tx_sources, item_sources) -> list[UploadResult]:
        return dataset.save_uploads(self.client, bid, tx_sources, item_sources)

    def load_dataset(self, bid) -> dict:
        return dataset.load_business_dataset(self.client, bid)

    def latest_upload(self, bid) -> str | None:
        from models.repositories import uploads
        return uploads.latest_stamp(self.client, bid)

    def load_book(self, bid) -> pd.DataFrame:
        return expense_svc.load_book(self.client, bid)

    def save_book(self, bid, book) -> None:
        expense_svc.save_book(self.client, bid, book)

    # receipts
    def can_store_receipts(self) -> bool:
        from services import receipts
        return receipts.available(self.client)

    def store_receipt(self, bid, name, data, content_type) -> str:
        from services import receipts
        return receipts.store(self.client, bid, name, data, content_type)

    def receipt_url(self, bid, path) -> str:
        from services import receipts
        return receipts.view_url(self.client, bid, path)

    # analyst: answered in the app (ask() with the app's router); questions are logged here
    def log_question(self, bid, question, answer) -> None:
        from services.analyst.service import log_question
        log_question(self.client, bid, question, answer)

    # team
    def list_team(self, bid):
        return users.list_team(self.client, bid)

    def add_member(self, bid, email, role):
        users.add_member(self.client, bid, email, role)

    def change_role(self, bid, user_id, role):
        users.change_role(self.client, bid, user_id, role)

    def remove_member(self, bid, user_id):
        users.remove_member(self.client, bid, user_id)

    def list_users(self):
        return users.list_users(self.client)

    def set_app_role(self, user_id, role):
        users.set_app_role(self.client, user_id, role)

    def set_access(self, bid, user_id, role=None, permissions=None):
        orgs.set_access(self.client, bid, user_id, role, permissions)

    # pins
    def list_pins(self, bid):
        return pins.list_pins(self.client, bid)

    def add_pin(self, bid, page, question, answer_text, bars, tables_json):
        pins.pin(self.client, bid, page, question, answer_text, bars, tables_json)

    def remove_pin(self, bid, pin_id):
        pins.unpin(self.client, pin_id)

    # organisations
    def my_organisations(self):
        return orgs.my_organisations(self.client)

    def org_people(self, org_id):
        return orgs.people(self.client, org_id)

    def add_person(self, org_id, email, org_role="member", locations=()):
        orgs.add_person(self.client, org_id, email, org_role, list(locations))

    def create_account(self, acct, org_id, email, full_name="", org_role="member", locations=(),
                       invite=None) -> orgs.NewAccount:
        from models import auth_admin
        return orgs.create_account(self.client, auth_admin.from_settings(), org_id, email, full_name, org_role,
                                   list(locations), is_app_admin=acct.is_admin, invite=invite)

    def set_org_role(self, org_id, user_id, role):
        orgs.set_org_role(self.client, org_id, user_id, role)

    def remove_person(self, org_id, user_id):
        orgs.remove_person(self.client, org_id, user_id)

    def give_location(self, org_id, user_id, bid, role="viewer", permissions=None):
        orgs.give_location(self.client, bid, user_id, role, permissions)

    def create_location(self, acct, org_id, name):
        auth.create_business(self.client, acct, name, org_id)

    def rename_org(self, org_id, name):
        orgs.rename(self.client, org_id, name)


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        super().__init__(detail)


def make_http(base_url: str) -> httpx.Client:
    """The HTTP client for the API (tests replace this with FastAPI's TestClient)."""
    return httpx.Client(base_url=base_url, timeout=120)


class ApiBackend:
    """The same operations through the API. Holds this session's access and refresh tokens and refreshes the
    access token once when the API says it has expired."""

    api = True

    def __init__(self, base_url: str):
        self.http = make_http(base_url.rstrip("/"))
        self.tokens: dict | None = None

    # plumbing
    def _send(self, method, path, auth_required=True, **kw):
        headers = {"Authorization": f"Bearer {self.tokens['access_token']}"} if self.tokens and auth_required else {}
        r = self.http.request(method, f"/api{path}", headers=headers, **kw)
        if r.status_code == 401 and auth_required and self.tokens and self.tokens.get("refresh_token"):
            fresh = self.http.post("/api/auth/refresh", json={"refresh_token": self.tokens["refresh_token"]})
            if fresh.status_code == 200:
                self.tokens = fresh.json()
                r = self.http.request(method, f"/api{path}",
                                      headers={"Authorization": f"Bearer {self.tokens['access_token']}"}, **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text
            if isinstance(detail, list):  # FastAPI validation errors
                detail = "; ".join(d.get("msg", str(d)) for d in detail)
            raise ApiError(r.status_code, str(detail))
        return r

    def _account(self, body: dict | None) -> auth.Account | None:
        if not body or not body.get("account"):
            return None
        a = body["account"]
        if body.get("tokens"):
            self.tokens = body["tokens"]
        return auth.Account(user_id=a["user_id"], email=a["email"], full_name=a.get("full_name") or "",
                            businesses=a.get("businesses", []), app_role=a.get("app_role", "user"),
                            tokens=self.tokens, must_change_password=a.get("must_change_password", False))

    def _auth(self, path, payload) -> auth.Account | None:
        try:
            return self._account(self._send("POST", path, auth_required=False, json=payload).json())
        except ApiError as e:
            raise auth.AuthError(str(e)) from e

    # accounts
    def sign_in(self, email, password):
        return self._auth("/auth/signin", {"email": email, "password": password})

    def sign_up(self, email, password, confirm, full_name, business_name, redirect_to=None):
        return self._auth("/auth/signup", {"email": email, "password": password, "confirm": confirm,
                                           "full_name": full_name, "business_name": business_name,
                                           "redirect_to": redirect_to})

    def send_reset_code(self, email):
        try:
            self._send("POST", "/auth/reset-code", auth_required=False, json={"email": email})
        except ApiError as e:
            raise auth.AuthError(str(e)) from e

    def reset_password(self, email, code, new_password, confirm):
        return self._auth("/auth/reset", {"email": email, "code": code, "new_password": new_password,
                                          "confirm": confirm})

    def create_business(self, acct, name):
        try:
            rows = self._send("POST", "/businesses", json={"name": name}).json()
        except ApiError as e:
            raise auth.AuthError(str(e)) from e
        acct.businesses = rows

    def refresh(self, acct):
        me = self._send("GET", "/me").json()
        acct.businesses, acct.app_role = me["businesses"], me.get("app_role", "user")

    def change_password(self, acct, new_password, confirm):
        try:
            self._send("POST", "/me/password", json={"new_password": new_password, "confirm": confirm})
        except ApiError as e:
            raise auth.AuthError(str(e)) from e
        acct.must_change_password = False

    def sign_out(self):
        self.tokens = None  # the API is stateless: discarding the tokens signs out

    # data
    def save_uploads(self, bid, tx_sources, item_sources) -> list[UploadResult]:
        files = [("transactions", (n, s if isinstance(s, (bytes, bytearray)) else open(s, "rb").read(), "text/csv"))
                 for n, s in tx_sources]
        files += [("items", (n, s if isinstance(s, (bytes, bytearray)) else open(s, "rb").read(), "text/csv"))
                  for n, s in item_sources]
        try:
            rows = self._send("POST", f"/businesses/{bid}/uploads", files=files).json()
        except ApiError as e:
            return [UploadResult(n, k, error=str(e)) for k, srcs in (("transactions", tx_sources), ("items", item_sources))
                    for n, _ in srcs]
        return [UploadResult(**r) for r in rows]

    def latest_upload(self, bid) -> str | None:
        return self._send("GET", f"/businesses/{bid}/uploads/latest").json().get("stamp")

    def load_dataset(self, bid) -> dict:
        def part(kind):
            r = self.http.request("GET", f"/api/businesses/{bid}/data/{kind}.csv",
                                  headers={"Authorization": f"Bearer {self.tokens['access_token']}"})
            if r.status_code == 401:  # let _send refresh the token, then fetch again
                self._send("GET", "/me")
                return part(kind)
            if r.status_code >= 400:
                raise ApiError(r.status_code, r.text)
            return dataset.frame_from_csv(r.text, kind)
        tx, items = part("transactions"), part("items")
        q = self._send("GET", f"/businesses/{bid}/reports/quality").json()
        rep = lambda d: LoadReport(**d) if d else None  # noqa: E731
        return {"tx": tx, "items": items, "tx_report": rep(q["transactions"]), "items_report": rep(q["items"]),
                "daily": daily_table(tx) if not tx.empty else pd.DataFrame()}

    def load_book(self, bid) -> pd.DataFrame:
        rows = self._send("GET", f"/businesses/{bid}/expenses").json()
        return expense_svc.normalize_book(pd.DataFrame([{
            "Category": r["category"], "Description": r["description"], "Vendor": r["vendor"],
            "Amount": float(r["amount"]), "Frequency": r["frequency"], "Start Date": date.fromisoformat(r["start_date"]),
            "End Date": date.fromisoformat(r["end_date"]) if r.get("end_date") else None, "Status": r["status"],
            "Receipt": r.get("receipt")} for r in rows])) if rows else expense_svc.empty_book()

    def save_book(self, bid, book) -> None:
        from models.schemas import ExpenseIn
        rows = [ExpenseIn.from_book_row(r).model_dump(mode="json") for r in expense_svc.complete_rows(book)]
        self._send("PUT", f"/businesses/{bid}/expenses", json=rows)

    # receipts
    def can_store_receipts(self) -> bool:
        return True

    def store_receipt(self, bid, name, data, content_type) -> str:
        files = {"file": (name, data, content_type)}
        return self._send("POST", f"/businesses/{bid}/expenses/receipts", files=files).json()["path"]

    def receipt_url(self, bid, path) -> str:
        return self._send("GET", f"/businesses/{bid}/expenses/receipts/url", params={"path": path}).json()["url"]

    # analyst: answered by the API (its keys, its router); it logs the question itself
    def ask(self, bid, question, start, end, history, provider) -> Answer:
        body = {"question": question, "start": start.isoformat(), "end": end.isoformat(), "provider": provider,
                "history": history[-6:]}
        a = self._send("POST", f"/businesses/{bid}/analyst/ask", json=body).json()
        tables = [(t["title"], pd.DataFrame(t["rows"], columns=t["columns"])) for t in a["tables"]]
        return Answer(a["text"], a["calls"], tables, range_note=a.get("range_note", ""), engine=a["engine"])

    def llm_options(self) -> list[tuple[str, str]]:
        return [(m["route"], m["label"]) for m in self._send("GET", "/analyst/models").json()]

    # team
    def _team(self, method, path, **kw):
        try:
            return self._send(method, path, **kw)
        except ApiError as e:
            raise users.TeamError(str(e)) from e

    def list_team(self, bid):
        return self._team("GET", f"/businesses/{bid}/team").json()

    def add_member(self, bid, email, role):
        self._team("POST", f"/businesses/{bid}/team", json={"email": email, "role": role})

    def change_role(self, bid, user_id, role):
        self._team("PATCH", f"/businesses/{bid}/team/{user_id}", json={"role": role})

    def remove_member(self, bid, user_id):
        self._team("DELETE", f"/businesses/{bid}/team/{user_id}")

    def list_users(self):
        return self._team("GET", "/admin/users").json()

    def set_app_role(self, user_id, role):
        self._team("PUT", f"/admin/users/{user_id}/role", json={"role": role})

    # pins
    def _pins(self, method, path, **kw):
        try:
            return self._send(method, path, **kw)
        except ApiError as e:
            raise pins.PinError(str(e)) from e

    def list_pins(self, bid):
        from models.repositories.pins import table_from_json
        out = self._pins("GET", f"/businesses/{bid}/pins").json()
        for p in out:
            p["bars"] = [tuple(b) for b in p.get("bars") or []]
            p["tables"] = [table_from_json(t) for t in p.get("tables") or []]
        return out

    def add_pin(self, bid, page, question, answer_text, bars, tables_json):
        self._pins("POST", f"/businesses/{bid}/pins", json={"page": page, "question": question,
                                                             "answer_text": answer_text,
                                                             "bars": [list(b) for b in bars or []],
                                                             "tables": tables_json})

    def remove_pin(self, bid, pin_id):
        self._pins("DELETE", f"/businesses/{bid}/pins/{pin_id}")

    def set_access(self, bid, user_id, role=None, permissions=None):
        self._team("PATCH", f"/businesses/{bid}/team/{user_id}", json={"role": role, "permissions": permissions})

    # organisations
    def _org(self, method, path, **kw):
        try:
            return self._send(method, f"/organisations{path}", **kw)
        except ApiError as e:
            raise orgs.OrgError(str(e)) from e

    def my_organisations(self):
        return self._org("GET", "").json()

    def org_people(self, org_id):
        return self._org("GET", f"/{org_id}/people").json()

    def add_person(self, org_id, email, org_role="member", locations=()):
        self._org("POST", f"/{org_id}/people", json={"email": email, "org_role": org_role,
                                                      "locations": list(locations)})

    def create_account(self, acct, org_id, email, full_name="", org_role="member", locations=(),
                       invite=None) -> orgs.NewAccount:
        r = self._org("POST", f"/{org_id}/accounts", json={
            "email": email, "full_name": full_name, "org_role": org_role, "locations": list(locations),
            "send_invite": bool(invite), "redirect_to": (invite or {}).get("redirect_to")}).json()
        return orgs.NewAccount(r["user_id"], r["email"], r["temporary_password"], r["existing"],
                               r.get("email_sent", False))

    def set_org_role(self, org_id, user_id, role):
        self._org("PUT", f"/{org_id}/people/{user_id}/role", json={"role": role})

    def remove_person(self, org_id, user_id):
        self._org("DELETE", f"/{org_id}/people/{user_id}")

    def give_location(self, org_id, user_id, bid, role="viewer", permissions=None):
        self._org("POST", f"/{org_id}/people/{user_id}/locations",
                  json={"business_id": bid, "role": role, "permissions": permissions})

    def create_location(self, acct, org_id, name):
        acct.businesses = self._org("POST", f"/{org_id}/locations", json={"name": name}).json()

    def rename_org(self, org_id, name):
        self._org("PATCH", f"/{org_id}", json={"name": name})
