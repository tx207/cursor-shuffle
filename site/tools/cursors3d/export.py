"""Shrink the renders into the images the website loads.

    python export.py <render-dir>      # needs pillow
"""

import sys
from pathlib import Path

from PIL import Image

from models import MODELS

PACKS = ("chrome", "cherry", "cobalt", "pearl", "gold")
HERO = ("default", "pointer", "wait", "not-allowed", "fleur", "pencil")
CELL = 224
source = Path(sys.argv[1])
target = Path(__file__).resolve().parents[2] / "assets" / "cursors"
target.mkdir(parents=True, exist_ok=True)


def shrink(name, size):
    # Resize with premultiplied alpha, so edges keep their own colour.
    image = Image.open(source / f"{name}.png").convert("RGBA").convert("RGBa")
    return image.resize((size, size), Image.LANCZOS).convert("RGBA")


for pack in PACKS:
    sheet = Image.new("RGBA", (CELL * 5, CELL * 3))
    for i, role in enumerate(MODELS):
        sheet.paste(shrink(f"{pack}-{role}", CELL), (i % 5 * CELL, i // 5 * CELL))
    sheet.save(target / f"{pack}.webp", quality=88, method=6)
    for role in HERO:
        shrink(f"{pack}-hero-{role}", 1000 if role == "default" else 520).save(
            target / f"{pack}-{role}.webp", quality=88, method=6)
