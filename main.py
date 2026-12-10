"""Square Register Analysis API (FastAPI).

Run locally:   uvicorn main:app --reload        then open http://127.0.0.1:8000/docs
Needs SUPABASE_URL and SUPABASE_ANON_KEY (environment, or config.py) for everything except /health.

Every request (except /health and /api/auth/*) sends 'Authorization: Bearer <Supabase access token>'. The
database checks that token and applies row-level security to every query, so the API can't show a business's
data to anyone who couldn't see it in the app.
"""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

import config
from endpoints import api_router
from services.auth import AuthError, NotSignedIn
from services.orgs import OrgError
from services.pins import PinError
from services.users import TeamError
from utils.logging import configure as configure_logging
from utils.logging import get_logger

VERSION = "0.9.0"
log = get_logger("api")


def _team_status(msg: str) -> int:
    """HTTP status for a team, organisation or pin refusal (the messages come from services/ and the database)."""
    if msg.startswith(("Only ", "Admins only", "You can't", "You can only", "You don't")):
        return status.HTTP_403_FORBIDDEN
    if msg.startswith("Pins can't be saved yet"):
        return status.HTTP_503_SERVICE_UNAVAILABLE
    if msg.startswith("Pins go on"):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if "isn't set up on this server" in msg:
        return status.HTTP_503_SERVICE_UNAVAILABLE
    if "already" in msg:
        return status.HTTP_409_CONFLICT
    if msg.startswith(("No account uses", "No such")):
        return status.HTTP_404_NOT_FOUND
    return status.HTTP_400_BAD_REQUEST


def create_app() -> FastAPI:
    settings = config.get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="Square Register Analysis API", version=VERSION,
                  description="Sales analytics for Square exports. Sign in with /api/auth/signin, then send the "
                              "access token as a Bearer token.")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type"])
    app.add_middleware(GZipMiddleware, minimum_size=2048)  # the data endpoints send megabytes of CSV
    app.include_router(api_router)

    @app.exception_handler(NotSignedIn)
    async def _not_signed_in(_: Request, e: NotSignedIn):
        return JSONResponse({"detail": str(e)}, status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, e: AuthError):
        code = status.HTTP_401_UNAUTHORIZED if "don't match" in str(e) else status.HTTP_400_BAD_REQUEST
        return JSONResponse({"detail": str(e)}, code)

    @app.exception_handler(TeamError)
    @app.exception_handler(OrgError)
    @app.exception_handler(PinError)
    async def _team_error(_: Request, e: Exception):
        return JSONResponse({"detail": str(e)}, _team_status(str(e)))

    @app.get("/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok", "version": VERSION}

    return app


app = create_app()
