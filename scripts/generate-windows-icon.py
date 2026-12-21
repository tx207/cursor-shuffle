#!/usr/bin/env python3
"""Generate the multi-size Windows ICO from the repository's SVG icon."""

from __future__ import annotations

import argparse
import io
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

APP_ID = "io.github.tx207.cursor-shuffle"


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=root / "data" / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.ico")
    args = parser.parse_args()
    svg_path = root / "data" / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    if not svg_path.is_file():
        parser.error(f"SVG icon not found: {svg_path}")

    _app = QGuiApplication.instance() or QGuiApplication([])
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        parser.error(f"Invalid SVG icon: {svg_path}")
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()

    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(data, "PNG"):
            parser.error("Could not encode the rendered icon")
        pillow_image = Image.open(io.BytesIO(bytes(data.data())))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        pillow_image.save(
            args.output,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
    finally:
        data.close()
    with Image.open(args.output) as check:
        if check.format != "ICO" or check.width < 16 or check.height < 16:
            parser.error("Generated ICO failed validation")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
