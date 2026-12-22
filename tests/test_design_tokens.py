"""Design tokens: readable contrast in both themes, every GNOME accent."""
import pytest

from ui.design.tokens import DARK, GNOME_ACCENTS, LIGHT, contrast, with_accent
from ui.design.theme import normalise_mode

PALETTES = [LIGHT, DARK] + [with_accent(p, a) for p in (LIGHT, DARK) for a in GNOME_ACCENTS.values()]


@pytest.mark.parametrize("p", PALETTES, ids=lambda p: f"{p.name}-{p.accent}")
def test_text_contrast(p):
    for bg in (p.window, p.surface, p.surface_alt, p.sidebar, p.accent_soft):
        assert contrast(p.text, bg) >= 7.0, bg
        assert contrast(p.text_muted, bg) >= 4.5, bg


@pytest.mark.parametrize("p", PALETTES, ids=lambda p: f"{p.name}-{p.accent}")
def test_button_text_contrast(p):
    assert contrast(p.on_accent, p.accent) >= 4.5
    assert contrast(p.on_solid, p.success_solid) >= 4.5
    assert contrast(p.on_solid, p.danger_solid) >= 4.5
    assert p.on_solid == "#ffffff"                 # white on colour in both themes


@pytest.mark.parametrize("p", [LIGHT, DARK])
def test_status_colours_visible_as_text(p):
    for col in (p.danger, p.success):
        assert contrast(col, p.surface) >= 3.0


@pytest.mark.parametrize("value,mode", [
    (None, "system"), ("", "system"), ("dark", "dark"), ("Light", "light"),
    ("VS Code Dark", "dark"), ("Dracula", "dark"), ("weird", "system"),
])
def test_legacy_theme_names(value, mode):
    assert normalise_mode(value) == mode
