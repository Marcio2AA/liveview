"""Ícones SVG desenhados em tempo de execução.

O conjunto da interface (``_STROKES``) é de contorno: grade de 24, traço de 2 e pontas
redondas, no estilo Lucide/Feather. A versão ``*_filled`` indica estado ligado. As marcas e
os selos em ``_PATHS`` são preenchidos (Material Design, Apache 2.0).
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS = {
    # marcas das plataformas (ícones monocromáticos)
    "badge_twitch": ("M11.571 4.714h1.715v5.143H11.57zm4.715 0H18v5.143h-1.714zM6 0L1.714 4.286v15.428h5.143V24l4.286-4.286h3.428"
                     "L22.286 12V0zm14.571 11.143l-3.428 3.428h-3.429l-3 3v-3H6.857V1.714h13.714Z"),
    "badge_kick": ("M2 2h6.2v6.6L14.4 2H22l-7.6 8.9L22.6 22h-7.7l-4.5-7.2-2.2 2.4V22H2z"),
    "badge_youtube": ("M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186"
                      "C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505"
                      "a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"),
}

_RECT = "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"
_CELLS = ("M4 3h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"
          "M15 3h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"
          "M4 14h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1z")
_HEART = ("M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78L12 21.23l8.84-8.84"
          "a5.5 5.5 0 0 0 0-7.78z")
_BELL = "M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0"
_THUMB = ("M7 10v11M15 5.9L14 10h5.8a2 2 0 0 1 2 2.5l-2.3 7a2 2 0 0 1-2 1.5H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h2.8"
          "a2 2 0 0 0 1.8-1.1L12 2a3.1 3.1 0 0 1 3 3.9z")
_SPEAKER = "M11 5L6 9H2v6h4l5 4z"
_CLOCK = "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM12 6v6l4 2"

# Ícones de contorno. Nomes em _FILLED também recebem preenchimento.
_STROKES = {
    "play": "M6 4l14 8-14 8z",
    "pause": "M6 4h4v16H6zM14 4h4v16h-4z",
    "volume": _SPEAKER + "M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14",
    "mute": _SPEAKER + "M22 9l-6 6M16 9l6 6",
    "fullscreen": "M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M16 21h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3",
    "fullscreen_exit": "M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3",
    "send": "M22 2L11 13M22 2l-7 20-4-9-9-4z",
    "search": "M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM21 21l-4.3-4.3",
    "refresh": "M22 4v6h-6M19.8 15a8.5 8.5 0 1 1-2-8.8L22 10",
    "back": "M19 12H5M12 19l-7-7 7-7",
    "login": "M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3",
    "smile": "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01",
    "pin": "M12 17v5M9 3h6v7l3 4v3H6v-3l3-4z",
    "close": "M18 6L6 18M6 6l12 12",
    "check": "M20 6L9 17l-5-5",
    "tv": "M4 7h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2zM17 2l-5 5-5-5",
    "external": "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14L21 3",
    "watch_later": _CLOCK,
    "history": "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l4 2",
    "arrow_down": "M12 5v14M19 12l-7 7-7-7",
    "person": "M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
    "thumb_up": _THUMB,
    "thumb_up_filled": _THUMB,
    "thumb_down": ("M17 14V3M9 18.1L10 14H4.2a2 2 0 0 1-2-2.5l2.3-7a2 2 0 0 1 2-1.5H20a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-2.8"
                   "a2 2 0 0 0-1.8 1.1L12 22a3.1 3.1 0 0 1-3-3.9z"),
    "plus": "M12 5v14M5 12h14",
    "notifications": _BELL,
    "notifications_filled": _BELL,
    "notifications_off": "M13.73 21a2 2 0 0 1-3.46 0M18.6 13A17.9 17.9 0 0 1 18 8M6.3 6.3A5.9 5.9 0 0 0 6 8c0 7-3 9-3 9h14"
                         "M18 8a6 6 0 0 0-9.3-5M2 2l20 20",
    "grid": _CELLS + "M15 14h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1z",
    "multiview": _CELLS + "M17.5 14v7M14 17.5h7",
    "focus_layout": _RECT + "M3 15h18M9 15v6M15 15v6",
    "tag": "M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8zM7 7h.01",
    "chat": "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
    "home": "M3 10l9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 22V12h6v10",
    "subscriptions": "M4 10h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2zM5 6h14M8 2h8M10 13.5v5l4-2.5z",
    "heart": _HEART,
    "heart_filled": _HEART,
    "trending": "M22 6l-8.5 8.5-5-5L2 16M16 6h6v6",
    "chevron_left": "M15 18l-6-6 6-6",
    "chevron_right": "M9 18l6-6-6-6",
    "stats": "M18 20V10M12 20V4M6 20v-6",
    "replay": "M2 4v6h6M4.2 15a8.5 8.5 0 1 0 2-8.8L2 10",
    "sidebar": _RECT + "M9 3v18",
    "autohide": _RECT + "M3 15h18M15 8l-3 3-3-3",
}
_FILLED = {"play", "heart_filled", "notifications_filled", "thumb_up_filled", "thumb_down_filled"}
_STROKES["thumb_down_filled"] = _STROKES["thumb_down"]

_cache: dict[tuple[str, str, int, str], QIcon] = {}


def _svg_body(name: str, color: str) -> str:
    if name in _STROKES:
        fill = color if name in _FILLED else "none"
        return (f'<path fill="{fill}" stroke="{color}" stroke-width="2" stroke-linecap="round" '
                f'stroke-linejoin="round" d="{_STROKES[name]}"/>')
    path = _PATHS.get(name)
    return f'<path fill="{color}" d="{path}"/>' if path else ""


def _render(body: str, size: int) -> QPixmap:
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pix.setDevicePixelRatio(2.0)
    return pix


def icon(name: str, color: str = "#efeff1", size: int = 20, *, disabled: str = "") -> QIcon:
    """Retorna um QIcon colorido (renderizado em 2x para telas HiDPI)."""
    key = (name, color, size, disabled)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    body = _svg_body(name, color)
    if not body:
        return QIcon()
    ic = QIcon(_render(body, size))
    if disabled:
        ic.addPixmap(_render(_svg_body(name, disabled), size), QIcon.Disabled)
    _cache[key] = ic
    return ic


def pixmap(name: str, color: str = "#efeff1", size: int = 20) -> QPixmap:
    return icon(name, color, size).pixmap(size, size)
