"""A throwaway PostgreSQL server with the Supabase migrations applied, for schema and row-level security tests.

Uses Postgres.app's programs (or any PostgreSQL 16+ found via PG_BIN or PATH); nothing is installed and existing
databases are never touched: the server lives in a temp folder, listens only on 127.0.0.1 on a free port with a
random password, and is deleted when the test session ends. Tests are skipped if PostgreSQL isn't available.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
SHIM = Path(__file__).with_name("supabase_shim.sql")


def _pg_bin() -> Path | None:
    candidates = [os.environ.get("PG_BIN"), "/Applications/Postgres.app/Contents/Versions/latest/bin",
                  str(Path(shutil.which("pg_ctl")).parent) if shutil.which("pg_ctl") else None]
    exe = ".exe" if os.name == "nt" else ""
    for c in candidates:
        if c and (Path(c) / f"initdb{exe}").exists() and (Path(c) / f"pg_ctl{exe}").exists():
            return Path(c)
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def pg_server(tmp_path_factory):
    """Start PostgreSQL; yields a conninfo dict for the superuser. Stopped and deleted afterwards."""
    bin_dir = _pg_bin()
    if bin_dir is None:
        pytest.skip("PostgreSQL not found (install Postgres.app or set PG_BIN)")
    d = tmp_path_factory.mktemp("pg")
    password = secrets.token_urlsafe(16)
    (d / "pw").write_text(password)
    subprocess.run([bin_dir / "initdb", "-D", d / "data", "-U", "postgres", "-A", "scram-sha-256",
                    f"--pwfile={d / 'pw'}", "--no-sync", "-E", "UTF8"], check=True, capture_output=True)
    (d / "pw").unlink()
    port = _free_port()
    # Windows has no Unix sockets by default (and cmd.exe would pass the quotes through literally)
    sockets = "" if os.name == "nt" else " -c unix_socket_directories=''"
    subprocess.run([bin_dir / "pg_ctl", "-D", d / "data", "-l", d / "log", "-w", "start", "-o",
                    f"-p {port} -c listen_addresses=127.0.0.1{sockets} -c fsync=off"],
                   check=True, capture_output=True)
    try:
        yield {"host": "127.0.0.1", "port": port, "user": "postgres", "password": password}
    finally:
        subprocess.run([bin_dir / "pg_ctl", "-D", d / "data", "-m", "immediate", "-w", "stop"], capture_output=True)


@pytest.fixture(scope="session")
def db_url(pg_server) -> dict:
    """A database with the shim and every migration applied, in order (applying them is itself a test)."""
    with psycopg.connect(**pg_server, dbname="postgres", autocommit=True) as c:
        c.execute("create database databased")
    info = {**pg_server, "dbname": "databased"}
    with psycopg.connect(**info, autocommit=True) as c:
        c.execute(SHIM.read_text(encoding="utf-8"))
        for m in MIGRATIONS:
            try:
                c.execute(m.read_text(encoding="utf-8"))
            except psycopg.Error as e:
                pytest.fail(f"migration {m.name} failed: {e}")
    return info


@pytest.fixture
def db(db_url):
    """A superuser connection inside a transaction that is rolled back after the test (tests stay independent)."""
    with psycopg.connect(**db_url) as conn:
        yield conn
        conn.rollback()


def new_user(conn, full_name="Robin Park", business_name: str | None = "Elm Street Cafe", email=None) -> str:
    """Insert an auth user the way Supabase sign-up does (fires handle_new_user). Returns the user id."""
    meta = {"full_name": full_name} | ({"business_name": business_name} if business_name else {})
    uid = str(uuid.uuid4())
    conn.execute("insert into auth.users (id, email, raw_user_meta_data) values (%s, %s, %s)",
                 (uid, email or f"{uid[:8]}@example.com", json.dumps(meta)))
    return uid


@contextlib.contextmanager
def acting_as(conn, user_id: str | None):
    """Run statements as a signed-in user (or as anon when user_id is None), like a PostgREST request.
    Uses a savepoint, so an expected permission error doesn't abort the test's transaction."""
    sp = f"sp_{uuid.uuid4().hex[:8]}"
    conn.execute(f"savepoint {sp}")
    role = "authenticated" if user_id else "anon"
    conn.execute(f"set local role {role}")
    claims = {"sub": user_id, "role": role} if user_id else {"role": "anon"}
    conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
    try:
        yield conn
        conn.execute(f"release savepoint {sp}")
    except Exception:
        conn.execute(f"rollback to savepoint {sp}")
        raise
    finally:
        conn.execute("reset role")
        conn.execute("select set_config('request.jwt.claims', '', true)")


# PostgREST (Supabase's Data API) on top of the throwaway database ------------------------------------
JWT_SECRET = secrets.token_urlsafe(48)


def make_jwt(user_id: str | None, secret: str = JWT_SECRET, ttl: int = 3600) -> str:
    """An HS256 access token like Supabase Auth issues (role authenticated, or anon without a user)."""
    import base64
    import hashlib
    import hmac
    import time

    def enc(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode().rstrip("=")
    claims = {"role": "authenticated", "sub": user_id} if user_id else {"role": "anon"}
    body = f"{enc({'alg': 'HS256', 'typ': 'JWT'})}.{enc({**claims, 'exp': int(time.time()) + ttl})}"
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"


@pytest.fixture(scope="session")
def postgrest_url(db_url, tmp_path_factory):
    """Start PostgREST like Supabase runs it (authenticator role, exposed schemas, 1000-row cap). Skips if the
    postgrest program isn't installed (brew install postgrest)."""
    import time

    import httpx

    exe = os.environ.get("POSTGREST_BIN") or shutil.which("postgrest")
    if not exe:
        pytest.skip("PostgREST not found (brew install postgrest)")
    pw = secrets.token_urlsafe(16)
    with psycopg.connect(**db_url, autocommit=True) as c:
        c.execute(f"create role authenticator login noinherit password '{pw}'")
        c.execute("grant anon, authenticated, service_role to authenticator")
    port = _free_port()
    conf = tmp_path_factory.mktemp("postgrest") / "postgrest.conf"
    conf.write_text("\n".join([
        f'db-uri = "postgres://authenticator:{pw}@{db_url["host"]}:{db_url["port"]}/{db_url["dbname"]}"',
        'db-schemas = "public,core,analytics"', 'db-anon-role = "anon"', f'jwt-secret = "{JWT_SECRET}"',
        "db-max-rows = 1000", 'server-host = "127.0.0.1"', f"server-port = {port}", "db-pool = 4", ""]))
    log = open(conf.with_suffix(".log"), "w")
    proc = subprocess.Popen([exe, str(conf)], stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(url, timeout=1).status_code < 500:
                    break
            except httpx.TransportError:
                pass
            if proc.poll() is not None:
                pytest.fail(f"PostgREST exited: {conf.with_suffix('.log').read_text(encoding="utf-8")}")
            time.sleep(0.1)
        else:
            pytest.fail("PostgREST didn't start")
        yield url
    finally:
        proc.terminate()
        proc.wait(5)
        log.close()


def api_client(postgrest_url: str, user_id: str | None):
    """A Data API client acting as user_id (or signed out): the same table()/schema()/rpc() surface the app's
    Supabase client has, minus the /rest/v1 prefix that Supabase's gateway adds."""
    from postgrest import SyncPostgrestClient
    return SyncPostgrestClient(postgrest_url, headers={"Authorization": f"Bearer {make_jwt(user_id)}"})


@pytest.fixture
def committed(db_url):
    """An autocommit superuser connection, for setup that PostgREST (separate connections) must see."""
    with psycopg.connect(**db_url, autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
def saved(postgrest_url, db_url, data_dir):
    """All 24 months saved by an owner through PostgREST (committed), plus the upload results."""
    from services import dataset
    from tests.conftest import sources
    with psycopg.connect(**db_url, autocommit=True) as c:
        owner = new_user(c, "Robin Park", "Round Trip Cafe", email="roundtrip@example.com")
        bid = str(c.execute("select business_id from public.business_members where user_id = %s", (owner,)).fetchone()[0])
    client = api_client(postgrest_url, owner)
    results = dataset.save_uploads(client, bid, sources(data_dir, "transactions"), sources(data_dir, "items"))
    return {"client": client, "business_id": bid, "owner": owner, "results": results}


# The API fixture (TestClient -> endpoints -> PostgREST), shared by test_api_db.py and test_api_mode.py
from tests.db.test_api_db import api  # noqa: E402,F401
from tests.db.test_api_mode import api_mode  # noqa: E402,F401
