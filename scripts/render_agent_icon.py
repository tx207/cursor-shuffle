"""Render the window's default tray glyph into the file the tray agent embeds.

The agent draws no SVG itself.  Run this after changing ``_TRAY_ICON_SVG``::

    python scripts/render_agent_icon.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "agent" / "src" / "tray_icon.argb"
SIZE = 32  # TRAY_SIZE in agent/src/icon.rs


def render() -> bytes:
    """The glyph as straight-alpha ARGB words, little-endian, row by row."""
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    from cursor_shuffle.ui.main_window import _TRAY_ICON_SVG

    app = QGuiApplication.instance() or QGuiApplication([])
    renderer = QSvgRenderer(QByteArray(_TRAY_ICON_SVG.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("_TRAY_ICON_SVG cannot be rendered")
    image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, SIZE, SIZE))
    painter.end()
    # Bound to a name: constBits() points into this image.
    straight = image.convertToFormat(QImage.Format.Format_ARGB32)
    pixels = bytes(straight.constBits())
    del app
    return pixels


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    ASSET.write_bytes(render())
    print(f"wrote {ASSET.relative_to(ROOT)}")
