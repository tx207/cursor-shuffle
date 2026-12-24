"""Inline SVG icon set (Lucide/Tabler-style, 1.5 px stroke).

Icons are plain SVG strings rendered through QtSvg; no external image files or
system emoji are used for UI affordances.  Rendering is cached per
``(name, colour, size, stroke)`` so repeated paints stay cheap.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

# 24x24 viewBox bodies, stroke-based.  ``currentColor`` is substituted at render.
_ICONS: dict[str, str] = {
    "library": (
        '<rect x="3" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1.5"/>'
    ),
    "auto": (
        '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>'
        '<path d="M3 3v5h5"/>'
        '<path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/>'
        '<path d="M16 16h5v5"/>'
    ),
    "shuffle": (
        '<path d="M2 18h1.97c1.3 0 2.53-.62 3.3-1.66l6.46-8.68A4 4 0 0 1 17.03 6H22"/>'
        '<path d="M18 2l4 4-4 4"/>'
        '<path d="M2 6h1.97c1.3 0 2.53.62 3.3 1.66l.6.8"/>'
        '<path d="M22 18h-4.97a4 4 0 0 1-3.3-1.66l-.6-.8"/>'
        '<path d="M18 14l4 4-4 4"/>'
    ),
    "shop": (
        '<path d="M3 9l2-5h14l2 5"/><path d="M3 9v2a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0V9"/>'
        '<path d="M5 13v7h14v-7"/><path d="M9 20v-5h6v5"/>'
    ),
    "editor": (
        '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>'
        '<path d="M16 3.5a2.12 2.12 0 0 1 3 3L10 15.5 6.5 16l.5-3.5z"/>'
        '<path d="m15 5 3 3"/>'
    ),
    "sliders": (
        '<path d="M21 4h-7"/><path d="M10 4H3"/><circle cx="12" cy="4" r="2"/>'
        '<path d="M21 12h-9"/><path d="M8 12H3"/><circle cx="10" cy="12" r="2"/>'
        '<path d="M21 20h-5"/><path d="M12 20H3"/><circle cx="14" cy="20" r="2"/>'
    ),
    "settings": (
        '<path d="M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10"/>'
        '<circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/>'
        '<circle cx="9" cy="18" r="2"/>'
    ),
    "sidebar-collapse": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/><path d="m16 9-3 3 3 3"/>'
    ),
    "sidebar-expand": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/><path d="m13 9 3 3-3 3"/>'
    ),
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "refresh": (
        '<path d="M21 12a9 9 0 0 1-9 9 8.5 8.5 0 0 1-6.4-2.9L3 16"/>'
        '<path d="M3 21v-5h5"/>'
        '<path d="M3 12a9 9 0 0 1 9-9 8.5 8.5 0 0 1 6.4 2.9L21 8"/>'
        '<path d="M16 8h5V3"/>'
    ),
    "play": '<path d="M6 4l14 8-14 8z"/>',
    "pause": '<path d="M7 4v16"/><path d="M17 4v16"/>',
    "more-vertical": (
        '<circle cx="12" cy="5" r="1.2"/><circle cx="12" cy="12" r="1.2"/>'
        '<circle cx="12" cy="19" r="1.2"/>'
    ),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    ),
    "chevron-down": '<path d="M6 9l6 6 6-6"/>',
    "chevron-right": '<path d="M9 6l6 6-6 6"/>',
    "trash": (
        '<path d="M4 7h16"/><path d="M10 11v6"/><path d="M14 11v6"/>'
        '<path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/>'
        '<path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>'
    ),
    "download": '<path d="M12 4v11"/><path d="M7 11l5 5 5-5"/><path d="M4 20h16"/>',
    "alert": '<path d="M12 4l9 16H3z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
    "x": '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
    "copy": (
        '<rect x="8" y="8" width="12" height="12" rx="2"/>'
        '<path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>'
    ),
    "rotate-ccw": '<path d="M3 4v6h6"/><path d="M3.5 10a9 9 0 1 1 2.4 8.3"/>',
    "check": '<path d="M4 12.5l5 5L20 6.5"/>',
    "circle": '<circle cx="12" cy="12" r="8"/>',
    "cursor": '<path d="M5 3l14 7-6 1.8L10.5 18z"/>',
    "dot": '<circle cx="12" cy="12" r="5"/>',
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2"/><path d="M12 20v2"/><path d="M4.9 4.9l1.4 1.4"/>'
        '<path d="M17.7 17.7l1.4 1.4"/><path d="M2 12h2"/><path d="M20 12h2"/>'
        '<path d="M4.9 19.1l1.4-1.4"/><path d="M17.7 6.3l1.4-1.4"/>'
    ),
    "moon": '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    "monitor": (
        '<rect x="3" y="4" width="18" height="12" rx="2"/>'
        '<path d="M8 20h8"/><path d="M12 16v4"/>'
    ),
    "briefcase": (
        '<rect x="3" y="7" width="18" height="13" rx="2"/>'
        '<path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/>'
        '<path d="M3 13h18"/>'
    ),
    "book": (
        '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>'
        '<path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>'
    ),
}


@lru_cache(maxsize=512)
def _render_pixmap(name: str, color: str, size: int, stroke: float) -> QPixmap:
    body = _ICONS.get(name, _ICONS["dot"]).replace("currentColor", color)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="{stroke}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    try:
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if renderer.isValid():
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter, QRectF(0, 0, size, size))
            painter.end()
            return pix
    except Exception:
        pass
    # QtSvg unavailable: draw a minimal geometric fallback so icons are never blank.
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.2, stroke * size / 24.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawEllipse(QRectF(size * 0.22, size * 0.22, size * 0.56, size * 0.56))
    painter.end()
    return pix


def pixmap(name: str, color: str = "#E8EAEE", size: int = 18, stroke: float = 1.5) -> QPixmap:
    """Return a cached SVG pixmap rendered in ``color``."""
    return _render_pixmap(name, color, int(size), float(stroke))


def icon(name: str, color: str = "#E8EAEE", size: int = 18, stroke: float = 1.5) -> QIcon:
    """Return a ``QIcon`` for the inline SVG ``name``."""
    return QIcon(pixmap(name, color, size, stroke))


