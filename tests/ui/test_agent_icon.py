"""The tray agent shows the same default glyph as the window."""

from __future__ import annotations

import runpy
import unittest
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

SCRIPT = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "render_agent_icon.py"))


def premultiplied(argb: bytes) -> list[int]:
    """B, G, R and A of each pixel as it looks on screen."""
    values = []
    for index in range(0, len(argb), 4):
        blue, green, red, alpha = argb[index:index + 4]
        values += [blue * alpha // 255, green * alpha // 255, red * alpha // 255, alpha]
    return values


class AgentIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_the_embedded_glyph_matches_the_window_icon(self) -> None:
        saved = premultiplied(SCRIPT["ASSET"].read_bytes())
        current = premultiplied(SCRIPT["render"]())

        self.assertEqual(len(saved), len(current))
        # Qt versions smooth the edges a little differently.
        difference = sum(abs(a - b) for a, b in zip(saved, current)) / len(current)
        self.assertLess(difference, 3, "run: python scripts/render_agent_icon.py")


if __name__ == "__main__":
    unittest.main()
