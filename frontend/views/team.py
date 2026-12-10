"""Team and admin sections of the Settings page (signed in only).

Owners, people with the "manage the team" switch, organisation owners/admins and app admins add existing accounts
by email, change roles and permission switches, and remove members; everyone else sees the team read-only. Admins also get a list of every account and can make other accounts admins. The database enforces
all of it; this page only hides controls you couldn't use anyway.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services import orgs, users
from utils.formatting import label as nice
from utils.security import APP_ROLES, BUSINESS_ROLES, PERMISSION_LABELS, PERMISSIONS

ERRORS = (users.TeamError, orgs.OrgError)

ROLE_HELP = {"owner": "everything, always", "manager": "starts with expenses, P&L, analyst",
             "viewer": "starts with P&L and analyst"}


def perm_label(p: str) -> str:
    """utils.security.PERMISSION_LABELS, translated (written out so the translation check sees each one)."""
    return {"edit_expenses": t("Edit expenses"), "view_pnl": t("See profit & loss"),
            "use_analyst": t("Use the AI analyst"), "manage_team": t("Manage the team")}.get(p, PERMISSION_LABELS.get(p, p))


def _say(kind: str, text: str) -> None:
    st.session_state.team_msg = (kind, text)


def _change_role(uid: str, old: str) -> None:
    role = st.session_state[f"role_{uid}"]
    try:
        session.backend().set_access(session.business_id(), uid, role=role)  # brings the role's preset switches
        session.refresh_account()
        _say("ok", f"Role changed to {nice(role)}; permissions reset to that role's defaults.")
    except ERRORS as e:
        st.session_state[f"role_{uid}"] = old  # put the picker back
        _say("err", str(e))
    st.session_state.pop(f"perms_{uid}", None)  # reload the switches from the database


def _change_perms(uid: str, old: list[str]) -> None:
    perms = list(st.session_state.get(f"perms_{uid}") or [])
    try:
        session.backend().set_access(session.business_id(), uid, permissions=perms)
        session.refresh_account()
        _say("ok", "Permissions saved.")
    except ERRORS as e:
        st.session_state[f"perms_{uid}"] = old
        _say("err", str(e))


def _remove(uid: str, label: str) -> None:
    try:
        session.backend().remove_member(session.business_id(), uid)
        session.refresh_account()
        _say("ok", f"Removed {label}.")
    except users.TeamError as e:
        _say("err", str(e))


def _add() -> None:
    email, role = st.session_state.get("team_add_email", ""), st.session_state.get("team_add_role", "viewer")
    try:
        session.backend().add_member(session.business_id(), email, role)
        _say("ok", f"Added {email.strip()} as {nice(role)}.")
        st.session_state.team_add_email = ""
    except users.TeamError as e:
        _say("err", str(e))


def render_team() -> None:
    biz = session.current_business()
    manage = session.can_manage_team()
    with st.container(key="card_team"):
        T.card_header(t("Team"), f"Who can see {biz['name']}"
                      + ("" if manage else ". Only owners and people who manage the team can change it."),
                      pill=f"{t('You')}: {nice(biz['role'])}")
        msg = st.session_state.pop("team_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])
        try:
            members = session.backend().list_team(session.business_id())
        except users.TeamError as e:
            st.error(str(e))
            return
        me = session.current_account().user_id
        for m in members:
            uid, label = m["user_id"], m["full_name"] or m["email"]
            perms = sorted(m.get("permissions") or [])
            c1, c2, c3, c4 = st.columns([2.2, 1.5, 3.2, 0.8], vertical_alignment="center")
            c1.markdown(f"**{T.esc(label)}**{' (you)' if uid == me else ''}<br>"
                        f"<span class='card-sub'>{T.esc(m['email'])}</span>", unsafe_allow_html=True)
            if manage:
                st.session_state.setdefault(f"role_{uid}", m["role"])
                c2.selectbox(t("Role"), BUSINESS_ROLES, key=f"role_{uid}", label_visibility="collapsed",
                             format_func=lambda r: f"{nice(r)} · {ROLE_HELP[r]}", on_change=_change_role,
                             args=(uid, m["role"]))
                st.session_state.setdefault(f"perms_{uid}", perms)
                c3.pills(t("Permissions"), PERMISSIONS, selection_mode="multi", key=f"perms_{uid}",
                         format_func=perm_label, label_visibility="collapsed", on_change=_change_perms,
                         args=(uid, perms), disabled=m["role"] == "owner",
                         help=t("Owners always have everything.") if m["role"] == "owner" else None)
                c4.button(t("Remove"), key=f"rm_{uid}", type="tertiary", on_click=_remove, args=(uid, label))
            else:
                c2.markdown(nice(m["role"]))
                c3.markdown(" · ".join(perm_label(p) for p in perms) or "<span class='card-sub'>"
                            + t("Sales data only") + "</span>", unsafe_allow_html=True)
        if manage:
            st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)
            with st.form("team_add", border=False):
                a, b = st.columns([2.4, 1.4])
                a.text_input(t("Email of someone with an account"), key="team_add_email",
                             placeholder="teammate@yourcafe.com")
                b.selectbox(t("Role"), BUSINESS_ROLES, index=2, key="team_add_role", format_func=nice)
                st.form_submit_button(t("Add to team"), on_click=_add, width="stretch")
            st.caption(t("Everyone at a location sees its sales data and can upload. A role sets starting "
                         "permissions; switch them per person. Owners always have every permission. To give "
                         "someone a new account, use Organisation below."))


def _set_app_role() -> None:
    uid, role = st.session_state.get("admin_user"), st.session_state.get("admin_role")
    try:
        session.backend().set_app_role(uid, role)
        _say("ok", f"App role set to {nice(role)}.")
    except users.TeamError as e:
        _say("err", str(e))


def render_admin() -> None:
    with st.container(key="card_admin"):
        T.card_header(t("Admin: all accounts"), t("App admins can see every business and manage any team"),
                      pill="Admin")
        try:
            people = session.backend().list_users()
        except users.TeamError as e:
            st.error(str(e))
            return
        df = pd.DataFrame(people)
        if not df.empty:
            show = df[["email", "full_name", "app_role", "businesses", "created_at"]].copy()
            show["app_role"] = show["app_role"].map(nice)
            show = show.rename(columns={"email": "Email", "full_name": "Name", "app_role": "App role",
                                        "businesses": "Businesses", "created_at": "Joined"})
            st.dataframe(show, hide_index=True, width="stretch", column_config={
                "Joined": st.column_config.DatetimeColumn(format="MMM D, YYYY"),
                "Businesses": st.column_config.NumberColumn(format="%d")})
        me = session.current_account().user_id
        others = {p["user_id"]: p["email"] for p in people if p["user_id"] != me}
        if others:
            a, b, c = st.columns([2.4, 1.2, 1], vertical_alignment="bottom")
            a.selectbox(t("Account"), list(others), format_func=others.get, key="admin_user")
            b.selectbox(t("App role"), APP_ROLES, key="admin_role", format_func=nice)
            c.button(t("Save"), key="admin_save", on_click=_set_app_role, width="stretch")
