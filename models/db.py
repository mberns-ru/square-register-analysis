"""Supabase (PostgreSQL) clients for the app.

Every client uses the publishable (anon) key plus, once someone signs in, that user's access token. Row-level
security in the database then limits each request to the user's own businesses. A client built with the secret
(service_role) key would bypass that, so make_client() refuses one.

- Streamlit: one client per browser session; supabase-py keeps the signed-in session on it (frontend/session.py).
- API (FastAPI, later): one client per request with the caller's bearer token: for_user(url, key, token).
"""

from __future__ import annotations

import base64
import json

import httpx

# Schemas reachable through Supabase's Data API (Project Settings -> Data API -> Exposed schemas). `raw` and
# `private` are deliberately not exposed.
EXPOSED_SCHEMAS = ("public", "core", "analytics")
TIMEOUT_SECONDS = 30


class UnsafeKeyError(ValueError):
    """Raised for a service_role / secret key: it bypasses row-level security and must never reach the app."""


def _jwt_role(key: str) -> str | None:
    """The `role` claim of a legacy JWT-style key (not verified; only used to reject service_role keys)."""
    parts = key.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(payload)).get("role")
    except (ValueError, json.JSONDecodeError):
        return None


def assert_publishable(key: str) -> None:
    if key.startswith("sb_secret_") or _jwt_role(key) == "service_role":
        raise UnsafeKeyError("This is a secret (service_role) key. Use the publishable (anon) key; the secret key "
                             "bypasses row-level security.")


def make_client(url: str, key: str, access_token: str | None = None):
    """A Supabase client on the publishable key; with access_token, every database call runs as that user."""
    from supabase import ClientOptions, create_client

    assert_publishable(key)
    headers = dict(ClientOptions().headers)  # keep supabase-py's defaults (X-Client-Info), copied, not shared
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    # Timeout on the client's own HTTP connection pool (supabase-py deprecated postgrest_client_timeout).
    http = httpx.Client(timeout=TIMEOUT_SECONDS)
    return create_client(url, key, options=ClientOptions(auto_refresh_token=True, persist_session=False,
                                                      postgrest_client_timeout=None, httpx_client=http,
                                                      headers=headers))


def for_user(url: str, key: str, access_token: str):
    """A client for one API request, acting as the user whose access token was presented."""
    if not access_token:
        raise ValueError("An access token is required; signed-out requests have no data access.")
    return make_client(url, key, access_token)


def table(client, name: str):
    """A query builder for 'schema.table' (or just 'table' for public), e.g. table(c, 'core.transactions')."""
    schema, _, tbl = name.rpartition(".")
    schema = schema or "public"
    if schema not in EXPOSED_SCHEMAS:
        raise ValueError(f"Schema {schema!r} isn't exposed through the Data API (exposed: {EXPOSED_SCHEMAS})")
    return client.table(tbl) if schema == "public" else client.schema(schema).table(tbl)


PAGE_SIZE = 1000   # Supabase's default max rows per request
PARALLEL_PAGES = 4  # pages requested at once (Supabase serves only a few queries at a time)


def fetch_all(query, order: list[str], page_size: int = PAGE_SIZE, parallel: int = PARALLEL_PAGES) -> list[dict]:
    """Every row of a query, page by page. `query` is a zero-argument function returning a fresh select builder
    (builders can't be reused); `order` makes paging stable. Pages are requested `parallel` at a time and put back
    in order; fetching stops at the first page that isn't full."""
    from concurrent.futures import ThreadPoolExecutor

    def page(i: int) -> list[dict]:
        q = query()
        for col in order:
            q = q.order(col)
        return q.range(i * page_size, (i + 1) * page_size - 1).execute().data or []

    first = page(0)  # most queries fit in one page: no threads needed
    if len(first) < page_size or parallel <= 1:
        rows, i = list(first), 1
        while len(first) == page_size and parallel <= 1:
            first = page(i)
            rows.extend(first)
            i += 1
        return rows
    rows, start = list(first), 1
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        while True:
            batch = list(pool.map(page, range(start, start + parallel)))
            for p in batch:
                rows.extend(p)
                if len(p) < page_size:
                    return rows
            start += parallel


def rpc(client, name: str, params: dict):
    """Call a database function, e.g. rpc(c, 'core.ingest_upload', {...}); returns its result."""
    schema, _, fn = name.rpartition(".")
    schema = schema or "public"
    if schema not in EXPOSED_SCHEMAS:
        raise ValueError(f"Schema {schema!r} isn't exposed through the Data API (exposed: {EXPOSED_SCHEMAS})")
    target = client if schema == "public" else client.schema(schema)
    return target.rpc(fn, params).execute().data


def close(client) -> None:
    """Release a client's connection pool (the API makes one client per request)."""
    http = getattr(getattr(client, "options", None), "httpx_client", None) or getattr(client, "session", None)
    if http is not None and hasattr(http, "close"):
        http.close()
