"""An in-memory stand-in for the parts of supabase-py the app uses, so sign-in flows can be tested offline.

It mimics what the real project does on the server: sign-up runs the handle_new_user() trigger (profile + business +
owner membership), creating a business adds its creator as owner, and errors carry Supabase's own messages so the
app's friendly-error mapping is exercised too.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from types import SimpleNamespace


@dataclass
class FakeBackend:
    users: dict = field(default_factory=dict)        # email -> {id, email, password, meta}
    businesses: dict = field(default_factory=dict)   # business_id -> name
    members: list = field(default_factory=list)      # {user_id, business_id, role}
    reset_codes: dict = field(default_factory=dict)  # email -> code
    confirm_email: bool = False                      # Supabase "Confirm email" setting
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def add_user(self, email, password, full_name="", business=None):
        uid = f"user-{next(self._ids)}"
        self.users[email] = {"id": uid, "email": email, "password": password, "meta": {"full_name": full_name}}
        if business:
            self.add_business(business, uid)
        return uid

    def add_business(self, name, owner_id):
        bid = f"biz-{next(self._ids)}"
        self.businesses[bid] = name
        self.members.append({"user_id": owner_id, "business_id": bid, "role": "owner"})
        return bid

    def client(self, url=None, key=None):
        return FakeClient(self)


def _user(u):
    return SimpleNamespace(id=u["id"], email=u["email"], user_metadata=u["meta"], identities=[{"provider": "email"}])


class FakeAuth:
    def __init__(self, backend: FakeBackend):
        self.b, self.user = backend, None

    def sign_in_with_password(self, creds):
        u = self.b.users.get(creds["email"])
        if not u or u["password"] != creds["password"]:
            raise Exception("Invalid login credentials")
        self.user = u
        return SimpleNamespace(user=_user(u), session=object())

    def sign_up(self, data):
        self.b.last_signup_options = data.get("options") or {}
        email = data["email"]
        if email in self.b.users:  # Supabase hides this: returns a user with no identities
            u = self.b.users[email]
            return SimpleNamespace(user=SimpleNamespace(**{**vars(_user(u)), "identities": []}), session=None)
        meta = data["options"]["data"]
        self.b.add_user(email, data["password"], meta.get("full_name", ""), meta.get("business_name"))
        u = self.b.users[email]
        if self.b.confirm_email:
            return SimpleNamespace(user=_user(u), session=None)
        self.user = u
        return SimpleNamespace(user=_user(u), session=object())

    def reset_password_for_email(self, email):
        self.b.reset_codes[email] = "123456"

    def verify_otp(self, data):
        if self.b.reset_codes.get(data["email"]) != data["token"]:
            raise Exception("Token has expired or is invalid")
        self.user = self.b.users[data["email"]]
        return SimpleNamespace(user=_user(self.user), session=object())

    def update_user(self, data):
        self.user["password"] = data["password"]
        self.user["meta"].update(data.get("data") or {})

    def sign_out(self):
        self.user = None


class FakeQuery:
    def __init__(self, backend, table):
        self.b, self.table, self.filters, self.row = backend, table, {}, None

    def insert(self, row):
        self.row = row
        return self

    def select(self, _cols, **_kw):
        return self

    def order(self, *_a, **_kw):
        return self

    def range(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def execute(self):
        if self.table == "businesses" and self.row is not None:
            bid = self.b.add_business(self.row["name"], self.row["created_by"])
            return SimpleNamespace(data=[{"business_id": bid, "name": self.row["name"]}])
        if self.table == "business_members":
            rows = [m for m in self.b.members if all(m[k] == v for k, v in self.filters.items())]
            return SimpleNamespace(data=[{"role": m["role"], "businesses": {
                "business_id": m["business_id"], "name": self.b.businesses[m["business_id"]]}} for m in rows])
        if self.table == "businesses":  # e.g. the business's timezone
            bid = self.filters.get("business_id")
            return SimpleNamespace(data=[{"business_id": b, "name": n, "timezone": "America/New_York"}
                                         for b, n in self.b.businesses.items() if bid in (None, b)])
        # Sales data, expenses, upload history: a new business has none yet.
        return SimpleNamespace(data=[], count=0)


class FakeClient:
    def __init__(self, backend: FakeBackend):
        self.b, self.auth = backend, FakeAuth(backend)

    def table(self, name):
        return FakeQuery(self.b, name)

    def schema(self, _name):
        return self

    def rpc(self, name, params):
        """core.my_access(): the signed-in user's locations, each in an organisation of its own (as the
        organisations migration sets up), with the role's preset permissions."""
        from utils.security import role_preset
        if name != "my_access":
            raise NotImplementedError(name)
        uid = self.auth.user["id"] if self.auth.user else None
        rows = [{"business_id": m["business_id"], "business_name": self.b.businesses[m["business_id"]],
                 "org_id": f"org-{m['business_id']}", "org_name": self.b.businesses[m["business_id"]],
                 "org_role": "owner" if m["role"] == "owner" else "member", "role": m["role"],
                 "permissions": role_preset(m["role"])} for m in self.b.members if m["user_id"] == uid]
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=rows))


class FakeStorage:
    """In-memory stand-in for supabase-py's Storage client (who may do what is enforced by Storage's row-level
    security, which tests/db/test_receipts_policies.py checks in SQL)."""

    def __init__(self):
        self.files: dict[tuple[str, str], tuple[bytes, str]] = {}

    def from_(self, bucket):
        return _FakeBucket(self, bucket)


class _FakeBucket:
    def __init__(self, storage, bucket):
        self.s, self.bucket = storage, bucket

    def upload(self, path, file, file_options=None):
        if (self.bucket, path) in self.s.files:
            raise Exception("The resource already exists")
        self.s.files[(self.bucket, path)] = (file, (file_options or {}).get("content-type", ""))
        return {"path": path}

    def create_signed_url(self, path, expires_in, options=None):
        if (self.bucket, path) not in self.s.files:
            raise Exception("Object not found")
        return {"signedURL": f"https://storage.test/{self.bucket}/{path}?expires={expires_in}"}

    def list(self, path=None, options=None):
        prefix = f"{path}/"
        return [{"name": p[len(prefix):]} for b, p in self.s.files if b == self.bucket and p.startswith(prefix)]

    def remove(self, paths):
        for p in paths:
            self.s.files.pop((self.bucket, p), None)
        return [{"name": p} for p in paths]
