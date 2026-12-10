"""Sign-in, sign-up and password reset. Responses carry Supabase access/refresh tokens: send the access token as
'Authorization: Bearer <token>' on every other request and refresh it with /auth/refresh before it expires.
Signing out is done by the client discarding its tokens."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from endpoints.deps import public_client
from models.schemas import (AccountOut, EmailRequest, RefreshRequest, ResetRequest, SessionOut, SignInRequest,
                            SignUpRequest, TokensOut)
from services import auth

router = APIRouter(prefix="/auth", tags=["auth"])


def _session(acct: auth.Account) -> SessionOut:
    return SessionOut(account=AccountOut.from_account(acct), tokens=TokensOut(**acct.tokens) if acct.tokens else None)


@router.post("/signin", response_model=SessionOut)
def sign_in(body: SignInRequest, client=Depends(public_client)):
    return _session(auth.sign_in(client, body.email, body.password))


@router.post("/signup", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def sign_up(body: SignUpRequest, client=Depends(public_client)):
    acct = auth.sign_up(client, body.email, body.password, body.confirm, body.full_name, body.business_name,
                        body.redirect_to)
    return SessionOut(needs_email_confirmation=True) if acct is None else _session(acct)


@router.post("/reset-code", status_code=status.HTTP_204_NO_CONTENT)
def send_reset_code(body: EmailRequest, client=Depends(public_client)):
    auth.send_reset_code(client, body.email)


@router.post("/reset", response_model=SessionOut)
def reset_password(body: ResetRequest, client=Depends(public_client)):
    return _session(auth.reset_password(client, body.email, body.code, body.new_password, body.confirm))


@router.post("/refresh", response_model=TokensOut)
def refresh(body: RefreshRequest, client=Depends(public_client)):
    return TokensOut(**auth.refresh_tokens(client, body.refresh_token))
