"""
OmniHook icon set — line icons on a 24×24 grid, 1.75 px round strokes.

Drawn for this project (no third-party artwork), in the same style as
popular open-source line icon sets so they sit naturally in GNOME.
Rendered at runtime in any colour via QtSvg; results are cached.
"""
from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

_HANDSET = ("M6.6 3.5h2.6l1.5 4.1-2 1.4a11.5 11.5 0 0 0 6.3 6.3l1.4-2 4.1 1.5v2.6"
            "a2 2 0 0 1-2.1 2A16.5 16.5 0 0 1 4.6 5.6a2 2 0 0 1 2-2.1z")

# name → inner SVG (stroke="currentColor" is applied on the root)
PATHS: dict[str, str] = {
    "phone": f'<path d="{_HANDSET}"/>',
    "phone-filled": f'<path d="{_HANDSET}" fill="currentColor"/>',
    # The app's mark (resources/icon.svg without its dark edge): handset and
    # calling waves, the outer wave on a thin open circle.
    "brand": ('<path d="M11.45 1.41 A10.6 10.6 0 1 0 22.59 12.55" stroke-width="0.9" '
              'stroke-opacity="0.85"/>'
              '<g stroke-width="1.8"><path d="M16.14 2.24 A10.6 10.6 0 0 1 21.76 7.86"/>'
              '<path d="M15.76 5.98 A7.1 7.1 0 0 1 18.02 8.24"/>'
              '<g transform="translate(12 12) scale(0.64) translate(-12.6 -12)">'
              f'<path d="{_HANDSET}" fill="currentColor" stroke-width="1.3"/></g></g>'),
    "phone-end": (f'<g transform="rotate(135 12 12) translate(0 1)">'
                  f'<path d="{_HANDSET}" fill="currentColor"/></g>'),
    "phone-incoming": f'<path d="{_HANDSET}"/><path d="M20.5 3.5l-5 5M15.5 4.5v4h4"/>',
    "phone-outgoing": f'<path d="{_HANDSET}"/><path d="M15.5 8.5l5-5M16.5 3.5h4v4"/>',
    "phone-missed": f'<path d="{_HANDSET}"/><path d="M15.5 3.5l5 5M20.5 3.5l-5 5"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
    "users": ('<circle cx="9" cy="8.5" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/>'
              '<path d="M15.5 5.2a3.5 3.5 0 0 1 0 6.6M18 14.3a6.5 6.5 0 0 1 3.5 5.7"/>'),
    "star": ('<path d="M12 3.3l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.7l-5.2 2.8 1-5.9'
             '-4.3-4.1 5.9-.8z"/>'),
    "star-filled": ('<path fill="currentColor" d="M12 3.3l2.6 5.4 5.9.8-4.3 4.1 1 5.9'
                    'L12 16.7l-5.2 2.8 1-5.9-4.3-4.1 5.9-.8z"/>'),
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "keypad": "".join(f'<circle cx="{x}" cy="{y}" r="1.3" fill="currentColor" stroke="none"/>'
                      for y in (5, 10, 15) for x in (6, 12, 18))
              + '<circle cx="12" cy="20" r="1.3" fill="currentColor" stroke="none"/>',
    "settings": ('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/>'
                 '<circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>'),
    "pulse": '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "chevron-down": '<path d="M6 9.5l6 6 6-6"/>',
    "chevron-left": '<path d="M14.5 6l-6 6 6 6"/>',
    "chevron-right": '<path d="M9.5 6l6 6-6 6"/>',
    "backspace": ('<path d="M8.5 5H20a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 20 19H8.5L2.5 12z"/>'
                  '<path d="M11.5 9.5l5 5M16.5 9.5l-5 5"/>'),
    "mic": ('<rect x="9" y="3" width="6" height="11" rx="3"/>'
            '<path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>'),
    "mic-off": ('<path d="M15 10V6a3 3 0 0 0-5.7-1.3M9 9v2a3 3 0 0 0 4.9 2.3"/>'
                '<path d="M18.5 11a6.5 6.5 0 0 1-1 3.4M5.5 11a6.5 6.5 0 0 0 10.6 5M12 17.5V21"/>'
                '<path d="M3.5 3.5l17 17"/>'),
    "speaker": ('<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/>'
                '<path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>'),
    "headphones": ('<path d="M4 15v-3a8 8 0 0 1 16 0v3"/>'
                   '<rect x="3.5" y="14" width="4" height="6.5" rx="1.5"/>'
                   '<rect x="16.5" y="14" width="4" height="6.5" rx="1.5"/>'),
    "bluetooth": '<path d="M7 7.5l10 9-5 4.5V3l5 4.5-10 9"/>',
    "bluetooth-off": '<path d="M7 7.5l4 3.6M13 12.8l4 3.7-5 4.5v-8M12 3l5 4.5-2.3 2.1M3.5 3.5l17 17"/>',
    "refresh": ('<path d="M19.5 12a7.5 7.5 0 0 1-13.3 4.8M4.5 12a7.5 7.5 0 0 1 13.3-4.8"/>'
                '<path d="M18.5 3.5v4h-4M5.5 20.5v-4h4"/>'),
    "trash": ('<path d="M4.5 6.5h15M9.5 6.5V4.5h5v2M6.5 6.5l1 13a1.5 1.5 0 0 0 1.5 1.5h6'
              'a1.5 1.5 0 0 0 1.5-1.5l1-13"/>'),
    "edit": '<path d="M15.5 4.5l4 4L9 19H5v-4z"/><path d="M13.5 6.5l4 4"/>',
    "image": ('<rect x="3.5" y="4.5" width="17" height="15" rx="2"/>'
              '<circle cx="9" cy="10" r="1.8"/><path d="M20.5 16l-5-5-9 8.5"/>'),
    "copy": ('<rect x="8.5" y="8.5" width="12" height="12" rx="2"/>'
             '<path d="M15.5 8.5V5.5a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h3"/>'),
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.6v.1"/>',
    "power": '<path d="M12 3.5V12"/><path d="M7 6.5a7.5 7.5 0 1 0 10 0"/>',
    "globe": ('<circle cx="12" cy="12" r="8.5"/>'
              '<path d="M3.5 12h17M12 3.5c2.4 2.3 3.5 5.2 3.5 8.5s-1.1 6.2-3.5 8.5'
              'c-2.4-2.3-3.5-5.2-3.5-8.5S9.6 5.8 12 3.5z"/>'),
    "palette": ('<path d="M12 3.5a8.5 8.5 0 0 0 0 17c1.2 0 1.8-.8 1.8-1.7 0-1.4-1.3-1.6-1.3-2.8'
                ' 0-1 .8-1.5 1.8-1.5h2.2a4 4 0 0 0 4-4c0-4.1-3.8-7-8.5-7z"/>'
                '<circle cx="7.8" cy="11" r="1" fill="currentColor"/>'
                '<circle cx="10.5" cy="7.3" r="1" fill="currentColor"/>'
                '<circle cx="15" cy="7.8" r="1" fill="currentColor"/>'),
    "screen": '<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.5 18.5h3"/>',
    "usb": ('<path d="M12 21V4.5"/><path d="M9.5 7 12 3.5 14.5 7z" fill="currentColor"/>'
            '<path d="M12 17.5 7 14.5V11"/><circle cx="7" cy="10" r="1.5" fill="currentColor"/>'
            '<path d="M12 15 17 12V9"/><rect x="15.6" y="7" width="2.8" height="2.8" fill="currentColor"/>'
            '<circle cx="12" cy="19.5" r="1.8" fill="currentColor"/>'),
    "wifi": ('<path d="M2.5 9a14 14 0 0 1 19 0"/><path d="M5.8 12.5a9.2 9.2 0 0 1 12.4 0"/>'
             '<path d="M9.1 16a4.4 4.4 0 0 1 5.8 0"/>'
             '<circle cx="12" cy="19.3" r="1.3" fill="currentColor" stroke="none"/>'),
    "message": '<path d="M4 5.5h16v11H9l-5 4z"/>',
    "dot": '<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>',
    "app": (f'<rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="currentColor" stroke="none"/>'
            f'<g transform="translate(3.6 3.6) scale(0.7)" stroke="#ffffff">'
            f'<path d="{_HANDSET}" fill="#ffffff"/></g>'),
}


PATHS.update({
    "pause": '<rect x="6.5" y="5" width="3.5" height="14" rx="1"/><rect x="14" y="5" width="3.5" height="14" rx="1"/>',
    "play": '<path d="M8 5.5v13l10.5-6.5z"/>',
    "expand": '<path d="M14.5 3.5h6v6M9.5 20.5h-6v-6M20.5 3.5l-7 7M3.5 20.5l7-7"/>',
    "shrink": '<path d="M4.5 13.5h6v6M19.5 10.5h-6v-6M13.5 10.5l7-7M10.5 13.5l-7 7"/>',
    "sparkle": ('<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/>'
                '<path d="M18.5 16v4M16.5 18h4"/>'),
    "link-off": ('<path d="M9.5 14.5l5-5"/><path d="M11 6.5l1.6-1.6a4 4 0 0 1 5.7 5.7L16.7 12.2"/>'
                 '<path d="M13 17.5l-1.6 1.6a4 4 0 0 1-5.7-5.7l1.6-1.6"/><path d="M3.5 3.5l17 17"/>'),
    "redial": f'<path d="{_HANDSET}"/><path d="M14.5 3.5a6 6 0 0 1 6 6M14.5 7a2.5 2.5 0 0 1 2.5 2.5"/>',
    "user-plus": ('<circle cx="10" cy="8" r="3.5"/><path d="M3.5 20a6.5 6.5 0 0 1 13 0"/>'
                  '<path d="M19 8v6M16 11h6"/>'),
    "swap": '<path d="M4.5 8h14l-3.5-3.5M19.5 16h-14l3.5 3.5"/>',
    "merge": ('<path d="M5 4.5v3a5 5 0 0 0 5 5h4a5 5 0 0 1 5 5v2M19 4.5v3a5 5 0 0 1-5 5"/>'
              '<path d="M16 16.5l3 3 3-3" transform="translate(-3 0)"/>'),
    "more": '<circle cx="5.5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.5" cy="12" r="1"/>',
})


def _dpr() -> float:
    """Render icons at the screen's scale (at least 2×) so they stay crisp on HiDPI."""
    try:
        from PyQt6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            return max(2.0, max((s.devicePixelRatio() for s in app.screens()), default=2.0))
    except Exception:
        pass
    return 2.0


def svg(name: str, color: str, stroke: float = 1.75) -> str:
    inner = PATHS[name].replace("currentColor", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" '
            f'stroke-linejoin="round">{inner}</svg>')


def pixmap(name: str, color: str, size: int = 20, dpr: float | None = None) -> QPixmap:
    return _pixmap(name, color, size, dpr or _dpr())


@lru_cache(maxsize=1024)
def _pixmap(name: str, color: str, size: int, dpr: float) -> QPixmap:
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.fill(Qt.GlobalColor.transparent)
    r = QSvgRenderer(QByteArray(svg(name, color).encode()))
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, px.width(), px.height()))
    p.end()
    px.setDevicePixelRatio(dpr)
    return px


def icon(name: str, color: str, size: int = 20, active_color: str | None = None,
         disabled_color: str | None = None) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal, QIcon.State.Off)
    if active_color:
        ic.addPixmap(pixmap(name, active_color, size), QIcon.Mode.Normal, QIcon.State.On)
    if disabled_color:
        ic.addPixmap(pixmap(name, disabled_color, size), QIcon.Mode.Disabled, QIcon.State.Off)
    return ic
