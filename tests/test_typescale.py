"""OmniHook's text follows GNOME's interface font, its size and Large Text."""
import pytest

from ui.design import typescale as t
from ui.design import theme
from ui.design.tokens import DARK


@pytest.fixture(autouse=True)
def _reset():
    yield
    t.set_text("", 1.0)


def test_parse_font():
    assert t.parse_font("'Inter 11'") == ("Inter", 11.0)
    assert t.parse_font("Cantarell Bold 10.5") == ("Cantarell", 10.5)
    assert t.parse_font("Ubuntu Sans") == ("Ubuntu Sans", 11.0)


def test_read_gnome_combines_size_and_large_text():
    class R:
        def __init__(self, out): self.stdout, self.returncode = out, 0
    vals = {"font-name": "'Inter 11'", "text-scaling-factor": "1.2"}
    fam, fac = t.read_gnome(lambda cmd, **k: R(vals[cmd[-1]]))
    assert fam == "Inter" and fac == pytest.approx(1.2)
    vals = {"font-name": "'Cantarell 13.75'", "text-scaling-factor": "1.0"}
    assert t.read_gnome(lambda cmd, **k: R(vals[cmd[-1]]))[1] == pytest.approx(1.25)


def test_defaults_leave_the_design_unchanged():
    assert t.fs(14) == 14
    css = theme.stylesheet(DARK)
    assert "* { font-size: 14px; }" in css and "font-family" not in css.split("QWidget#Shell")[0]


def test_large_text_scales_text_and_controls_with_gnome_font():
    t.set_text("Inter", 1.2)
    assert t.fs(14) == 17 and t.fs(12) == 14
    css = theme.stylesheet(DARK)
    assert '* { font-family: "Inter"; }' in css and "* { font-size: 17px; }" in css
    assert "min-height: 14px" not in css or "min-height: 17px" in css


def test_factor_is_clamped():
    t.set_text("", 5)
    assert t.factor() == t.LIMITS[1]
