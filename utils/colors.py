"""Color math on '#RRGGBB' strings."""

from __future__ import annotations


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in rgb)


def mix(a: str, b: str, t: float) -> str:
    """Blend color a toward b by t (0 = a, 1 = b)."""
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex([x + (y - x) * t for x, y in zip(ra, rb)])


def rgba(h: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(h)
    return f"rgba({r},{g},{b},{alpha})"


def luminance(h: str) -> float:
    """WCAG relative luminance, 0 (black) to 1 (white)."""
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in hex_to_rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio between two colors (1 to 21). Body text needs 4.5, large text 3."""
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(fg: str, backgrounds: list[str], target: float = 4.5, toward: str | None = None) -> str:
    """`fg`, moved step by step toward black (or white, or `toward`) until it reaches `target` contrast against
    every background; the closest it gets if it can't."""
    if toward is None:
        dark_bgs = sum(luminance(b) < 0.18 for b in backgrounds) > len(backgrounds) / 2
        toward = "#FFFFFF" if dark_bgs else "#000000"
    c = fg
    for i in range(1, 21):
        if min(contrast(c, b) for b in backgrounds) >= target:
            return c
        c = mix(fg, toward, i / 20)
    return c


def best_text(bg: str, light: str = "#FFFFFF", dark: str = "#1A1A1A") -> str:
    """Whichever of a light and a dark text color reads better on `bg`."""
    return light if contrast(light, bg) >= contrast(dark, bg) else dark
