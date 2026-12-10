"""Organisations: their people and locations, and accounts an owner or admin creates for someone."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status  # noqa: F401

from endpoints.deps import current_account, user_client
from models import auth_admin
from models.schemas import (AccessRequest, AddPersonRequest, BusinessOut, CreateAccountRequest, LocationAccess,
                            NameRequest, NewAccountOut, OrgOut, OrgRoleRequest, PersonOut)
from services import auth, orgs

router = APIRouter(prefix="/organisations", tags=["organisations"])


def account_creator():
    """Supabase's admin API for creating accounts (None without a secret key). Tests replace this."""
    return auth_admin.from_settings()


def _run(fn, *args, **kw):  # refusals (OrgError) become HTTP errors in main.py
    return fn(*args, **kw)


def _people(client, org_id: str) -> list[PersonOut]:
    return [PersonOut(**{**p, "user_id": str(p["user_id"])}) for p in _run(orgs.people, client, org_id)]


@router.get("", response_model=list[OrgOut])
def my_organisations(_: auth.Account = Depends(current_account), client=Depends(user_client)):
    return [OrgOut(**{**o, "org_id": str(o["org_id"])}) for o in _run(orgs.my_organisations, client)]


@router.patch("/{org_id}", status_code=status.HTTP_204_NO_CONTENT)
def rename(org_id: str, body: NameRequest, _: auth.Account = Depends(current_account), client=Depends(user_client)):
    _run(orgs.rename, client, org_id, body.name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{org_id}/people", response_model=list[PersonOut])
def people(org_id: str, _: auth.Account = Depends(current_account), client=Depends(user_client)):
    return _people(client, org_id)


@router.post("/{org_id}/people", response_model=list[PersonOut], status_code=status.HTTP_201_CREATED)
def add_person(org_id: str, body: AddPersonRequest, _: auth.Account = Depends(current_account),
               client=Depends(user_client)):
    """Add someone who already has an account, by email."""
    _run(orgs.add_person, client, org_id, body.email, body.org_role, [loc.model_dump() for loc in body.locations])
    return _people(client, org_id)


@router.post("/{org_id}/accounts", response_model=NewAccountOut, status_code=status.HTTP_201_CREATED)
def create_account(org_id: str, body: CreateAccountRequest, account: auth.Account = Depends(current_account),
                   client=Depends(user_client), creator=Depends(account_creator)):
    """Create an account (email + temporary password) and add it to the organisation and locations. Owners and
    admins of the organisation only. The temporary password is returned once: share it with the person."""
    invite = None
    if body.send_invite:
        org_name = next((o["name"] for o in orgs.my_organisations(client) if str(o["org_id"]) == org_id), "")
        invite = {"invited_by": account.full_name or account.email, "organisation": org_name,
                  "redirect_to": body.redirect_to}
    new = _run(orgs.create_account, client, creator, org_id, body.email, body.full_name, body.org_role,
               [loc.model_dump() for loc in body.locations], is_app_admin=account.is_admin, invite=invite)
    return NewAccountOut(**vars(new))


@router.put("/{org_id}/people/{user_id}/role", status_code=status.HTTP_204_NO_CONTENT)
def set_org_role(org_id: str, user_id: str, body: OrgRoleRequest, _: auth.Account = Depends(current_account),
                 client=Depends(user_client)):
    _run(orgs.set_org_role, client, org_id, user_id, body.role)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{org_id}/people/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_person(org_id: str, user_id: str, _: auth.Account = Depends(current_account), client=Depends(user_client)):
    """Remove someone from the organisation and all of its locations."""
    _run(orgs.remove_person, client, org_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{org_id}/people/{user_id}/locations", status_code=status.HTTP_204_NO_CONTENT)
def give_location(org_id: str, user_id: str, body: LocationAccess, _: auth.Account = Depends(current_account),
                  client=Depends(user_client)):
    _run(orgs.give_location, client, body.business_id, user_id, body.role, body.permissions)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{org_id}/people/{user_id}/locations/{business_id}", status_code=status.HTTP_204_NO_CONTENT)
def set_access(org_id: str, user_id: str, business_id: str, body: AccessRequest,
               _: auth.Account = Depends(current_account), client=Depends(user_client)):
    _run(orgs.set_access, client, business_id, user_id, body.role, body.permissions)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{org_id}/locations", response_model=list[BusinessOut], status_code=status.HTTP_201_CREATED)
def create_location(org_id: str, body: NameRequest, account: auth.Account = Depends(current_account),
                    client=Depends(user_client)):
    """A new location in this organisation (owners and admins of the organisation)."""
    try:
        auth.create_business(client, account, body.name, org_id)
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN if "Only" in str(e) else status.HTTP_422_UNPROCESSABLE_CONTENT,
                            str(e)) from e
    return [BusinessOut(**b) for b in account.businesses]
