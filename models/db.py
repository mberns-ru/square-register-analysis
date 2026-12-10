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
# How long to wait for the database. Its own limit for signed-in users' queries is 90 s
# (supabase/migrations/20261214000000_longer_upload_timeout.sql): a big upload on a busy database can need that long,
# and waiting less would give up on a save that is still going. Supabase's gateway closes requests at about 100 s.
TIMEOUT_SECONDS = 95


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


def _quote(v) -> str:
    """A value inside a PostgREST or=(...) filter: double-quoted so commas, dots and colons are taken literally."""
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _after(q, order: list[str], row: dict):
    """Rows after `row` in `order` (keyset paging): (a, b) > (row.a, row.b). The plain `a >= row.a` lets the index
    start there instead of reading every earlier row, which is what made OFFSET paging slow on big tables."""
    first = order[0]
    if len(order) == 1:
        return q.gt(first, row[first])
    terms = []
    for i, col in enumerate(order):
        eqs = [f"{c}.eq.{_quote(row[c])}" for c in order[:i]]
        gt = f"{col}.gt.{_quote(row[col])}"
        terms.append(f"and({','.join(eqs + [gt])})" if eqs else gt)
    return q.gte(first, row[first]).or_(",".join(terms))


def _split(lo, hi, n: int) -> list | None:
    """n-1 cut points evenly between lo and hi (numbers or ISO dates/times), or None when they can't be split."""
    from datetime import datetime

    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and not isinstance(lo, bool):
        cuts = [lo + (hi - lo) * k / n for k in range(1, n)]
        return [int(c) if isinstance(lo, int) and isinstance(hi, int) else c for c in cuts]
    try:
        a, b = datetime.fromisoformat(str(lo)), datetime.fromisoformat(str(hi))
        return [(a + (b - a) * k / n).isoformat() for k in range(1, n)]
    except (TypeError, ValueError):
        return None


def fetch_all(query, order: list[str], page_size: int = PAGE_SIZE, parallel: int = PARALLEL_PAGES) -> list[dict]:
    """Every row of a query, in `order`. `query` is a zero-argument function returning a fresh select builder
    (builders can't be reused). The `order` columns must be selected, never null, and unique together.

    Pages use keyset paging (rows after the last one seen), so each page costs the same however deep it is; OFFSET
    paging made the database skip every earlier row, and deep pages took 10-20 s each. Big results are split into
    `parallel` ranges of the first order column, each paged on its own thread, and joined back in order."""
    from concurrent.futures import ThreadPoolExecutor

    def ordered(q, desc: bool = False):
        for col in order:
            q = q.order(col, desc=desc)
        return q

    def run(cursor: dict, lower=None, upper=None) -> list[dict]:
        """Pages after `cursor` with the first order column in [lower, upper)."""
        out = []
        while True:
            q = _after(query(), order, cursor)
            if lower is not None:
                q = q.gte(order[0], lower)
            if upper is not None:
                q = q.lt(order[0], upper)
            page = ordered(q).limit(page_size).execute().data or []
            out.extend(page)
            if len(page) < page_size:
                return out
            cursor = page[-1]

    first = ordered(query()).limit(page_size).execute().data or []  # most queries fit in one page
    if len(first) < page_size:
        return list(first)
    cuts = None
    if parallel > 1:
        last = ordered(query(), desc=True).limit(1).execute().data or []
        if last:
            cuts = _split(first[-1][order[0]], last[0][order[0]], parallel)
    if not cuts:
        return list(first) + run(first[-1])
    bounds = [None, *cuts, None]
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        parts = list(pool.map(lambda k: run(first[-1], bounds[k], bounds[k + 1]),
                              range(len(bounds) - 1)))
    return list(first) + [r for p in parts for r in p]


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
