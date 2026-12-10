"""Every text/background pair the theme produces is readable (WCAG AA, 4.5:1) for each preset and for awkward
custom colors, because the palette adjusts derived colors until it is (frontend/theme.build_palette)."""

from __future__ import annotations

import pytest

from frontend import theme as T
from utils.colors import contrast, readable

CUSTOM = {"yellow primary": ("#F2C94C", "#2D9CDB", "#FAFAF5", "#F2C94C"),
          "light grey sidebar": ("#555555", "#E07A5F", "#F7F7F7", "#DDDDDD"),
          "mid teal sidebar": ("#2A9D8F", "#E76F51", "#EEF6F5", "#4FB3A5"),
          "white everything": ("#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF")}
SCHEMES = {n: (c["primary"], c["accent"], c["canvas"], c["sidebar"]) for n, c in T.PRESETS.items()} | CUSTOM


@pytest.mark.parametrize("name", list(SCHEMES))
def test_text_is_readable_everywhere(name):
    primary, accent, canvas, sidebar = SCHEMES[name]
    p = T.build_palette(primary, accent, canvas, sidebar)
    pairs = {
        "sidebar text on the rail": (p["SB_TEXT"], sidebar),
        "sidebar account card": (p["SB_TEXT"], p["SB_CARD"]),
        "sidebar buttons and menus (Switch, Sign out)": (p["SB_TEXT"], p["SB_BTN"]),
        "current page tab": (p["SB_ACTIVE_TEXT"], p["SB_ACTIVE_BG"]),
        "primary buttons": ("#FFFFFF", p["INDIGO"]),
        "secondary buttons": (p["INDIGO"], p["TINT"]),
        "disabled buttons": (p["MUTED"], p["TINT"]),
        "page text": (p["INK"], canvas),
        "card text": (p["INK"], p["CARD"]),
        "captions on cards": (p["MUTED"], p["CARD"]),
        "captions on the page": (p["MUTED"], canvas),
        "text on tinted fields": (p["INK"], p["TINT"]),
    }
    low = {k: round(contrast(fg, bg), 2) for k, (fg, bg) in pairs.items() if contrast(fg, bg) < 4.5}
    assert not low, low


def test_readable_moves_a_color_only_as_far_as_needed():
    assert readable("#333333", ["#FFFFFF"]) == "#333333"  # already readable: unchanged
    c = readable("#AAAAAA", ["#FFFFFF"])
    assert contrast(c, "#FFFFFF") >= 4.5 and c != "#000000"
