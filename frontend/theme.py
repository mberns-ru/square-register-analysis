"""Visual theme: soft lavender canvas, white rounded cards, indigo + orange accents."""

from __future__ import annotations

import base64
import functools
import tempfile
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from utils.colors import best_text, luminance, mix, readable, rgba  # noqa: F401  (T.mix etc. used by pages)
from utils.formatting import esc
from frontend.i18n import money  # noqa: F401  (T.money: dollars in the session's language)
from utils.money import pct_change as pct  # noqa: F401  (T.pct)

# Palette ---------------------------------------------------------------------
# Colors are per browser session (users can change them on the Settings page), so the uppercase names below
# (T.INDIGO, T.ORANGE, ...) are resolved on access by the module-level __getattr__ at the bottom of this file.
# INDIGO is the primary color and ORANGE the accent, whatever hue the chosen scheme uses.

PRESETS: dict[str, dict[str, str]] = {
    "Lavender": {"primary": "#5B5BD6", "accent": "#EE8A4E", "canvas": "#E6EAFB", "sidebar": "#5B5BD6"},
    "Ocean": {"primary": "#1F6FB2", "accent": "#20A99B", "canvas": "#E3EDF6", "sidebar": "#17507F"},
    "Forest": {"primary": "#2F7D5B", "accent": "#E0A33B", "canvas": "#E7EFE9", "sidebar": "#245F45"},
    "Sunset": {"primary": "#D2475E", "accent": "#F0A03C", "canvas": "#FBECE8", "sidebar": "#B23A4F"},
    "Plum": {"primary": "#7B3FA0", "accent": "#E4718F", "canvas": "#F0E8F6", "sidebar": "#6A3290"},
    "Graphite": {"primary": "#3D4451", "accent": "#3E86F5", "canvas": "#ECEEF1", "sidebar": "#2A2F38"},
}
DEFAULT_PRESET = "Lavender"


def build_palette(primary: str, accent: str, canvas: str, sidebar: str) -> dict:
    p = {
        "INDIGO": primary,
        "INDIGO_DARK": mix(primary, "#000000", 0.15),
        "LAVENDER": mix(primary, "#FFFFFF", 0.5),
        "LAVENDER_SOFT": mix(primary, "#FFFFFF", 0.82),
        "TINT": mix(primary, "#FFFFFF", 0.93),
        "ORANGE": accent,
        "PEACH": mix(accent, "#FFFFFF", 0.45),
        "ACCENT_TINT": mix(accent, "#FFFFFF", 0.9),
        "CANVAS": canvas,
        "CARD": "#FFFFFF",
        "INK": mix(primary, "#1A1A1A", 0.8),
        "MUTED": mix(primary, "#8A8A8A", 0.8),
        "GRID": mix(primary, "#FFFFFF", 0.91),
        "LINE": mix(primary, "#FFFFFF", 0.82),
        "NEUTRAL": mix(mix(primary, "#888888", 0.7), "#FFFFFF", 0.55),
        "GOOD": "#3BA776",
        "BAD": "#E0644A",
        "SIDEBAR": sidebar,
    }
    # Text must stay readable (WCAG 4.5:1) whatever colors a scheme picks: adjust the derived colors until it is.
    p["INDIGO"] = readable(primary, ["#FFFFFF", p["TINT"]])        # white button text on it; it as text on tints
    p["INDIGO_DARK"] = mix(p["INDIGO"], "#000000", 0.15)
    p["MUTED"] = readable(p["MUTED"], [canvas, p["TINT"], "#FFFFFF"])  # captions on cards, page and disabled buttons
    p["INK"] = readable(p["INK"], [canvas, p["TINT"], "#FFFFFF"], target=7)
    light_sidebar = luminance(sidebar) > 0.45
    p["SB_TEXT"] = best_text(sidebar, "#F6F6FF", p["INK"])
    light_text = p["SB_TEXT"] == "#F6F6FF"
    # Buttons and the account card on the rail: a shade of the rail that keeps the rail's text readable
    p["SB_BTN"] = readable(mix(sidebar, "#000000" if light_text else "#FFFFFF", 0.12), [p["SB_TEXT"]],
                           toward="#000000" if light_text else "#FFFFFF")
    p["SB_CARD"] = readable(mix(sidebar, "#000000" if light_text else "#FFFFFF", 0.08), [p["SB_TEXT"]],
                            toward="#000000" if light_text else "#FFFFFF")
    p["SB_ACTIVE_BG"] = p["INDIGO"] if light_sidebar else "#FFFFFF"
    p["SB_ACTIVE_TEXT"] = "#FFFFFF" if light_sidebar else readable(primary, ["#FFFFFF"])
    p["SB_HOVER"] = "rgba(0,0,0,.06)" if light_sidebar else "rgba(255,255,255,.12)"
    p["SB_LINE"] = "rgba(0,0,0,.15)" if light_sidebar else "rgba(255,255,255,.25)"
    p["SERIES"] = [primary, accent, p["LAVENDER"], p["PEACH"], "#7FC8C2", "#C9A4E6", "#9AA0B8"]
    return p


def scheme() -> dict:
    """The current session's color settings: preset name + four base colors."""
    try:
        cfg = st.session_state.get("color_scheme")
    except Exception:  # noqa: BLE001  (outside a Streamlit run)
        cfg = None
    return cfg or {"preset": DEFAULT_PRESET, **PRESETS[DEFAULT_PRESET]}


def palette() -> dict:
    cfg = scheme()
    key = (cfg["primary"], cfg["accent"], cfg["canvas"], cfg["sidebar"])
    cache = _PALETTE_CACHE.get(key)
    if cache is None:
        cache = _PALETTE_CACHE[key] = build_palette(*key)
    return cache


_PALETTE_CACHE: dict[tuple, dict] = {}


def __getattr__(name: str):
    pal = palette()
    if name in pal:
        return pal[name]
    raise AttributeError(name)


def css() -> str:
    c = palette()
    INDIGO, INDIGO_DARK, LAVENDER, LAVENDER_SOFT, ORANGE = (c[k] for k in
                                                            ("INDIGO", "INDIGO_DARK", "LAVENDER", "LAVENDER_SOFT", "ORANGE"))
    CANVAS, CARD, INK, MUTED, GOOD, BAD = (c[k] for k in ("CANVAS", "CARD", "INK", "MUTED", "GOOD", "BAD"))
    TINT, LINE, SIDEBAR, ACCENT_TINT = c["TINT"], c["LINE"], c["SIDEBAR"], c["ACCENT_TINT"]
    SB_TEXT, SB_ACTIVE_BG, SB_ACTIVE_TEXT, SB_HOVER, SB_LINE = (c[k] for k in
                                                                ("SB_TEXT", "SB_ACTIVE_BG", "SB_ACTIVE_TEXT", "SB_HOVER", "SB_LINE"))
    SB_BTN, SB_CARD = c["SB_BTN"], c["SB_CARD"]
    SHADOW = rgba(INDIGO, 0.08)
    return f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap');

html, body, [class*="css"], .stApp, .stMarkdown, button, input, textarea, select {{
  font-family: 'Poppins', system-ui, sans-serif !important;
}}
.stApp {{ background: {CANVAS}; color: {INK}; }}
header[data-testid="stHeader"] {{ background: transparent; }}
.block-container {{ padding-top: 1.6rem; padding-bottom: 2rem; max-width: 1500px; }}
h1, h2, h3, h4 {{ color: {INK}; font-weight: 600; letter-spacing: -0.01em; }}

/* Sidebar: solid indigo rail */
section[data-testid="stSidebar"] {{ background: {SIDEBAR}; }}
section[data-testid="stSidebar"] * {{ color: {SB_TEXT}; }}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a {{
  border-radius: 12px; padding: 6px 10px; margin: 2px 4px;
}}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a:hover {{ background: {SB_HOVER}; }}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a[aria-current="page"] {{
  background: {SB_ACTIVE_BG};
}}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a[aria-current="page"] * {{ color: {SB_ACTIVE_TEXT} !important; }}
section[data-testid="stSidebar"] input, section[data-testid="stSidebar"] [data-baseweb="select"] > div,
section[data-testid="stSidebar"] [data-baseweb="input"] {{
  background: rgba(255,255,255,.14) !important; border-color: {SB_LINE} !important;
}}
section[data-testid="stSidebar"] [data-baseweb="select"] > div,
section[data-testid="stSidebar"] .stSelectbox input, section[data-testid="stSidebar"] .stDateInput input {{
  background: #fff !important; color: {INK} !important; -webkit-text-fill-color: {INK} !important; }}
section[data-testid="stSidebar"] .stSelectbox svg {{ color: {INK} !important; }}
section[data-testid="stSidebar"] [data-baseweb="select"] * {{ color: {INK} !important; }}
div[class*="st-key-cal_"] button {{ background: transparent !important; color: {ORANGE} !important; font-size: 1.3rem; padding: 0 .4rem; min-height: 0; }}
div[class*="st-key-cal_"] button:disabled {{ color: {LINE} !important; }}
section[data-testid="stSidebar"] img[data-testid="stSidebarLogo"] {{ height: 3rem !important; width: auto; max-width: 100%; }}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {{
  background: rgba(255,255,255,.10); border: 1px dashed {SB_LINE};
}}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button {{ background: #fff; }}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button * {{ color: {INDIGO} !important; }}
section[data-testid="stSidebar"] [data-testid="stExpander"] details {{
  border: 1px solid {SB_LINE}; border-radius: 12px; background: rgba(255,255,255,.06);
}}
section[data-testid="stSidebar"] [data-testid="stExpander"] summary {{ background: transparent !important; }}
section[data-testid="stSidebar"] [data-testid="stAlert"] * {{ color: {INK} !important; }}
section[data-testid="stSidebar"] [data-testid="stFileChipName"],
section[data-testid="stSidebar"] [data-testid="stFileChipName"] *,
section[data-testid="stSidebar"] [data-testid="stFileChipName"] ~ * {{ color: {INK} !important; }}
section[data-testid="stSidebar"] hr {{ border-color: {SB_LINE}; }}
/* Menus opened from the sidebar (e.g. Switch business): the button matches the sidebar's own buttons */
section[data-testid="stSidebar"] [data-testid="stPopover"] button {{
  background: {SB_BTN} !important; border: 1px solid {SB_LINE} !important; border-radius: 999px; }}
section[data-testid="stSidebar"] [data-testid="stPopover"] button * {{ color: {SB_TEXT} !important; }}
section[data-testid="stSidebar"] [data-testid="stPopover"] button:hover {{ background: {SB_HOVER} !important; }}
/* Every button on the rail, icon-only ones included (e.g. sign out): the rail's shade, the rail's text color */
section[data-testid="stSidebar"] button[data-testid^="stBaseButton"] {{
  background: {SB_BTN} !important; border: 1px solid {SB_LINE} !important; border-radius: 999px !important; }}
section[data-testid="stSidebar"] button[data-testid^="stBaseButton"] *,
section[data-testid="stSidebar"] button[data-testid^="stBaseButton"] svg {{ color: {SB_TEXT} !important;
  fill: currentColor; }}
section[data-testid="stSidebar"] button[data-testid^="stBaseButton"]:hover {{ background: {SB_HOVER} !important; }}
section[data-testid="stSidebar"] div.st-key-sign_out button {{ min-width: 46px; }}

/* Cards: any container whose key starts with "card" */
div[class*="st-key-card"] {{
  background: {CARD}; border-radius: 20px; padding: 18px 20px 14px 20px;
  box-shadow: 0 6px 22px {SHADOW};
}}
div[class*="st-key-card"] [data-testid="stPlotlyChart"] {{ margin-bottom: -6px; }}
div.st-key-analyst_thread .stPlotlyChart .main-svg {{ background: transparent !important; }}
section[data-testid="stSidebar"] .stButton > button[kind="secondary"] {{
  background: {SB_BTN} !important; border: 1px solid {SB_LINE} !important; }}
section[data-testid="stSidebar"] .stButton > button[kind="secondary"] * {{ color: {SB_TEXT} !important; }}
div.st-key-sb_account {{ background: {SB_CARD}; border: 1px solid {SB_LINE}; border-radius: 14px;
                         padding: 14px; gap: 12px; }}
div.st-key-sb_account .sb-who {{ display: flex; align-items: center; gap: 12px; padding: 0 4px; }}
/* The account card sits at the bottom of the sidebar, under the page tabs */
[data-testid="stSidebarContent"] {{ display: flex; flex-direction: column; min-height: 100%; }}
[data-testid="stSidebarUserContent"] {{ margin-top: auto; }}
/* Streamlit pulls markdown up by 1rem to cancel a paragraph's margin; this row has none, so undo it */
div.st-key-sb_account [data-testid="stMarkdownContainer"]:has(.sb-who) {{ margin-bottom: 0; }}
.or-divider {{ display: flex; align-items: center; gap: 10px; color: {MUTED}; font-size: .74rem; margin: 14px 0 4px 0; }}
.or-divider::before, .or-divider::after {{ content: ""; flex: 1; height: 1px; background: {LINE}; }}
div.st-key-card_auth {{ padding: 30px 32px 24px 32px; min-height: 560px; }}
div.st-key-card_auth .stTextInput label p, div.st-key-card_firstbiz .stTextInput label p {{ font-size: .8rem; color: {MUTED}; }}
.stButton > button[kind="tertiary"] {{ background: transparent !important; color: {INDIGO} !important; padding: 0; }}
/* Data page: month coverage calendar */
table.cov-grid {{ border-collapse: separate; border-spacing: 5px; margin: 4px 0 2px -5px; }}
table.cov-grid th {{ font-size: .72rem; color: {MUTED}; font-weight: 500; text-align: center; padding: 0; }}
table.cov-grid th.yr {{ text-align: right; padding-right: 8px; color: {INK}; font-weight: 600; font-size: .8rem; }}
table.cov-grid td {{ padding: 0; border: none; }}
.cov {{ display: inline-block; width: 26px; height: 26px; border-radius: 7px; vertical-align: middle; }}
.cov.both {{ background: {INDIGO}; }} .cov.tx {{ background: {ORANGE}; }} .cov.items {{ background: {LAVENDER}; }}
.cov.none {{ background: {TINT}; border: 1px dashed {LINE}; }}
.cov-legend {{ display: flex; flex-wrap: wrap; gap: 16px; font-size: .74rem; color: {MUTED}; margin-top: 8px; }}
.cov-legend i {{ width: 12px; height: 12px; border-radius: 3px; margin-right: 6px; display: inline-block; vertical-align: -1px; }}
/* Placeholder bars while data loads */
.skeleton {{ height: 180px; border-radius: 14px; margin: 8px 0;
            background: linear-gradient(90deg, {TINT} 25%, {CARD} 50%, {TINT} 75%); background-size: 200% 100%;
            animation: skel 1.4s ease-in-out infinite; }}
.skeleton.short {{ height: 60px; width: 60%; }}
@keyframes skel {{ 0% {{ background-position: 200% 0; }} 100% {{ background-position: -200% 0; }} }}
/* AI Analyst: a small round button in the bottom-right corner of other pages */
div.st-key-analyst_fab {{ position: fixed; right: 28px; bottom: 28px; z-index: 999990; width: auto !important; }}
div.st-key-analyst_fab button {{ width: 56px; height: 56px; min-height: 56px; border-radius: 50% !important; padding: 0 !important;
                                background: {INDIGO} !important; border: none !important; box-shadow: 0 8px 24px {SHADOW}; }}
div.st-key-analyst_fab button * {{ color: #fff !important; font-size: 1.5rem !important; }}
/* Analyst focus mode: a toolbar on top, the conversation in a centred column */
div.st-key-analyst_bar {{ background: {CARD}; border-radius: 14px; padding: 10px 16px; height: auto !important;
                          box-shadow: 0 4px 14px {SHADOW}; border-left: 4px solid {INDIGO}; overflow: visible; }}
/* the title and summary: take the free width, wrap instead of spilling out of the bar */
div.st-key-analyst_bar [data-testid="stElementContainer"]:has(.ab-head) {{ flex: 1 1 0; min-width: 0; height: auto !important; }}
div.st-key-analyst_bar [data-testid="stMarkdownContainer"] {{ margin-bottom: 0 !important; }}
.ab-head {{ display: flex; flex-direction: column; gap: 2px; padding: 2px 0; overflow-wrap: anywhere; }}
div.st-key-analyst_bar button {{ min-height: 32px !important; padding: 2px 10px !important; }}
.ab-title {{ font-size: 1.05rem; font-weight: 700; color: {INK}; line-height: 1.2; }}
.ab-sum {{ font-size: .78rem; color: {MUTED}; line-height: 1.35; }}
div.st-key-mini_thread [data-testid="stChatMessage"] {{ background: {TINT}; border-radius: 14px; padding: 10px 14px; }}
div.st-key-analyst_focus_chat {{ max-width: 920px; margin: 0 auto; width: 100%; }}
.stPlotlyChart .main-svg {{ background: transparent !important; }}

.stMarkdown p.card-title, .card-title {{ font-size: .95rem !important; font-weight: 600; color: {INK}; margin: 0; line-height: 1.3; }}
.stMarkdown p.card-sub, .card-sub {{ font-size: .76rem !important; color: {MUTED}; margin: 2px 0 6px 0 !important; line-height: 1.35; }}
.pill {{
  display: inline-block; font-size: .7rem; color: {MUTED}; border: 1px solid {LINE};
  border-radius: 999px; padding: 1px 10px; float: right; margin-top: 2px;
}}

/* KPI stack (big number with arrow) */
.kpi {{ display: flex; align-items: baseline; gap: 10px; margin: 8px 0 0 0; }}
.kpi .arrow {{ font-size: 1.6rem; font-weight: 700; line-height: 1; }}
.kpi .val {{ font-size: 1.75rem; font-weight: 600; color: {INK}; line-height: 1.1; }}
.kpi-note {{ font-size: .74rem; color: {MUTED}; margin: 2px 0 12px 30px; }}
.kpi-note b {{ font-weight: 600; }}
.up {{ color: {INDIGO}; }} .down {{ color: {ORANGE}; }}

/* Small stat tiles */
.tile {{ background: {CARD}; border-radius: 18px; padding: 14px 18px; box-shadow: 0 6px 22px {SHADOW}; }}
.tile .lbl {{ font-size: .74rem; color: {MUTED}; }}
.tile .num {{ font-size: 1.45rem; font-weight: 600; color: {INK}; line-height: 1.25; }}
.tile .dlt {{ font-size: .74rem; font-weight: 500; min-height: 1.2em; white-space: nowrap; overflow: hidden;
             text-overflow: ellipsis; }}
.tile .lbl, .tile .num {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.dlt.pos {{ color: {GOOD}; }} .dlt.neg {{ color: {BAD}; }}

/* Progress bars */
.pbar {{ margin: 8px 0 10px 0; }}
.pbar .row {{ display: flex; justify-content: space-between; font-size: .76rem; color: {MUTED}; margin-bottom: 4px; }}
.pbar .track {{ height: 7px; background: {LAVENDER_SOFT}; border-radius: 99px; overflow: hidden; }}
.pbar .fill {{ height: 100%; border-radius: 99px; }}

/* Segmented bar */
.seg {{ display: flex; height: 9px; border-radius: 99px; overflow: hidden; margin: 12px 0 8px 0; }}
.legend {{ font-size: .72rem; color: {MUTED}; display: flex; gap: 14px; flex-wrap: wrap; }}
.legend i {{ display: inline-block; width: 10px; height: 6px; border-radius: 3px; margin-right: 5px; vertical-align: middle; }}

/* Calendar */
.cal-head {{ display: flex; justify-content: center; align-items: center; gap: 14px; font-weight: 500; font-size: .92rem; margin-bottom: 6px; }}
.cal-head span.nav {{ color: {ORANGE}; font-weight: 600; }}
table.cal, table.cal tr, table.cal td, table.cal th {{ border: none !important; background: transparent !important; padding: 0 !important; }}
table.cal {{ width: 100%; border-collapse: separate; border-spacing: 2px 4px; text-align: center; }}
table.cal th {{ font-size: .72rem; color: {MUTED}; font-weight: 500; }}
table.cal td {{ font-size: .78rem; color: {INK}; height: 28px; position: relative; }}
table.cal td .d {{ display: inline-flex; width: 28px; height: 28px; border-radius: 50%; align-items: center; justify-content: center; }}
table.cal td .d.best {{ border: 1.6px solid {ORANGE}; color: {ORANGE}; font-weight: 600; }}
table.cal td .d.worst {{ border: 1.6px solid {INDIGO}; color: {INDIGO}; font-weight: 600; }}
table.cal td .d.closed {{ color: {LINE}; }}
table.cal td .bar {{ position: absolute; left: 22%; right: 22%; bottom: -2px; height: 3px; border-radius: 2px; background: {LAVENDER}; }}

/* Chat (AI analyst / expense capture) */
table.exp-review {{ width: 100%; border-collapse: collapse; font-size: .85rem; margin-top: 10px; }}
table.exp-review th {{ text-align: left; color: {MUTED}; font-weight: 500; border-bottom: 1px solid {LINE}; padding: 4px 6px; }}
table.exp-review th:nth-child(2), table.exp-review th:nth-child(3), table.exp-review th:nth-child(4) {{ text-align: right; }}
table.exp-review td {{ border-bottom: 1px solid {LINE}; padding: 6px; }}
.chat-you {{ display: flex; justify-content: flex-end; margin: 6px 0 2px 0; }}
div.st-key-analyst_thread [data-testid="stChatMessage"] {{ background: {TINT}; border-radius: 16px; padding: 12px 16px; }}
/* Buttons in replies: white pills that stand out on the tinted reply (any tooltip wrapper included) */
div.st-key-analyst_thread .stButton button {{ background: #fff !important; color: {INDIGO} !important; border: 1px solid {LINE} !important;
                                             border-radius: 999px; font-weight: 500; }}
div.st-key-analyst_thread .stButton button:hover {{ border-color: {INDIGO} !important; }}
div.st-key-analyst_thread .stButton button * {{ color: {INDIGO} !important; }}
/* The small action buttons at the end of a reply (pin, data, download, open page) */
div[class*="st-key-answer_actions_"] {{ margin-top: 6px; }}
div[class*="st-key-answer_actions_"] button {{ min-height: 32px !important; padding: 2px 10px !important;
  border-radius: 999px !important; background: #fff !important; border: 1px solid {LINE} !important;
  font-size: .8rem !important; }}
div[class*="st-key-answer_actions_"] button * {{ color: {INDIGO} !important; }}
div[class*="st-key-answer_actions_"] button:hover {{ border-color: {INDIGO} !important; }}
.bubble-q {{ background: {INDIGO}; color: #fff; padding: 10px 14px; border-radius: 16px 16px 4px 16px; display: inline-block; max-width: 85%; font-size: .9rem; }}
.bubble-a {{ background: {TINT}; color: {INK}; padding: 12px 16px; border-radius: 16px 16px 16px 4px; font-size: .9rem; }}
.trace {{ font-size: .72rem; color: {MUTED}; border-top: 1px dashed {LINE}; margin-top: 10px; padding-top: 8px; font-family: ui-monospace, Menlo, monospace !important; }}
.chip {{ display: inline-block; background: {TINT}; color: {INDIGO}; border-radius: 999px; padding: 4px 12px; font-size: .78rem; margin: 2px 4px 2px 0; }}
.badge {{ display: inline-block; border-radius: 999px; padding: 1px 9px; font-size: .7rem; font-weight: 500; }}
.badge.est {{ background: {ACCENT_TINT}; color: {ORANGE}; }}
.badge.conf {{ background: {TINT}; color: {INDIGO}; }}
.badge.doc {{ background: #E6F5EE; color: {GOOD}; }}

/* Page header */
.page-h {{ display: flex; align-items: flex-end; justify-content: space-between; margin-bottom: 6px; }}
.page-h h1 {{ font-size: 1.55rem; margin: 0; padding: 0; }}
.page-h .sub {{ color: {MUTED}; font-size: .82rem; }}

/* Buttons */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{
  border-radius: 999px; border: none; background: {INDIGO}; color: #fff; font-weight: 500; padding: .35rem 1.2rem;
}}
.stButton > button:hover, .stDownloadButton > button:hover {{ background: {INDIGO_DARK}; color: #fff; }}
/* Secondary buttons (download buttons are secondary by default): indigo text on the light tint, hover included;
   an indigo background here would hide the indigo text */
.stButton > button[kind="secondary"], .stDownloadButton > button[kind="secondary"] {{ background: {TINT}; color: {INDIGO}; }}
.stButton > button[kind="secondary"]:hover, .stDownloadButton > button[kind="secondary"]:hover {{
  background: {TINT}; color: {INDIGO}; box-shadow: inset 0 0 0 1px {INDIGO}; }}
.stButton > button[kind="secondary"] *, .stDownloadButton > button[kind="secondary"] * {{ color: {INDIGO}; }}
.stButton > button[kind="primary"] *, .stDownloadButton > button[kind="primary"] *,
.stFormSubmitButton > button * {{ color: #fff; }}
/* Disabled buttons: muted text on a light background, never white on white */
.stButton > button:disabled, .stDownloadButton > button:disabled, .stFormSubmitButton > button:disabled {{
  background: {TINT} !important; color: {MUTED} !important; opacity: 1 !important; }}
.stButton > button:disabled *, .stDownloadButton > button:disabled *, .stFormSubmitButton > button:disabled * {{
  color: {MUTED} !important; }}
/* Menus (popovers) and their buttons render outside the sidebar, on white: dark text */
div[data-testid="stPopoverBody"] {{ color: {INK}; }}
div[data-testid="stPopoverBody"] .stButton > button[kind="secondary"] {{ background: {TINT}; }}
[data-testid="stDataFrame"] {{ border-radius: 12px; overflow: hidden; }}
div[data-baseweb="tab-list"] {{ gap: 6px; }}
button[data-baseweb="tab"] {{ border-radius: 999px; padding: 4px 14px; background: #fff; }}
button[data-baseweb="tab"][aria-selected="true"] {{ background: {INDIGO}; color: #fff; }}
div[data-baseweb="tab-highlight"], div[data-baseweb="tab-border"] {{ display: none; }}
/* Recolor native widgets that otherwise use the config.toml primary color */
span[data-baseweb="tag"] {{ background: {INDIGO} !important; }}
div[role="slider"] {{ background: {INDIGO} !important; }}
div[data-testid="stSliderThumbValue"], div[data-testid="stSliderThumbValue"] * {{ color: {INK} !important; }}
section[data-testid="stSidebar"] div[data-testid="stSliderThumbValue"],
section[data-testid="stSidebar"] div[data-testid="stSliderThumbValue"] * {{ color: {SB_TEXT} !important; }}
button[kind="segmented_controlActive"] {{ background: {TINT} !important; border-color: {INDIGO} !important; color: {INDIGO} !important; }}
button[kind="segmented_controlActive"] * {{ color: {INDIGO} !important; }}
[data-testid="stChatInput"] button {{ background: {INDIGO} !important; }}
[data-testid="stMain"] [data-testid="stChatInput"] > div, [data-testid="stMain"] [data-baseweb="input"], [data-testid="stMain"] [data-baseweb="textarea"],
[data-testid="stMain"] [data-baseweb="base-input"], [data-testid="stMain"] [data-testid="stFileUploaderDropzone"],
[data-testid="stMain"] [data-baseweb="select"] > div {{ background: {TINT} !important; }}
[data-testid="stChatInput"] button svg {{ color: #fff !important; fill: #fff !important; }}
</style>
"""


def inject() -> None:
    st.markdown(css(), unsafe_allow_html=True)


def template() -> go.layout.Template:
    c = palette()
    t = go.layout.Template()
    t.layout = go.Layout(
        font=dict(family="Poppins, system-ui, sans-serif", color=c["INK"], size=12),
        paper_bgcolor=c["CARD"],
        plot_bgcolor=c["CARD"],
        colorway=c["SERIES"],
        margin=dict(l=4, r=8, t=8, b=4),
        # Hover finds the date: a hairline crosshair on time axes, snapped to the pointer
        xaxis=dict(showgrid=False, linecolor=c["LINE"], tickfont=dict(color=c["MUTED"], size=12), ticks="",
                   zeroline=False, automargin=True, showspikes=True, spikemode="across", spikesnap="cursor",
                   spikethickness=1, spikedash="solid", spikecolor=c["MUTED"]),
        yaxis=dict(gridcolor=c["GRID"], gridwidth=1, automargin=True, linecolor="rgba(0,0,0,0)",
                   tickfont=dict(color=c["MUTED"], size=12), zeroline=False, nticks=6),
        # Legend above the plot, left-aligned, so it never collides with the x-axis labels
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                    font=dict(color=c["INK"], size=12), bgcolor="rgba(0,0,0,0)", itemclick="toggleothers"),
        hoverlabel=dict(bgcolor="#fff", bordercolor=c["LINE"], font=dict(color=c["INK"], family="Poppins", size=13)),
        bargap=0.35,
        barcornerradius=4,
    )
    return t


CHART_CFG = {"displayModeBar": False}


def chart(fig: go.Figure, height: int = 260, key: str | None = None, bg: str | None = None) -> None:
    c = palette()
    bg = bg or c["CARD"]
    fig.update_layout(height=height, template=template(), paper_bgcolor=bg, plot_bgcolor=bg)
    # A legend only when there's more than one series to tell apart (a single series is named by the card title);
    # pies keep their own legend layout
    if not any(tr.type == "pie" for tr in fig.data):
        named = [tr for tr in fig.data if tr.showlegend is not False and tr.name]
        if len(named) < 2:
            fig.update_layout(showlegend=False)
        elif fig.layout.showlegend is not False:
            fig.update_layout(margin=dict(t=36))
    bars = [tr for tr in fig.data if tr.type == "bar" and tr.orientation != "h"]
    if bars and fig.layout.barmode != "group":  # a handful of columns stay columns, not slabs
        n = max(len(tr.x) if tr.x is not None else 0 for tr in bars)
        if 0 < n <= 4:
            fig.update_layout(bargap=0.85 if n == 1 else 0.6)
    if not any(tr.type == "scatter" for tr in fig.data):  # bars and cells are their own hover target
        fig.update_xaxes(showspikes=False)
    # Money axes read as $0 / $500 / $1.5k, not $1500
    for ax in (fig.layout.xaxis, fig.layout.yaxis):
        if ax.tickprefix == "$" and not ax.tickformat:
            ax.tickformat = "~s"
    st.plotly_chart(fig, width="stretch", config=CHART_CFG, key=key, theme=None)


# HTML snippets ----------------------------------------------------------------
def all_months(fig: go.Figure) -> None:
    """Keep Jan..Dec on a month axis even when only some months have data, so the year reads at a glance."""
    import calendar
    fig.add_scatter(x=list(calendar.month_abbr)[1:], y=[None] * 12, showlegend=False, hoverinfo="skip")
    fig.update_xaxes(categoryorder="array", categoryarray=list(calendar.month_abbr)[1:])


def card_header(title: str, sub: str = "", pill: str = "") -> None:
    p = f'<span class="pill">{esc(pill)}</span>' if pill else ""
    s = f'<p class="card-sub">{esc(sub)}</p>' if sub else '<div style="height:6px"></div>'
    st.markdown(f'<p class="card-title">{esc(title)}{p}</p>{s}', unsafe_allow_html=True)


def page_header(title: str, sub: str = "") -> None:
    st.markdown(f'<div class="page-h"><h1>{esc(title)}</h1><span class="sub">{esc(sub)}</span></div>',
                unsafe_allow_html=True)


def kpi_block(value: str, delta_pct: float | None, note: str) -> str:
    if delta_pct is None:
        arrow, cls = "•", "up"
    else:
        arrow, cls = ("↑", "up") if delta_pct >= 0 else ("↓", "down")
    d = f"<b class='{cls}'>{delta_pct:+.1f}%</b> " if delta_pct is not None else ""
    return (f'<div class="kpi"><span class="arrow {cls}">{arrow}</span><span class="val">{esc(value)}</span></div>'
            f'<div class="kpi-note">{d}{esc(note)}</div>')


def tile(label: str, value: str, delta: str | None = None, positive: bool | None = None) -> str:
    # Every tile has a one-line note (empty when there's nothing to say), so tiles in a row are the same height
    cls = ("pos" if positive else "neg" if positive is not None else "") if delta else ""
    d = f'<div class="dlt {cls}" title="{esc(delta)}">{esc(delta)}</div>' if delta else '<div class="dlt">&nbsp;</div>'
    return (f'<div class="tile"><div class="lbl" title="{esc(label)}">{esc(label)}</div>'
            f'<div class="num">{esc(value)}</div>{d}</div>')


def tiles(items: list[str]) -> None:
    cols = st.columns(len(items))
    for c, h in zip(cols, items):
        c.markdown(h, unsafe_allow_html=True)


def progress_bars(rows: list[tuple[str, float, str]], colors: list[str] | None = None) -> str:
    """rows: (label, fraction 0..1, right-hand text)."""
    c = palette()
    colors = colors or [c["INDIGO"], c["ORANGE"], c["LAVENDER"], c["PEACH"]]
    out = []
    for i, (lbl, frac, txt) in enumerate(rows):
        c = colors[i % len(colors)]
        out.append(
            f'<div class="pbar"><div class="row"><span>{esc(lbl)}</span><span>{esc(txt)}</span></div>'
            f'<div class="track"><div class="fill" style="width:{max(0, min(1, frac)) * 100:.1f}%;background:{c}"></div></div></div>'
        )
    return "".join(out)


def segmented(parts: list[tuple[str, float]], colors: list[str] | None = None) -> str:
    c = palette()
    colors = colors or [c["INDIGO"], c["LAVENDER"], c["ORANGE"], c["PEACH"], c["NEUTRAL"]]
    total = sum(v for _, v in parts) or 1
    segs = "".join(f'<div style="width:{v / total * 100:.2f}%;background:{colors[i % len(colors)]}"></div>'
                   for i, (_, v) in enumerate(parts))
    leg = "".join(f'<span><i style="background:{colors[i % len(colors)]}"></i>{esc(n)} {v / total * 100:.0f}%</span>'
                  for i, (n, v) in enumerate(parts))
    return f'<div class="seg">{segs}</div><div class="legend">{leg}</div>'


ASSETS = Path(__file__).resolve().parent.parent / "assets"
APP_NAME = "Square Register Analysis"


@functools.lru_cache(maxsize=1)
def mark_svg(color: str, size: int = 44) -> str:
    """The logo mark, drawn flat in one color so it sits in the UI rather than on it: a soft tile with a small bar
    chart and a rising line."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 44 44">'
            f'<rect width="44" height="44" rx="12" fill="{color}" fill-opacity=".14"/>'
            f'<g fill="{color}"><rect x="11" y="24" width="5.5" height="9" rx="1.6"/>'
            f'<rect x="19.25" y="19" width="5.5" height="14" rx="1.6"/>'
            f'<rect x="27.5" y="14" width="5.5" height="19" rx="1.6"/></g>'
            f'<path d="M10 20 L17 14.5 L23 16.5 L33 8.5" fill="none" stroke="{color}" stroke-width="2.2" '
            f'stroke-linecap="round" stroke-linejoin="round" stroke-opacity=".85"/>'
            f'<circle cx="33" cy="8.5" r="2.2" fill="{color}"/>'
            f'<line x1="9" y1="35.5" x2="35" y2="35.5" stroke="{color}" stroke-width="2" stroke-linecap="round" '
            f'stroke-opacity=".6"/></svg>')


def mark_data_uri(color: str = "#FFFFFF") -> str:
    """The logo mark as a small inline image (white by default, for the sign-in panel)."""
    return "data:image/svg+xml;base64," + base64.b64encode(mark_svg(color).encode()).decode()


def logo_files(name: str | None = None) -> tuple[str, str]:
    """Sidebar lockup (the mark + the business name, both in the sidebar's text color) and the collapsed-sidebar
    icon (the mark alone). Without a business (local mode) the app's own name is shown."""
    import hashlib

    from utils.formatting import esc
    c = palette()
    name = (name or "Square Register Analysis").strip()
    shown = name if len(name) <= 24 else name[:23].rstrip() + "…"
    folder = Path(tempfile.gettempdir()) / "databased-logos"
    folder.mkdir(exist_ok=True)
    tag = hashlib.sha1(f"{c['SB_TEXT']}|{shown}".encode()).hexdigest()[:12]
    logo, icon = folder / f"lockup-{tag}.svg", folder / f"mark-{c['SB_TEXT'].lstrip('#')}.svg"
    if not logo.exists():
        size = 17 if len(shown) <= 16 else 15
        width = 56 + int(len(shown) * size * 0.62)
        inner = mark_svg(c["SB_TEXT"]).replace('<svg xmlns="http://www.w3.org/2000/svg" width="44" height="44" '
                                                 'viewBox="0 0 44 44">', "").replace("</svg>", "")
        logo.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="44" '
                        f'viewBox="0 0 {width} 44"><g>{inner}</g>'
                        f'<text x="56" y="28" font-family="Poppins,Segoe UI,Arial,sans-serif" font-weight="700" '
                        f'font-size="{size}" fill="{c["SB_TEXT"]}">{esc(shown)}</text></svg>')
    if not icon.exists():
        icon.write_text(mark_svg(c["SB_TEXT"]))
    return str(logo), str(icon)
