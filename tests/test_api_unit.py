"""API pieces that need no database: health, missing configuration, auth header handling, CORS, report colors."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture
def client(monkeypatch):
    for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_KEY"):
        monkeypatch.delenv(k, raising=False)
    return TestClient(main.create_app())


def test_health_and_docs(client):
    assert client.get("/health").json() == {"status": "ok", "version": main.VERSION}
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/businesses/{business_id}/overview" in paths and "/api/models" in paths


def test_models_listing_needs_no_account(client):
    assert "seasonal_blend" in client.get("/api/models").json()["forecasters"]


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ", "bearer"])
def test_requests_without_a_bearer_token_are_401(client, header):
    r = client.get("/api/me", headers={"Authorization": header} if header is not None else {})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_unconfigured_server_says_so(client):
    r = client.get("/api/me", headers={"Authorization": "Bearer x"})
    assert r.status_code == 503 and "SUPABASE_URL" in r.json()["detail"]
    assert client.post("/api/auth/signin", json={"email": "a@b.co", "password": "x"}).status_code == 503


def test_cors_allows_only_configured_origins(client):
    ok = client.options("/api/me", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET",
                                            "Access-Control-Request-Headers": "authorization"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = client.options("/api/me", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_report_colors_match_the_apps_default_theme():
    from endpoints.reports import REPORT_COLORS
    from frontend.theme import PRESETS, build_palette
    pal = build_palette(**PRESETS["Lavender"])
    assert REPORT_COLORS == {k: pal[k] for k in REPORT_COLORS}


def test_endpoints_import_nothing_from_the_frontend():
    import ast
    from pathlib import Path
    for f in (Path(main.__file__).parent / "endpoints").glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(m.split(".")[0] in {"frontend", "streamlit"} for m in mods), f"{f.name}: {mods}"
