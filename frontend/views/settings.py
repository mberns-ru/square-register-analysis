"""Settings: your account, team, organisation and (app admins) every account on top; language and colours at the
bottom, kept compact."""

from __future__ import annotations

import re

import streamlit as st

from frontend import session
from frontend import theme as T
from frontend import i18n
from frontend.i18n import t

HEX = re.compile(r"^#?[0-9A-Fa-f]{6}$")
FIELDS = [("primary", "Primary", "Sidebar highlights, buttons, main chart series"),
          ("accent", "Accent", "Second chart series, best days, warnings"),
          ("canvas", "Background", "The page behind the cards"),
          ("sidebar", "Sidebar", "The navigation rail")]


def apply_query_params() -> None:
    """Apply a scheme passed in the URL (?theme=Ocean, or ?theme=custom&primary=1F6FB2&...) once per session."""
    if st.session_state.get("_theme_from_url_done"):
        return
    st.session_state._theme_from_url_done = True
    qp = st.query_params
    name = qp.get("theme")
    if not name:
        return
    match = next((p for p in T.PRESETS if p.lower() == name.lower()), None)
    if match:
        set_scheme(match, **T.PRESETS[match])
    elif name.lower() == "custom":
        vals = {k: qp.get(k, "") for k, _, _ in FIELDS}
        if all(HEX.match(v or "") for v in vals.values()):
            set_scheme("Custom", **{k: "#" + v.lstrip("#").upper() for k, v in vals.items()})


def set_scheme(preset: str, primary: str, accent: str, canvas: str, sidebar: str) -> None:
    st.session_state.color_scheme = {"preset": preset, "primary": primary, "accent": accent,
                                     "canvas": canvas, "sidebar": sidebar}


def _share_query(cfg: dict) -> str:
    if cfg["preset"] in T.PRESETS:
        return f"?theme={cfg['preset'].lower()}"
    return "?theme=custom&" + "&".join(f"{k}={cfg[k].lstrip('#')}" for k, _, _ in FIELDS)


def _swatches(cfg: dict) -> str:
    dots = "".join(f'<span style="display:inline-block;width:22px;height:22px;border-radius:50%;'
                   f'background:{cfg[k]};border:2px solid #fff;box-shadow:0 0 0 1px rgba(0,0,0,.08);'
                   f'margin-right:-6px"></span>' for k in ("sidebar", "primary", "accent", "canvas"))
    return f'<div style="margin:4px 0 10px 0">{dots}</div>'


def render(ctx=None) -> None:
    signed_in = session.using_database()
    T.page_header(t("Settings"), t("Your account, your team and how the app looks") if signed_in
                  else t("How the app looks"))
    if signed_in:  # account, team, organisation, and for app admins every account
        from frontend.views import organisation, team
        organisation.render_account()
        team.render_team()
        organisation.render_org()
        if session.is_admin():
            team.render_admin()
    _appearance()


def _appearance() -> None:
    """Language and colours, kept compact at the bottom."""
    cur = T.scheme()
    with st.container(key="card_appearance"):
        T.card_header(t("Appearance"), t("Language and colours, for this browser session"))
        lang_col, theme_col = st.columns([1, 2.2], gap="large")
        with lang_col:
            codes = list(i18n.LANGUAGES)
            choice = st.selectbox(t("Language"), codes, index=codes.index(i18n.lang()),
                                  format_func=i18n.LANGUAGES.get, key="lang_pick")
            if choice != i18n.lang():
                i18n.set_lang(choice)
                st.rerun()
        with theme_col:
            st.markdown(f'<p style="font-size:.88rem;margin:0 0 6px 0">{t("Color scheme")}</p>',
                        unsafe_allow_html=True)
            cols = st.columns(len(T.PRESETS), gap="small")
            for col, (name, cfg) in zip(cols, T.PRESETS.items()):
                with col, st.container(key=f"scheme_{name}"):
                    active = cur["preset"] == name
                    st.markdown(_swatches(cfg), unsafe_allow_html=True)
                    if st.button(name, key=f"use_{name}", width="stretch",
                                 type="primary" if active else "secondary", disabled=active,
                                 help=t("In use") if active else None):
                        set_scheme(name, **cfg)
                        st.rerun()

        with st.expander(t("Custom colors"), icon=":material/palette:"):
            picked = {}
            pcols = st.columns(len(FIELDS))
            for c, (k, label, help_) in zip(pcols, FIELDS):
                picked[k] = c.color_picker(label, cur[k], key=f"pick_{k}_{cur['preset']}", help=help_)
            changed = any(picked[k].upper() != cur[k].upper() for k, _, _ in FIELDS)
            b1, b2, _ = st.columns([1, 1, 2])
            if b1.button(t("Apply custom colors"), width="stretch", disabled=not changed):
                set_scheme("Custom", **{k: v.upper() for k, v in picked.items()})
                st.rerun()
            if b2.button(t("Reset to default"), type="secondary", width="stretch",
                         disabled=cur["preset"] == T.DEFAULT_PRESET):
                set_scheme(T.DEFAULT_PRESET, **T.PRESETS[T.DEFAULT_PRESET])
                st.rerun()
            if T.luminance(picked["sidebar"]) > 0.45:
                st.caption(t("Light sidebar: navigation text switches to dark automatically."))
        st.caption(f"{t('To keep these after closing the browser, bookmark the app with this added to its address:')} "
                   f"`{_share_query(cur)}&lang={i18n.lang()}`")
