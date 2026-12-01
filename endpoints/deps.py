"""Shared request dependencies: who is calling, which business, what they may do, and the data to work on.

Identity: the bearer token is a Supabase access token. It is never decoded here; each request gets a database
client carrying it, and the database (PostgREST) verifies it. core.whoami() then says who it belongs to. Every data
query runs as that user, so row-level security applies to the API exactly as to the app.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import Depends, Header, HTTPException, Query, status

import config
from models import db
from services import auth, dataset
from services.ingestion import Ctx, data_range, make_ctx
from utils.security import EDITOR_ROLES


def supabase_settings() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL") or config.SUPABASE_URL
    key = os.environ.get("SUPABASE_ANON_KEY") or os.environ.get("SUPABASE_KEY") or config.SUPABASE_ANON_KEY
    if not url or not key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Accounts aren't configured on this server (set SUPABASE_URL and SUPABASE_ANON_KEY).")
    return url, key


def bearer_token(authorization: str | None = Header(None)) -> str:
    if not authorization or not authorization.lower().startswith("bearer ") or not authorization[7:].strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in and send 'Authorization: Bearer <access token>'.",
                            headers={"WWW-Authenticate": "Bearer"})
    return authorization[7:].strip()


def make_user_client(token: str):
    """A database client acting as the token's user (tests replace this to point at a local PostgREST)."""
    url, key = supabase_settings()
    return db.for_user(url, key, token)


def make_public_client():
    """A client with no user, for signing in, signing up and password resets."""
    url, key = supabase_settings()
    return db.make_client(url, key)


def user_client(token: str = Depends(bearer_token)):
    client = make_user_client(token)
    try:
        yield client
    finally:
        db.close(client)


def public_client():
    client = make_public_client()
    try:
        yield client
    finally:
        db.close(client)


def current_account(client=Depends(user_client)) -> auth.Account:
    try:
        return auth.account_from_token(client)
    except auth.NotSignedIn as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e), headers={"WWW-Authenticate": "Bearer"}) from e


def require_admin(account: auth.Account = Depends(current_account)) -> auth.Account:
    if not account.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only.")
    return account


@dataclass
class Access:
    """A caller's access to one business (role is "admin" for an app admin viewing a business)."""
    business_id: str
    role: str
    account: auth.Account
    client: object

    @property
    def can_edit(self) -> bool:
        return self.role in EDITOR_ROLES

    @property
    def can_manage_team(self) -> bool:
        return self.role == "owner" or self.account.is_admin


def business_access(business_id: str, account: auth.Account = Depends(current_account),
                    client=Depends(user_client)) -> Access:
    """404 for a business the caller can't see (whether or not it exists, so ids can't be probed)."""
    b = next((b for b in account.businesses if b["business_id"] == business_id), None)
    if b is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Business not found.")
    return Access(business_id, b["role"], account, client)


def editor(access: Access = Depends(business_access)) -> Access:
    if not access.can_edit:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners and managers can change this business's data.")
    return access


def team_manager(access: Access = Depends(business_access)) -> Access:
    if not access.can_manage_team:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can change the team.")
    return access


# Business data, cached briefly per business ----------------------------------------------------------------
# Safe to share between callers: an entry is only served after business_access has confirmed (through the
# database) that this caller may read the business.
_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()


def invalidate(business_id: str) -> None:
    with _LOCK:
        _CACHE.pop(business_id, None)


def business_data(access: Access = Depends(business_access)) -> dict:
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(access.business_id)
    if hit and now - hit[0] < config.DATASET_CACHE_SECONDS:
        return hit[1]
    ds = dataset.load_business_dataset(access.client, access.business_id)
    with _LOCK:
        _CACHE[access.business_id] = (now, ds)
    return ds


def context(ds: dict = Depends(business_data),
            start: date | None = Query(None, description="First day (default: DEFAULT_RANGE_DAYS before the last)"),
            end: date | None = Query(None, description="Last day (default: the last day with data)"),
            window: int = Query(7, ge=1, le=90, description="Rolling-average window in days")) -> Ctx:
    rng = data_range(ds)
    if rng is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No sales data yet. Upload your Square exports first.")
    lo, hi = rng
    end = end or hi
    start = start or max(lo, end - timedelta(days=config.DEFAULT_RANGE_DAYS - 1))
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be on or before end.")
    return make_ctx(ds, start, end, window)
