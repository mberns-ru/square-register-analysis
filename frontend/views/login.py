"""Sign in / create account / reset password, plus the first-business screen."""

from __future__ import annotations

import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from utils.formatting import label as nice
from services import auth

MODES = {"signin": "Sign in", "signup": "Create account"}


def _hide_sidebar() -> None:
    st.markdown("""<style>
section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebarNav"] { display: none !important; }
.block-container { max-width: 1120px !important; padding-top: 3.2rem !important; }
</style>""", unsafe_allow_html=True)


def _hero() -> None:
    c = T.palette()
    st.markdown(f"""
<div style="background: linear-gradient(150deg, {c['SIDEBAR']} 0%, {c['INDIGO']} 60%, {T.mix(c['INDIGO'], c['ORANGE'], .35)} 130%);
            border-radius: 24px; padding: 34px 34px 28px 34px; color: #fff; min-height: 560px; position: relative; overflow: hidden;">
  <div style="display:flex;align-items:center;gap:10px">
    <img src="{T.mark_data_uri()}" alt="" style="width:52px;height:52px;border-radius:14px;
         box-shadow:0 4px 14px rgba(0,0,0,.18)">
    <div><div style="font-weight:700;font-size:1.15rem;line-height:1.15">{T.APP_NAME}</div>
         <div style="font-size:.75rem;opacity:.8">by Databased</div></div>
  </div>
  <div style="font-size:2rem;font-weight:600;line-height:1.2;margin:56px 0 14px 0">Your Square sales,<br>finally explained.</div>
  <div style="opacity:.88;font-size:.95rem;max-width:400px">Upload your monthly exports and see sales, profit, refunds
    and forecasts in one place. Ask questions in plain language.</div>
  <div style="margin-top:34px;display:flex;flex-direction:column;gap:12px;font-size:.88rem">
    <div>✓&nbsp; Sales, expenses and profit in one view</div>
    <div>✓&nbsp; Items that sell well but earn little, flagged</div>
    <div>✓&nbsp; An AI analyst that shows its numbers</div>
  </div>
  <div style="position:absolute;left:34px;right:34px;bottom:28px;display:flex;gap:12px">
    <div style="flex:1;background:rgba(255,255,255,.14);border-radius:16px;padding:12px 14px">
      <div style="font-size:.7rem;opacity:.8">Net sales</div><div style="font-size:1.25rem;font-weight:600">↑ $18,240</div></div>
    <div style="flex:1;background:rgba(255,255,255,.14);border-radius:16px;padding:12px 14px">
      <div style="font-size:.7rem;opacity:.8">Best day</div><div style="font-size:1.25rem;font-weight:600">Sat</div></div>
    <div style="flex:1;background:rgba(255,255,255,.14);border-radius:16px;padding:12px 14px">
      <div style="font-size:.7rem;opacity:.8">Margin</div><div style="font-size:1.25rem;font-weight:600">18%</div></div>
  </div>
</div>""", unsafe_allow_html=True)


def _error(e: Exception) -> None:
    st.error(str(e), icon=":material/error:")


def _go_signup(email: str = "") -> None:
    st.session_state.auth_mode = "signup"
    if email:
        st.session_state.su_email = email.strip()
    st.session_state.pop("si_no_account", None)


def _do_signin() -> None:
    """Sign in (the form's callback). It runs before the page is drawn, so a successful sign-in opens the app
    straight away, with no half-drawn copy of this form left behind (which showed as a second, faded form)."""
    email, pw = st.session_state.get("si_email", ""), st.session_state.get("si_pw", "")
    try:
        session.sign_in(email, pw)
        st.session_state.pop("si_no_account", None)
    except auth.AuthError as e:
        st.session_state.si_error = str(e)
        # Most often this means there's no account yet: offer to create one with the same email.
        st.session_state.si_no_account = email.strip() if "don't match" in str(e) else None


def _signin() -> None:
    with st.form("signin_form", border=False):
        st.text_input(t("Email"), placeholder="you@yourcafe.com", key="si_email")
        st.text_input(t("Password"), type="password", key="si_pw")
        st.form_submit_button(t("Sign in"), width="stretch", on_click=_do_signin)
    if problem := st.session_state.pop("si_error", None):
        st.error(problem, icon=":material/error:")
    missing = st.session_state.get("si_no_account")
    if missing:
        st.button(f"New here? Create an account for {missing}", key="si_to_signup", width="stretch",
                  type="secondary", on_click=_go_signup, args=(missing,))
    c1, c2 = st.columns(2)
    if c1.button(t("Forgot your password?"), type="tertiary", key="to_reset"):
        st.session_state.auth_mode = "reset"
        st.rerun()
    if not missing:
        c2.button(t("New here? Create an account"), type="tertiary", key="si_new", on_click=_go_signup)


def _do_signup() -> None:
    """Create the account (the form's callback, for the same reason as _do_signin)."""
    g = st.session_state.get
    email = g("su_email", "")
    try:
        acct = session.sign_up(email, g("su_pw", ""), g("su_pw2", ""), g("su_name", ""), g("su_biz", ""))
    except auth.AuthError as e:
        st.session_state.su_error = str(e)
        return
    if acct is None:  # Supabase asks them to confirm their email first
        st.session_state.auth_notice = (f"Almost done! We sent a confirmation link to {email.strip()}. "
                                        f"Click it, then sign in here.")
        st.session_state.auth_mode = "signin"
        st.session_state.si_email = email.strip()


def _signup() -> None:
    with st.form("signup_form", border=False):
        a, b = st.columns(2)
        a.text_input(t("Your name"), placeholder="Sam Rivera", key="su_name")
        b.text_input(t("Business name"), placeholder="Maple Street Coffee", key="su_biz")
        st.text_input(t("Email"), placeholder="you@yourcafe.com", key="su_email")
        a, b = st.columns(2)
        a.text_input(t("Password"), type="password", key="su_pw", help=f"At least {auth.MIN_PASSWORD} characters")
        b.text_input(t("Confirm password"), type="password", key="su_pw2")
        st.form_submit_button(t("Create account"), width="stretch", on_click=_do_signup)
    if problem := st.session_state.pop("su_error", None):
        st.error(problem, icon=":material/error:")
    st.markdown('<p class="card-sub" style="text-align:center;margin-top:6px">Your data is private to your '
                'business. Teammates can be added later.</p>',
                unsafe_allow_html=True)


def _reset() -> None:
    T.card_header(t("Reset your password"), t("We'll email you a 6-digit code."))
    sent = st.session_state.get("reset_sent_to")
    if not sent:
        with st.form("reset_send", border=False):
            email = st.text_input(t("Email"), value=st.session_state.get("si_email", ""), key="rs_email")
            go = st.form_submit_button(t("Email me a code"), width="stretch")
        if go:
            try:
                session.send_reset_code(email)
                st.session_state.reset_sent_to = email.strip().lower()
                st.rerun()
            except auth.AuthError as e:
                _error(e)
    else:
        st.info(f"If {sent} has an account, a code is on its way.", icon=":material/mail:")
        with st.form("reset_verify", border=False):
            code = st.text_input(t("6-digit code"), max_chars=10, key="rs_code")
            a, b = st.columns(2)
            pw = a.text_input(t("New password"), type="password", key="rs_pw")
            pw2 = b.text_input(t("Confirm new password"), type="password", key="rs_pw2")
            go = st.form_submit_button(t("Set new password and sign in"), width="stretch")
        if go:
            try:
                session.reset_password(sent, code, pw, pw2)
                st.session_state.pop("reset_sent_to", None)
                st.rerun()
            except auth.AuthError as e:
                _error(e)
    if st.button(t("← Back to sign in"), type="tertiary", key="reset_back"):
        st.session_state.pop("reset_sent_to", None)
        st.session_state.auth_mode = "signin"
        st.rerun()


def _confirmation_landing() -> None:
    """Back from the email confirmation link: say so on the sign-in page. Supabase adds ?error_description=... when
    the link didn't work (e.g. it expired or was already used)."""
    qp = st.query_params
    if qp.get("confirmed"):
        problem = qp.get("error_description") or qp.get("error")
        if problem:
            st.session_state.auth_error = (t("That confirmation link didn't work") + f" ({problem}). "
                                           + t("It may have expired or been used already: sign in, or create the "
                                               "account again to get a new link."))
        else:
            st.session_state.auth_notice = t("Your email is confirmed. Sign in below to get started.")
        st.session_state.auth_mode = "signin"
        for k in ("confirmed", "error", "error_code", "error_description", "code"):
            qp.pop(k, None)


def render() -> None:
    _hide_sidebar()
    _confirmation_landing()
    st.session_state.setdefault("auth_mode", "signin")
    left, right = st.columns([1.05, 1], gap="large")
    with left:
        _hero()
    with right, st.container(key="card_auth"):
        mode = st.session_state.auth_mode
        if mode == "reset":
            _reset()
            return
        st.markdown(f'<p style="font-size:1.45rem;font-weight:600;margin:4px 0 2px 0;color:{T.INK}">'
                    f'{"Welcome back" if mode == "signin" else "Create your account"}</p>'
                    f'<p class="card-sub" style="margin-bottom:14px">'
                    f'{"Sign in to see your dashboard." if mode == "signin" else "Set up your business in a minute."}'
                    f'</p>', unsafe_allow_html=True)
        def _switch():
            if st.session_state.auth_seg:  # clicking the selected option again clears it; ignore that
                st.session_state.auth_mode = st.session_state.auth_seg
        st.session_state.auth_seg = mode
        st.segmented_control("Mode", list(MODES), format_func=MODES.get, label_visibility="collapsed",
                             key="auth_seg", on_change=_switch, width="stretch")
        notice = st.session_state.pop("auth_notice", None)
        if notice:
            st.success(notice, icon=":material/mark_email_read:")
        if problem := st.session_state.pop("auth_error", None):
            st.error(problem, icon=":material/link_off:")
        _signin() if mode == "signin" else _signup()
    with right:
        from frontend.views import legal
        legal.footer_links()


def render_first_business() -> None:
    """Shown to a signed-in user who doesn't belong to any business yet."""
    _hide_sidebar()
    acct = session.current_account()
    _, mid, _ = st.columns([1, 1.3, 1])
    with mid, st.container(key="card_firstbiz"):
        T.card_header(f"Welcome{', ' + acct.full_name.split()[0] if acct.full_name else ''}!",
                      t("Name your business to set up your dashboard."))
        with st.form("first_biz", border=False):
            name = st.text_input(t("Business name"), placeholder="Maple Street Coffee")
            go = st.form_submit_button(t("Create business"), width="stretch")
        if go:
            try:
                session.create_business(name)
                st.rerun()
            except auth.AuthError as e:
                _error(e)
        from frontend.views import legal
        legal.footer_links()
        if st.button(t("Sign out"), type="tertiary"):
            session.sign_out()
            st.rerun()


def _switch_business(bid: str) -> None:
    st.session_state.business_id = bid


def sidebar_account() -> None:
    """Bottom of the sidebar: who's signed in and their role here, a menu to switch business when they have more
    than one, and sign out. (The business's name is at the top, next to the logo.)"""
    acct = session.current_account()
    if acct is None:
        return
    with st.sidebar, st.container(key="sb_account"):
        initials = "".join(w[0] for w in (acct.full_name or acct.email).split()[:2]).upper()
        biz = session.current_business()
        st.markdown(
            f'<div class="sb-who">'
            f'<div style="flex:0 0 32px;width:32px;height:32px;border-radius:50%;background:#fff;color:{T.INDIGO};'
            f'font-weight:600;display:flex;align-items:center;justify-content:center;font-size:.76rem">'
            f'{T.esc(initials)}</div>'
            f'<div style="line-height:1.25;min-width:0"><div style="font-weight:600;font-size:.86rem;'
            f'white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{T.esc(acct.full_name or acct.email)}</div>'
            f'<div style="font-size:.72rem;opacity:.85">{T.esc(nice(biz["role"])) if biz else ""}</div></div></div>',
            unsafe_allow_html=True)
        with st.container(horizontal=True, gap="small"):
            if len(acct.businesses) > 1:
                with st.popover(t("Switch business"), icon=":material/swap_horiz:", width="stretch"):
                    for other in acct.businesses:
                        mine = other["business_id"] == (biz or {}).get("business_id")
                        st.button(("✓ " if mine else "") + other["name"], key=f"biz_{other['business_id']}",
                                  width="stretch", disabled=mine, on_click=_switch_business,
                                  args=(other["business_id"],))
                signed_out = st.button("", key="sign_out", type="secondary", icon=":material/logout:",
                                       help=t("Sign out"))
            else:
                signed_out = st.button(t("Sign out"), key="sign_out", type="secondary", width="stretch",
                                       icon=":material/logout:")
        if signed_out:
            session.sign_out()
            st.rerun()


def loading_data() -> None:
    """Shown in place of a page while the business's data loads in the background; checks every second and
    shows the page as soon as the data is here."""
    T.page_header(dashboard_title(), t("Loading your sales data…"))
    with st.container(key="card_loading"):
        T.card_header(t("Getting your numbers ready"),
                      t("This takes a few seconds for a big history. Settings work meanwhile."))
        st.markdown('<div class="skeleton"></div><div class="skeleton short"></div>', unsafe_allow_html=True)

    @st.fragment(run_every=1.0)
    def _wait():
        job = session.load_job()
        if job is None or job.finished:
            st.rerun()  # the whole app, now with the data
    _wait()


def dashboard_title() -> str:
    """"<Business name> Dashboard" when signed in; "Dashboard" in local mode."""
    b = session.current_business() if session.using_database() else None
    return f"{b['name']} {t('Dashboard')}" if b else t("Dashboard")


def upload_progress() -> None:
    """While exports are saving in the background: a progress bar that updates itself, then a reload of the
    app's data once the save is done. Everything else keeps working meanwhile."""
    if session.upload_job() is None:
        return

    @st.fragment(run_every=1.5)
    def _bar():
        job = session.upload_job()
        if job is None:
            return
        if session.upload_progress():
            st.rerun()  # the whole app, now with the new rows
        st.progress(job.done / max(job.total, 1),
                    text=f"Saving {job.done + 1 if job.current else job.done} of {job.total}: {job.current or ''}")
        st.caption(t("You can keep using the app while this saves."))
    _bar()


def upload_summary(results) -> None:
    """What the last upload saved, under the Data panel's uploaders (signed in only)."""
    if not results:
        return
    ok = [r for r in results if r.error is None]
    saved, rejected = sum(r.saved for r in ok), sum(r.rejected for r in ok)
    replaced = sum(r.replaced for r in ok)
    if ok:
        st.success(f"Saved {len(ok)} file{'s' if len(ok) != 1 else ''}: {saved:,} rows"
                   + (f", {rejected:,} skipped" if rejected else "")
                   + (f". {replaced} replaced an earlier upload of the same month." if replaced else "."),
                   icon=":material/cloud_done:")
        reasons: dict[str, int] = {}
        for r in ok:
            for why, n in (getattr(r, "reasons", None) or {}).items():
                reasons[why] = reasons.get(why, 0) + n
        if rejected:
            with st.expander(f"Why {rejected:,} row{'s were' if rejected != 1 else ' was'} skipped",
                             icon=":material/info:"):
                if reasons:
                    for why, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
                        st.markdown(f"- **{n:,}** · " + why.replace("$", "\\$").replace("*", "\\*"))
                else:
                    st.caption("Rows the app couldn't read (for example a missing date or item name).")
    for r in results:
        if r.error:
            msg = ("You can't upload to this business." if "row-level security" in r.error
                   else r.error)
            st.error(f"{r.file_name}: {msg}", icon=":material/error:")
