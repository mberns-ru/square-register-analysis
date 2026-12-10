"""Organisation section of the Settings page: the organisation's people and locations, for its owners and admins.

Owners and admins of the selected location's organisation see everyone in it, change organisation roles, remove
people, give someone an account (email + temporary password, shown once) with access to chosen locations, add
locations and rename the organisation. The database enforces all of it (org admins can't touch org owners, nobody
changes their own role); this page only hides what you couldn't do anyway.
"""

from __future__ import annotations

import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from frontend.views.team import ERRORS, ROLE_HELP, perm_label
from services import auth
from utils.formatting import label as nice
from utils.security import BUSINESS_ROLES, ORG_ROLES, role_preset

ORG_ROLE_HELP = {"owner": "runs everything, incl. owners", "admin": "runs every location and its people",
                 "member": "only their locations"}


def current_org() -> dict | None:
    """{org_id, name, role} of the selected location's organisation, if the caller may manage it."""
    b = session.current_business()
    if not b or not b.get("org_id"):
        return None
    if b.get("org_role") in ("owner", "admin") or session.is_admin():
        return {"org_id": b["org_id"], "name": b.get("org_name") or "", "role": b.get("org_role")}
    return None


def org_locations(org_id: str) -> list[dict]:
    return [b for b in session.current_account().businesses if b.get("org_id") == org_id]


def _say(kind: str, text: str, password: str | None = None) -> None:
    st.session_state.org_msg = (kind, text, password)


def _done(kind: str, text: str, password: str | None = None) -> None:
    session.refresh_account()
    _say(kind, text, password)


# Callbacks -----------------------------------------------------------------------------------------------
def _set_org_role(org_id: str, uid: str, old: str) -> None:
    role = st.session_state[f"orgrole_{uid}"]
    try:
        session.backend().set_org_role(org_id, uid, role)
        _done("ok", f"Organisation role changed to {nice(role)}.")
    except ERRORS as e:
        st.session_state[f"orgrole_{uid}"] = old
        _say("err", str(e))


def _remove(org_id: str, uid: str, label: str) -> None:
    try:
        session.backend().remove_person(org_id, uid)
        _done("ok", f"Removed {label} from the organisation and all of its locations.")
    except ERRORS as e:
        _say("err", str(e))


def _chosen_locations(org_id: str) -> list[dict]:
    out = []
    for b in org_locations(org_id):
        bid = b["business_id"]
        if st.session_state.get(f"new_loc_{bid}"):
            role = st.session_state.get(f"new_role_{bid}", "viewer")
            out.append({"business_id": bid, "role": role, "permissions": None})
    return out


def _add_person(org_id: str) -> None:
    email = (st.session_state.get("new_email") or "").strip()
    name = (st.session_state.get("new_name") or "").strip()
    org_role = st.session_state.get("new_org_role", "member")
    locs = _chosen_locations(org_id)
    be, acct = session.backend(), session.current_account()
    org_name = next((b.get("org_name") for b in org_locations(org_id) if b.get("org_name")), "")
    invite = {"invited_by": acct.full_name or acct.email, "organisation": org_name,
              "redirect_to": session.confirmed_url()}
    try:
        new = be.create_account(acct, org_id, email, name, org_role, locs, invite=invite)
    except ERRORS as e:
        if "isn't set up" not in str(e):
            _say("err", str(e))
            return
        try:  # no secret key on this server: they can still be added if they already have an account
            be.add_person(org_id, email, org_role, locs)
        except ERRORS as e2:
            _say("err", f"{e2} Creating new accounts needs SUPABASE_SERVICE_ROLE_KEY on the server; until then, "
                        "ask them to sign up and add them here.")
            return
        _done("ok", f"Added {email} (they already had an account).")
        _clear_form(org_id)
        return
    _clear_form(org_id)
    if new.existing:
        _done("ok", f"{new.email} already had an account, so they were added. They sign in with their own password.")
    else:  # kept on screen until dismissed (a background refresh must not wipe it before it's copied)
        st.session_state.new_account_card = {"email": new.email, "password": new.temporary_password,
                                             "email_sent": new.email_sent}
        session.refresh_account()


def _clear_form(org_id: str) -> None:
    st.session_state.new_email = ""
    st.session_state.new_name = ""
    for b in org_locations(org_id):
        st.session_state.pop(f"new_loc_{b['business_id']}", None)


def _give_location(org_id: str, uid: str) -> None:
    bid = st.session_state.get(f"give_loc_{uid}")
    role = st.session_state.get(f"give_role_{uid}", "viewer")
    if not bid:
        return
    try:
        session.backend().give_location(org_id, uid, bid, role)
        _done("ok", f"Added to {next((b['name'] for b in org_locations(org_id) if b['business_id'] == bid), bid)}.")
    except ERRORS as e:
        _say("err", str(e))


def _add_location(org_id: str) -> None:
    name = (st.session_state.get("new_location") or "").strip()
    try:
        session.backend().create_location(session.current_account(), org_id, name)
        st.session_state.new_location = ""
        _done("ok", f"Location {name} added. Pick it in the sidebar to upload its data.")
    except (*ERRORS, auth.AuthError) as e:
        _say("err", str(e))


def _rename(org_id: str) -> None:
    name = (st.session_state.get("org_name") or "").strip()
    try:
        session.backend().rename_org(org_id, name)
        _done("ok", "Organisation renamed.")
    except ERRORS as e:
        _say("err", str(e))


def _dismiss_new_account() -> None:
    st.session_state.pop("new_account_card", None)


def _new_account_card() -> None:
    """The account just created, with its temporary password, until the person creating it clicks Done."""
    card = st.session_state.get("new_account_card")
    if not card:
        return
    with st.container(key="card_new_account", border=True):
        st.success(f"{t('Account created for')} {card['email']}.", icon=":material/person_add:")
        st.markdown(t("Temporary password (copy it with the button on the right):"))
        st.code(card["password"], language=None)
        if card.get("email_sent"):
            st.caption(t("We also emailed them a confirmation link. They must click it before they can sign in; the "
                         "email includes this password if your Supabase 'Confirm signup' template shows it. They "
                         "choose their own password after signing in."))
        else:
            st.caption(t("The confirmation email couldn't be sent, so share the password with them yourself. They "
                         "choose their own password after signing in."))
        st.button(t("Done, I've saved it"), key="new_account_done", on_click=_dismiss_new_account, type="primary")


# The section ---------------------------------------------------------------------------------------------
def render_org() -> None:
    org = current_org()
    if org is None:
        return
    org_id, me = org["org_id"], session.current_account().user_id
    with st.container(key="card_org"):
        T.card_header(t("Organisation"), t("Everyone in it and their access at each location"),
                      pill=f"{t('You')}: {nice(org['role'] or 'app admin')}")
        msg = st.session_state.pop("org_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])
            if msg[2]:
                st.code(msg[2], language=None)
        _new_account_card()
        try:
            people = session.backend().org_people(org_id)
        except ERRORS as e:
            st.error(str(e))
            return
        locations = org_locations(org_id)
        names = {b["business_id"]: b["name"] for b in locations}

        for p in people:
            uid, label = str(p["user_id"]), p.get("full_name") or p["email"]
            c1, c2, c3, c4 = st.columns([2.2, 1.6, 3.4, 0.8], vertical_alignment="center")
            c1.markdown(f"**{T.esc(label)}**{' (you)' if uid == me else ''}<br>"
                        f"<span class='card-sub'>{T.esc(p['email'])}</span>", unsafe_allow_html=True)
            editable = uid != me and (org["role"] == "owner" or session.is_admin() or p["org_role"] != "owner")
            if editable:
                st.session_state.setdefault(f"orgrole_{uid}", p["org_role"])
                c2.selectbox(t("Organisation role"), ORG_ROLES, key=f"orgrole_{uid}", label_visibility="collapsed",
                             format_func=lambda r: f"{nice(r)} · {ORG_ROLE_HELP[r]}", on_change=_set_org_role,
                             args=(org_id, uid, p["org_role"]))
                c4.button(t("Remove"), key=f"orgrm_{uid}", type="tertiary", on_click=_remove, args=(org_id, uid, label))
            else:
                c2.markdown(nice(p["org_role"]))
            where = [f"{T.esc(loc['name'])} ({nice(loc['role'])}: "
                     f"{', '.join(perm_label(x) for x in loc['permissions']) or t('sales data only')})"
                     for loc in p["locations"]]
            c3.markdown("<br>".join(where) if where else (
                f"<span class='card-sub'>{t('every location')}</span>" if p["org_role"] in ("owner", "admin") else
                f"<span class='card-sub'>{t('no locations yet')}</span>"), unsafe_allow_html=True)
            missing = [bid for bid in names if bid not in {loc["business_id"] for loc in p["locations"]}]
            if editable and p["org_role"] == "member" and missing:
                with c3.popover(t("Add to a location")):
                    st.selectbox(t("Location"), missing, format_func=names.get, key=f"give_loc_{uid}")
                    st.selectbox(t("Role"), BUSINESS_ROLES, index=2, key=f"give_role_{uid}",
                                 format_func=lambda r: f"{nice(r)} · {ROLE_HELP[r]}")
                    st.button(t("Add"), key=f"give_{uid}", on_click=_give_location, args=(org_id, uid))
        st.caption(t("Change someone's permission switches at a location in Team above (pick that location in "
                     "the sidebar)."))

    with st.container(key="card_org_add"):
        T.card_header(t("Add a person"), t("Creates an account with a temporary password, or adds someone who "
                                           "already has one"))
        with st.form("org_add", border=False):
            a, b, c = st.columns([2.2, 2, 1.4])
            a.text_input(t("Email"), key="new_email", placeholder="name@yourcafe.com")
            b.text_input(t("Full name"), key="new_name")
            roles = ORG_ROLES if org["role"] == "owner" or session.is_admin() else ("admin", "member")
            c.selectbox(t("Organisation role"), roles, index=len(roles) - 1, key="new_org_role",
                        format_func=lambda r: f"{nice(r)} · {ORG_ROLE_HELP[r]}")
            st.markdown(f"**{t('Locations')}** "
                        f"<span class='card-sub'>{t('(owners and admins of the organisation get every location)')}"
                        "</span>", unsafe_allow_html=True)
            for loc in locations:
                bid = loc["business_id"]
                x, y = st.columns([2.2, 3.4], vertical_alignment="center")
                x.checkbox(loc["name"], key=f"new_loc_{bid}")
                y.selectbox(t("Role"), BUSINESS_ROLES, index=2, key=f"new_role_{bid}", label_visibility="collapsed",
                            format_func=lambda r: f"{nice(r)} · {', '.join(perm_label(p) for p in role_preset(r))}")
            st.form_submit_button(t("Add person"), type="primary", on_click=_add_person, args=(org_id,),
                                  width="stretch")
        st.caption(t("Everyone at a location sees its sales data and can upload. Switch other permissions per "
                     "person in Team."))

    left, right = st.columns(2, gap="medium")
    with left, st.container(key="card_org_locations"):
        T.card_header(t("Locations"), f"{len(locations)} in {org['name']}")
        st.markdown("<br>".join(T.esc(b["name"]) for b in locations), unsafe_allow_html=True)
        with st.form("org_loc", border=False):
            st.text_input(t("New location name"), key="new_location", placeholder="Campus Cafe")
            st.form_submit_button(t("Add location"), on_click=_add_location, args=(org_id,), width="stretch")
    with right, st.container(key="card_org_name"):
        T.card_header(t("Organisation name"), t("Shown to everyone in it"))
        with st.form("org_rename", border=False):
            st.text_input(t("Name"), value=org["name"], key="org_name")
            st.form_submit_button(t("Rename"), on_click=_rename, args=(org_id,), width="stretch")


# Account: change password --------------------------------------------------------------------------------
def _change_password() -> None:
    acct = session.current_account()
    try:
        session.backend().change_password(acct, st.session_state.get("pw_new", ""), st.session_state.get("pw_confirm", ""))
        st.session_state.pw_msg = ("ok", "Password changed.")
    except auth.AuthError as e:
        st.session_state.pw_msg = ("err", str(e))
    st.session_state.pw_new = st.session_state.pw_confirm = ""


def render_account() -> None:
    acct = session.current_account()
    with st.container(key="card_account"):
        T.card_header(t("Your account"), acct.email,
                      pill=t("temporary password") if acct.must_change_password else None)
        msg = st.session_state.pop("pw_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])
        if acct.must_change_password:
            st.warning(t("You're signed in with a temporary password. Choose your own below."))
        with st.form("pw_form", border=False):
            a, b = st.columns(2)
            a.text_input(t("New password"), type="password", key="pw_new")
            b.text_input(t("Confirm new password"), type="password", key="pw_confirm")
            st.form_submit_button(t("Change password"), on_click=_change_password, width="stretch")

