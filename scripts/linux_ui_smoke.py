"""Linux-mode UI smoke test (headless).

Boots ``MainWindow`` with the real Linux platform and ``LinuxBackend``,
applies the same Fusion + stylesheet bootstrap as ``app.main()``, then
screenshots every tab. Run from the repository root:

    QT_QPA_PLATFORM=offscreen python scripts/linux_ui_smoke.py [out_dir]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Keep every write inside a temp dir (settings, cache, autostart checks).
BASE = Path(tempfile.mkdtemp(prefix="cursor-shuffle-linuxui-"))
for sub in ("xdgcfg", "xdgc"):
    (BASE / sub).mkdir(parents=True, exist_ok=True)

os.environ["XDG_CONFIG_HOME"] = str(BASE / "xdgcfg")
os.environ["XDG_CACHE_HOME"] = str(BASE / "xdgc")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Pre-seed settings: skip first-run BLZ guide, no triggers, no hotkey.
cfg_dir = BASE / "xdgcfg" / "cursor-shuffle"
cfg_dir.mkdir(parents=True, exist_ok=True)
(cfg_dir / "settings.json").write_text(
    json.dumps(
        {
            "blz_guide_seen": True,
            "language": "en",
            "shuffle_triggers": [],
            "hotkey": "",
            "size": 24,
        }
    ),
    encoding="utf-8",
)

sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402


def _sample_colors(pix) -> int:
    img = pix.toImage()
    colors = set()
    for y in range(0, img.height(), max(1, img.height() // 40)):
        for x in range(0, img.width(), max(1, img.width() // 40)):
            colors.add(img.pixelColor(x, y).rgba())
    return len(colors)


def _grab(window, out_dir: Path, filename: str, label: str, app) -> int:
    """Save one window screenshot; return 0 on success, 1 on blank/missing."""
    pix = window.grab()
    out = out_dir / filename
    saved = pix.save(str(out))
    colors = _sample_colors(pix)
    print(f"{label} :", "saved" if saved else "FAILED",
          f"{pix.width()}x{pix.height()}", "colors:", colors, "->", out)
    return 0 if saved and not pix.isNull() and colors > 3 else 1


def main() -> int:
    app = QApplication(["cursor-shuffle"])

    from cursor_shuffle import ui as ui_module
    from cursor_shuffle.platforms.factory import get_backend

    backend = get_backend()
    print("backend class :", type(backend).__name__)
    assert type(backend).__name__ == "LinuxBackend", "expected Linux backend"

    # Same bootstrap as app.main(): without Fusion + the app stylesheet the
    # window renders in Qt's plain default look instead of the real UI.
    app.setStyle("Fusion")
    app.setStyleSheet(ui_module.CURSOR_SHUFFLE_STYLESHEET)

    window = ui_module.MainWindow(start_hidden=False)
    window.show()

    deadline = time.time() + 1.5  # let the 600 ms single-shot timers fire
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)

    print("window title  :", window.windowTitle())
    print("window size   :", f"{window.width()}x{window.height()}")
    print("visible       :", window.isVisible())
    themes = getattr(window, "_themes", None)
    if themes is None:
        themes = getattr(window, "themes", [])
    print("themes loaded :", len(themes))
    assert window.isVisible(), "window not visible"
    assert window.width() >= 900 and window.height() >= 620, "window too small"

    from PySide6.QtWidgets import QTabWidget

    tabs = window.findChild(QTabWidget)

    failures = 0
    if tabs is not None:
        print("tabs          :", [tabs.tabText(i) for i in range(tabs.count())])
        shots = [(str(tabs.tabText(i)), i) for i in range(tabs.count())]
        for label, i in shots:
            tabs.setCurrentIndex(i)
            for _ in range(10):
                app.processEvents()
                time.sleep(0.02)
            failures += _grab(window, OUT_DIR, f"linux_ui_smoke_tab{i}.png", label, app)
    else:
        # Release UI: single-page layout — one full-window screenshot.
        print("tabs          : none (release single-page UI)")
        for _ in range(10):
            app.processEvents()
            time.sleep(0.02)
        failures += _grab(window, OUT_DIR, "linux_ui_smoke_tab0.png", "main", app)

    window.close()
    app.processEvents()
    if failures:
        print(f"SMOKE FAILED ({failures} blank/missing tab screenshots)")
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
