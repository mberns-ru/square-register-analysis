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
    for c in candidates:
        if c and (Path(c) / "initdb").exists() and (Path(c) / "pg_ctl").exists():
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
    subprocess.run([bin_dir / "pg_ctl", "-D", d / "data", "-l", d / "log", "-w", "start", "-o",
                    f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -c fsync=off"],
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
        c.execute(SHIM.read_text())
        for m in MIGRATIONS:
            try:
                c.execute(m.read_text())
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
