"""
Theme manager: picks Light/Dark (or follows the desktop), applies a QPalette
and one generated stylesheet to the whole application, and notifies views.
"""
from __future__ import annotations

import logging
import re
import subprocess
from typing import Optional

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PyQt6.QtWidgets import QApplication

from ui.design.tokens import (
    _mix,
    CALL_BTN, CONTROL_H, DARK, GNOME_ACCENTS, LIGHT, RADIUS, TYPE, Palette, with_accent,
)

logger = logging.getLogger(__name__)

MODES = ("system", "light", "dark")

# Legacy [ui] theme names → mode
LEGACY = {"Light": "light", "VS Code Dark": "dark", "Dracula": "dark"}


def normalise_mode(value: Optional[str]) -> str:
    if not value:
        return "system"
    if value in MODES:
        return value
    return LEGACY.get(value, "system")


def _gnome_accent() -> str:
    try:
        r = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "accent-color"],
                           capture_output=True, text=True, timeout=2)
        return GNOME_ACCENTS.get(r.stdout.strip().strip("'"), "")
    except Exception:
        return ""


class ThemeManager(QObject):
    changed = pyqtSignal(object)     # Palette

    def __init__(self, mode: str = "system", accent: Optional[str] = None, parent=None):
        super().__init__(parent)
        self._mode = normalise_mode(mode)
        self._accent = _gnome_accent() if accent is None else accent
        self.palette: Palette = LIGHT
        # Text follows GNOME's interface font and size (and Large Text), live.
        self._text_watch = None
        if QGuiApplication.platformName() not in ("offscreen", "minimal"):
            from ui.design import typescale
            typescale.set_text(*typescale.read_gnome())
            self._text_watch = typescale.GnomeTextWatcher(self)
            self._text_watch.changed.connect(self._gnome_text_changed)
        hints = QGuiApplication.styleHints()
        try:
            hints.colorSchemeChanged.connect(lambda *_: self._mode == "system" and self.apply())
        except Exception:
            pass

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str):
        self._mode = normalise_mode(mode)
        self.apply()

    def _system_dark(self) -> bool:
        try:
            return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except Exception:
            return False

    def resolve(self) -> Palette:
        dark = self._mode == "dark" or (self._mode == "system" and self._system_dark())
        return with_accent(DARK if dark else LIGHT, self._accent)

    def _gnome_text_changed(self):
        from ui.design import typescale
        typescale.set_text(*typescale.read_gnome())
        logger.info("Text size follows GNOME: %s, ×%.2f", typescale.family() or "default font",
                 typescale.factor())
        self.apply()

    def apply(self) -> Palette:
        p = self.resolve()
        self.palette = p
        app = QApplication.instance()
        if app is not None:
            from ui.design import typescale
            app.setStyle("Fusion")
            app.setPalette(qpalette(p))
            font = QFont(app.font())
            if typescale.family():
                font.setFamily(typescale.family())
            font.setPixelSize(typescale.fs(TYPE["body"]))
            app.setFont(font)
            app.setStyleSheet(stylesheet(p))
        self.changed.emit(p)
        return p


def qpalette(p: Palette) -> QPalette:
    pal = QPalette()
    R = QPalette.ColorRole
    for role, col in {
        R.Window: p.window, R.WindowText: p.text, R.Base: p.surface,
        R.AlternateBase: p.surface_alt, R.Text: p.text, R.Button: p.surface_alt,
        R.ButtonText: p.text, R.Highlight: p.accent, R.HighlightedText: p.on_accent,
        R.ToolTipBase: p.surface, R.ToolTipText: p.text, R.PlaceholderText: p.text_muted,
        R.Link: p.accent, R.Mid: p.outline, R.Midlight: p.hover, R.Dark: p.pressed,
        R.Light: p.surface, R.Shadow: "#000000",
    }.items():
        pal.setColor(role, QColor(col))
    try:
        pal.setColor(R.Accent, QColor(p.accent))
    except AttributeError:
        pass
    for role in (R.Text, R.WindowText, R.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.text_muted))
    return pal


def scale_css(css: str) -> str:
    """Scale font sizes and control heights in a style sheet by GNOME's text
    factor (typescale.fs), so text and the controls around it grow together."""
    from ui.design import typescale
    if typescale.factor() == 1.0:
        return css
    def px(rule, key):
        m = re.search(rf"\b{key}:\s*(\d+)px", rule)
        return int(m.group(1)) if m else None

    def block(b):
        rule = b.group(0)
        size = lambda m: f"{m.group(1)}: {typescale.fs(int(m.group(2)))}px"
        rule = re.sub(r"\b(font-size):\s*(\d+)px", size, rule)
        h = px(rule, "min-height")
        if h is None or px(rule, "max-height") is not None:
            return rule                       # fixed-size (round) buttons keep their size
        rule = re.sub(r"\b(min-height):\s*(\d+)px", size, rule)
        r = px(rule, "border-radius")
        if r is not None and r * 2 >= h:      # a pill stays a pill as it grows
            rule = re.sub(r"\bborder-radius:\s*\d+px",
                          f"border-radius: {typescale.fs(h) // 2}px", rule)
        return rule
    return re.sub(r"\{[^{}]*\}", block, css)


def stylesheet(p: Palette) -> str:
    from ui.design import typescale
    fam = typescale.family().replace('"', "")
    return scale_css(_stylesheet(p).replace(
        "* {{ FAMILY }}", f'* {{ font-family: "{fam}"; }}' if fam else ""))


def _stylesheet(p: Palette) -> str:
    r, t = RADIUS, TYPE
    return f"""
* {{{{ FAMILY }}}}
* {{ font-size: {t['body']}px; }}
QWidget#Shell, QWidget#Page, QStackedWidget#Pages {{ background: {p.window}; }}
QToolTip {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.outline};
            padding: 4px 8px; border-radius: {r['sm']}px; }}

/* ── Typography ── */
QLabel {{ color: {p.text}; background: transparent; }}
QLabel[role="muted"] {{ color: {p.text_muted}; }}
QLabel[role="caption"] {{ color: {p.text_muted}; font-size: {t['caption']}px; }}
QLabel[role="title"] {{ font-size: {t['title']}px; font-weight: 600; }}
QLabel[role="heading"] {{ font-size: {t['heading']}px; font-weight: 700; }}
QLabel[role="display"] {{ font-size: {t['display']}px; font-weight: 700; }}
QLabel[role="section"] {{ color: {p.text_muted}; font-size: {t['caption']}px;
                          font-weight: 700; letter-spacing: 0.6px; }}
QLabel[role="danger"] {{ color: {p.danger}; }}
QLabel[role="success"] {{ color: {p.success}; }}
QLabel[role="badge"] {{ background: {p.danger}; color: {p.on_solid}; border-radius: 9px;
                        font-size: 11px; font-weight: 700; padding: 0 6px; min-height: 18px; }}
QLabel[role="chip"] {{ background: {p.surface_alt}; color: {p.text_muted}; border-radius: 10px;
                       font-size: {t['caption']}px; padding: 2px 10px; }}

/* ── Sidebar ── */
QWidget#Sidebar {{ background: {p.sidebar}; border-right: 1px solid {p.outline}; }}
QPushButton[nav="true"] {{ text-align: left; padding: 0 12px; min-height: 38px; border: none;
    border-radius: {r['md']}px; color: {p.text}; background: transparent; font-weight: 500; }}
QPushButton[nav="true"]:hover {{ background: {p.hover}; }}
QPushButton[nav="true"]:focus {{ border: 1px solid {p.accent}; }}
QPushButton[nav="true"]:checked {{ background: {p.accent_soft}; color: {p.text}; font-weight: 600; }}
QFrame#DeviceCard {{ background: {p.surface}; border: 1px solid {p.outline}; border-radius: {r['lg']}px; }}
QFrame#CallBar {{ background: {p.success}; border-radius: {r['md']}px; }}
QFrame#CallBar QLabel {{ color: {p.on_solid}; font-weight: 600; }}

/* ── Cards / lists ── */
QFrame[card="true"] {{ background: {p.surface}; border: 1px solid {p.outline}; border-radius: {r['lg']}px; }}
QFrame[separator="true"] {{ background: {p.outline}; max-height: 1px; min-height: 1px; border: none; }}
QListView, QListWidget, QTreeView {{ background: transparent; border: none; outline: none; }}
QListView::item, QListWidget::item {{ border-radius: {r['md']}px; padding: 0; }}
QListView::item:hover, QListWidget::item:hover {{ background: {p.hover}; }}
QListView::item:selected, QListWidget::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.outline}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {p.text_muted}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; height: 0; width: 0; }}

/* ── Inputs ── */
QLineEdit, QComboBox, QSpinBox {{ background: {p.surface_alt}; color: {p.text};
    border: 1px solid transparent; border-radius: {r['md']}px; min-height: {CONTROL_H - 2}px;
    padding: 0 12px; selection-background-color: {p.accent}; selection-color: {p.on_accent}; }}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {p.accent}; background: {p.surface}; }}
QLineEdit[role="search"] {{ padding-left: 34px; }}
QLineEdit[role="dial"] {{ font-size: {t['dial']}px; font-weight: 300; background: transparent;
    border: none; qproperty-alignment: AlignCenter; min-height: 52px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.outline};
    border-radius: {r['sm']}px; selection-background-color: {p.accent_soft}; selection-color: {p.text};
    padding: 4px; outline: none; }}

/* ── Buttons ── */
QPushButton {{ background: {p.surface_alt}; color: {p.text}; border: 1px solid {p.outline};
    border-radius: {r['md']}px; min-height: {CONTROL_H - 2}px; padding: 0 16px; font-weight: 500; }}
QPushButton:hover {{ background: {p.hover}; }}
QPushButton:pressed {{ background: {p.pressed}; }}
QPushButton:disabled {{ color: {p.text_muted}; background: {p.surface_alt}; border-color: transparent; }}
QPushButton:focus {{ border: 1px solid {p.accent}; }}
QPushButton[kind="primary"] {{ background: {p.accent}; color: {p.on_accent}; border: none; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {p.accent}; }}
QPushButton[kind="success"] {{ background: {p.success}; color: {p.on_solid}; border: none; font-weight: 600; }}
QPushButton[kind="danger"] {{ background: {p.danger}; color: {p.on_solid}; border: none; font-weight: 600; }}
QPushButton[kind="ghost"] {{ background: transparent; border: none; }}
QPushButton[kind="ghost"]:hover {{ background: {p.hover}; }}
QPushButton[kind="icon"] {{ background: transparent; border: none; padding: 0; min-height: 32px;
    min-width: 32px; max-width: 32px; border-radius: 16px; }}
QPushButton[kind="icon"]:hover {{ background: {p.hover}; }}
QPushButton[kind="icon"]:focus {{ border: 1px solid {p.accent}; }}
QPushButton[kind="key"] {{ background: {p.surface_alt}; border: none; border-radius: 30px;
    min-width: 60px; max-width: 60px; min-height: 60px; max-height: 60px; padding: 0;
    font-size: 22px; font-weight: 400; }}
QPushButton[kind="key"]:hover {{ background: {p.hover}; }}
QPushButton[kind="key"]:pressed {{ background: {p.pressed}; }}
QPushButton[kind="call"] {{ border: none; border-radius: {CALL_BTN // 2}px; padding: 0;
    min-width: {CALL_BTN}px; max-width: {CALL_BTN}px; min-height: {CALL_BTN}px; max-height: {CALL_BTN}px; }}
QPushButton[kind="call"][tone="success"] {{ background: {p.success}; }}
QPushButton[kind="call"][tone="danger"] {{ background: {p.danger}; }}
QPushButton[kind="call"]:disabled {{ background: {p.outline}; }}
QPushButton[kind="toggle"] {{ border: none; border-radius: {CALL_BTN // 2}px; padding: 0;
    min-width: {CALL_BTN}px; max-width: {CALL_BTN}px; min-height: {CALL_BTN}px; max-height: {CALL_BTN}px;
    background: {p.surface_alt}; }}
QPushButton[kind="toggle"]:hover {{ background: {p.hover}; }}
QPushButton[kind="toggle"]:checked {{ background: {p.text}; }}
QPushButton[kind="chip"] {{ min-height: 28px; border-radius: 14px; padding: 0 14px; font-size: {t['caption']}px; }}
QPushButton[kind="chip"]:checked {{ background: {p.accent_soft}; border-color: {p.accent}; }}

/* ── Dial controls (shared by Dialer and compact window) ── */
QFrame#NumberEntry {{ background: {p.surface}; border: 1px solid {p.outline};
    border-radius: {r['lg']}px; }}
QFrame#NumberEntry[focused="true"] {{ border: 2px solid {p.accent}; }}
QFrame#NumberEntry QLineEdit {{ background: transparent; border: none; padding: 0 4px;
    font-size: {t['dial'] - 6}px; font-weight: 400; min-height: 44px; }}
QFrame#NumberEntry[compact="true"] QLineEdit {{ font-size: {t['title'] + 2}px; min-height: 36px; }}
QPushButton[kind="region"] {{ background: {p.surface_alt}; border: 1px solid transparent;
    border-radius: {r['md']}px; min-height: 32px; padding: 0 8px; font-weight: 600;
    font-size: {t['caption'] + 1}px; }}
QPushButton[kind="region"]:hover {{ background: {p.hover}; }}
QPushButton[kind="region"]:focus {{ border: 1px solid {p.accent}; }}
QPushButton[kind="region"][detected="true"] {{ color: {p.text_muted}; }}
QPushButton[kind="dial"] {{ background: {p.success}; color: {p.on_solid}; border: 2px solid transparent;
    border-radius: {CALL_BTN // 2}px; min-height: {CALL_BTN - 4}px; padding: 0 28px 0 22px;
    font-size: {t['title']}px; font-weight: 600; }}
QPushButton[kind="dial"]:hover {{ background: {_mix(p.success, "#000000", 0.12)}; }}
QPushButton[kind="dial"]:pressed {{ background: {_mix(p.success, "#000000", 0.22)}; }}
QPushButton[kind="dial"]:focus {{ border: 2px solid {p.text}; }}
QPushButton[kind="dial"]:disabled {{ background: {p.surface_alt}; color: {p.text_muted};
    border: 1px dashed {p.outline}; }}
QPushButton[kind="dial"][round="true"] {{ padding: 0; min-width: {CALL_BTN}px; max-width: {CALL_BTN}px;
    min-height: {CALL_BTN}px; max-height: {CALL_BTN}px; }}
QPushButton[kind="device"] {{ background: transparent; border: 1px solid {p.outline};
    border-radius: 15px; min-height: 30px; padding: 0 12px 0 8px; font-size: {t['caption']}px;
    text-align: left; }}
QPushButton[kind="device"]:hover {{ background: {p.hover}; }}
QPushButton[kind="device"]:focus {{ border: 1px solid {p.accent}; }}
QPushButton[kind="device"][unavailable="true"] {{ color: {p.warning}; border-color: {p.warning}; }}
QFrame#DeviceCard[clickable="true"]:hover {{ border-color: {p.accent}; }}
QFrame#DeviceCard:focus {{ border: 1px solid {p.accent}; }}
QFrame#Suggestions {{ background: {p.surface}; border: 1px solid {p.outline}; border-radius: {r['lg']}px; }}
QLabel#Toast {{ background: {p.text}; color: {p.surface}; border-radius: 10px; padding: 8px 12px; }}
#NumberRow {{ background: {p.surface_alt}; border-radius: 10px; }}
QFrame#IntelPanel {{ background: {p.surface}; border-left: 1px solid {p.outline}; }}
#MultiCall {{ background: {p.surface}; border: 1px solid {p.outline}; border-radius: 14px; }}
#WaitingCall {{ background: {p.accent_soft}; border: 1px solid {p.accent}; border-radius: 14px; }}
#CallRow {{ background: transparent; border-radius: 10px; }}
#CallRow[current="true"] {{ background: {p.surface_alt}; }}
QLabel[role="status-active"] {{ color: {p.success}; font-weight: 600; }}
QLabel[role="status-held"] {{ color: {p.warning}; font-weight: 600; }}
QLabel[role="error"] {{ color: {p.danger}; }}
QPushButton[kind="op"] {{ background: {p.surface_alt}; border: 1px solid {p.outline}; border-radius: 16px;
    min-height: 32px; padding: 0 14px; font-weight: 600; }}
QPushButton[kind="op"]:hover {{ background: {p.hover}; }}
QPushButton[kind="op"]:focus {{ border: 1px solid {p.accent}; }}
QPushButton[kind="op"][tone="primary"] {{ background: {p.success}; color: {p.on_solid}; border: none; }}
QPushButton[kind="op"][tone="danger"] {{ color: {p.danger}; }}
QPushButton[kind="op"]:disabled {{ background: transparent; color: {p.text_muted}; border: 1px dashed {p.outline}; }}
QPushButton[kind="voice"] {{ background: transparent; border: none; min-width: 32px; max-width: 32px;
    min-height: 32px; border-radius: 16px; padding: 0; }}
QPushButton[kind="voice"]:hover {{ background: {p.hover}; }}
QPushButton[kind="voice"][state="listening"] {{ background: {p.danger}; }}
QPushButton[kind="voice"][state="processing"] {{ background: {p.accent_soft}; }}

/* ── Sliders / checkboxes ── */
QSlider::groove:horizontal {{ height: 4px; background: {p.outline}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.surface}; border: 2px solid {p.accent};
    width: 14px; height: 14px; margin: -7px 0; border-radius: 9px; }}
QCheckBox {{ color: {p.text}; spacing: 10px; }}
QCheckBox::indicator {{ width: 38px; height: 22px; border-radius: 11px; background: {p.outline}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; }}
QProgressBar {{ background: {p.surface_alt}; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {p.success}; border-radius: 3px; }}

/* ── Menus ── */
QMenu {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.outline};
         border-radius: {r['md']}px; padding: 6px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: {r['sm']}px; }}
QMenu::item:selected {{ background: {p.hover}; }}
QMenu::item:disabled {{ color: {p.text_muted}; }}
QMenu::separator {{ height: 1px; background: {p.outline}; margin: 5px 8px; }}

/* ── Call surfaces ── */
QWidget#CallView {{ background: {p.window}; }}
QFrame#IncomingCard, QFrame#MiniCall {{ background: {p.surface}; border: 1px solid {p.outline};
    border-radius: {r['lg']}px; }}
QPlainTextEdit {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.outline};
    border-radius: {r['md']}px; font-family: monospace; font-size: 12px; }}
"""
