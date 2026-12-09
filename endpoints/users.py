"""The signed-in account, its businesses, each business's team, and app admin."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from endpoints.deps import (Access, bearer_token, business_access, current_account, require_admin,
                           supabase_settings, team_manager, user_client)
from models.schemas import AccessRequest, AccountOut, AddMemberRequest, PasswordRequest, BusinessOut, NameRequest, RoleRequest, TeamMemberOut
from services import auth, orgs, users

router = APIRouter(tags=["account and team"])


@router.get("/me", response_model=AccountOut)
def me(account: auth.Account = Depends(current_account)):
    return AccountOut.from_account(account)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordRequest, _: auth.Account = Depends(current_account),
                    token: str = Depends(bearer_token)):
    """Set a new password (e.g. after signing in with a temporary one)."""
    url, key = supabase_settings()
    auth.change_password_with_token(url, key, token, body.new_password, body.confirm)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/businesses", response_model=list[BusinessOut])
def my_businesses(account: auth.Account = Depends(current_account)):
    return [BusinessOut(**b) for b in account.businesses]


@router.post("/businesses", response_model=list[BusinessOut], status_code=status.HTTP_201_CREATED)
def create_business(body: NameRequest, account: auth.Account = Depends(current_account), client=Depends(user_client)):
    auth.create_business(client, account, body.name)
    return [BusinessOut(**b) for b in account.businesses]


@router.get("/businesses/{business_id}/team", response_model=list[TeamMemberOut])
def team(access: Access = Depends(business_access)):
    return users.list_team(access.client, access.business_id)


@router.post("/businesses/{business_id}/team", response_model=list[TeamMemberOut], status_code=status.HTTP_201_CREATED)
def add_member(body: AddMemberRequest, access: Access = Depends(team_manager)):
    users.add_member(access.client, access.business_id, body.email, body.role)
    return users.list_team(access.client, access.business_id)


@router.patch("/businesses/{business_id}/team/{user_id}", response_model=list[TeamMemberOut])
def change_access(user_id: str, body: AccessRequest, access: Access = Depends(team_manager)):
    """Change someone's role (which brings its preset switches) and/or their permission switches."""
    orgs.set_access(access.client, access.business_id, user_id, body.role, body.permissions)
    return users.list_team(access.client, access.business_id)


@router.delete("/businesses/{business_id}/team/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: str, access: Access = Depends(team_manager)):
    users.remove_member(access.client, access.business_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/users", tags=["admin"])
def all_users(_: auth.Account = Depends(require_admin), client=Depends(user_client)) -> list[dict]:
    return users.list_users(client)


@router.put("/admin/users/{user_id}/role", status_code=status.HTTP_204_NO_CONTENT, tags=["admin"])
def set_app_role(user_id: str, body: RoleRequest, _: auth.Account = Depends(require_admin),
                 client=Depends(user_client)):
    users.set_app_role(client, user_id, body.role)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
