"""
Design tokens: the only place colours, spacing, radii and type sizes live.

Both themes share one structure so the generated stylesheet is identical
apart from values. Accent comes from GNOME when available.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

# GNOME 47+ accent colours (org.gnome.desktop.interface accent-color)
GNOME_ACCENTS = {
    "blue": "#3584e4", "teal": "#2190a4", "green": "#3a944a", "yellow": "#c88800",
    "orange": "#ed5b00", "red": "#e62d42", "pink": "#d56199", "purple": "#9141ac",
    "slate": "#6f8396",
}

SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32}
RADIUS = {"sm": 6, "md": 10, "lg": 14, "pill": 999}
TYPE = {"caption": 12, "body": 14, "title": 16, "heading": 22, "display": 28, "dial": 30}
CONTROL_H = 36
CALL_BTN = 56


@dataclass(frozen=True)
class Palette:
    name: str
    dark: bool
    window: str          # page background
    sidebar: str
    surface: str         # cards, lists
    surface_alt: str     # inputs, keypad keys, hover base
    hover: str
    pressed: str
    outline: str
    text: str
    text_muted: str
    accent: str
    on_accent: str
    accent_soft: str     # selected row / nav background
    success: str         # answer
    danger: str          # end, decline, missed
    warning: str
    on_solid: str        # text on success/danger buttons
    shadow: str
    star: str = "#c88800"
    success_solid: str = "#1c7c45"   # behind white text and icons (call buttons, call bar)
    danger_solid: str = "#c01c28"    # behind white text and icons (end call, counts)


LIGHT = Palette(
    name="light", dark=False,
    window="#fafafb", sidebar="#f0f0f3", surface="#ffffff", surface_alt="#f2f2f5",
    hover="#e9e9ee", pressed="#dcdce3", outline="#dedee4",
    text="#1c1c21", text_muted="#5c5c66",
    accent="#2c6fc0", on_accent="#ffffff", accent_soft="#dde9fa",
    success="#1c7c45", danger="#c01c28", warning="#9c6500", on_solid="#ffffff",
    shadow="rgba(0,0,0,0.12)",
)

DARK = Palette(
    name="dark", dark=True,
    window="#1e1e22", sidebar="#18181b", surface="#26262b", surface_alt="#2e2e34",
    hover="#34343b", pressed="#3d3d45", outline="#3a3a41",
    text="#f1f1f4", text_muted="#b2b2bc",
    accent="#78aeed", on_accent="#0b1a2e", accent_soft="#2a3a52",
    success="#2ec27e", danger="#e5485d", warning="#f5c211", on_solid="#ffffff",
    shadow="rgba(0,0,0,0.45)", star="#f6d32d",
    success_solid="#1c7c45", danger_solid="#c01c28",     # white text stays ≥ 4.5:1
)


def with_accent(p: Palette, accent: str) -> Palette:
    """Apply a GNOME accent, keeping readable contrast in dark mode."""
    if not accent:
        return p
    if p.dark:
        acc = _mix(accent, "#ffffff", 0.35)
        return replace(p, accent=acc, on_accent="#0b1a2e", accent_soft=_mix(accent, p.surface, 0.80))
    # Darken just enough that white button text stays readable (≥ 4.5:1)
    t = 0.16
    acc = _mix(accent, "#000000", t)
    while contrast("#ffffff", acc) < 4.5 and t < 0.6:
        t += 0.04
        acc = _mix(accent, "#000000", t)
    return replace(p, accent=acc, on_accent="#ffffff", accent_soft=_mix(accent, "#ffffff", 0.82))


# ── colour maths (also used by contrast tests) ───────────────────────────────

def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ra, rb))


def luminance(h: str) -> float:
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
