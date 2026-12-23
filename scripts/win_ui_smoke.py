"""Windows-mode UI smoke test (headless).

Boots ``MainWindow`` with ``sys.platform`` patched to ``win32`` and a
simulated empty registry, verifies the Windows backend, then screenshots
every tab. Run from the repository root:

    QT_QPA_PLATFORM=offscreen python scripts/win_ui_smoke.py [out_dir]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
OUT_DIR.mkdir(parents=True, exist_ok=True)

BASE = Path(tempfile.mkdtemp(prefix="cursor-shuffle-winui-"))
for sub in ("Roaming", "Local", "xdgcfg", "xdgc"):
    (BASE / sub).mkdir(parents=True, exist_ok=True)

os.environ["APPDATA"] = str(BASE / "Roaming")
os.environ["LOCALAPPDATA"] = str(BASE / "Local")
os.environ["XDG_CONFIG_HOME"] = str(BASE / "xdgcfg")
os.environ["XDG_CACHE_HOME"] = str(BASE / "xdgc")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Pre-seed settings: skip first-run BLZ guide, no triggers, no hotkey.
cfg_dir = BASE / "Roaming" / "cursor-shuffle"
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

# PySide6 must import under the real platform (it calls os.add_dll_directory
# on win32); simulate Windows only afterwards, before importing the app.
from PySide6.QtWidgets import QApplication  # noqa: E402

sys.platform = "win32"


class _FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def Close(self):
        pass


fake_winreg = types.ModuleType("winreg")
fake_winreg.HKEY_CURRENT_USER = 0x80000001
fake_winreg.HKEY_LOCAL_MACHINE = 0x80000002
fake_winreg.REG_SZ = 1
fake_winreg.REG_DWORD = 4
fake_winreg.KEY_SET_VALUE = 0x0002


def _open_key(*args, **kwargs):
    raise FileNotFoundError("simulated: no such registry key")


fake_winreg.OpenKey = _open_key
fake_winreg.QueryValueEx = lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError())
fake_winreg.CreateKey = lambda *a, **k: _FakeKey()
fake_winreg.CreateKeyEx = lambda *a, **k: _FakeKey()
fake_winreg.SetValueEx = lambda *a, **k: None
fake_winreg.DeleteValue = lambda *a, **k: None
sys.modules["winreg"] = fake_winreg


def _sample_colors(pix) -> int:
    img = pix.toImage()
    colors = set()
    for y in range(0, img.height(), max(1, img.height() // 40)):
        for x in range(0, img.width(), max(1, img.width() // 40)):
            colors.add(img.pixelColor(x, y).rgba())
    return len(colors)


def _grab(window, out_dir: Path, filename: str, label: str) -> int:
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
    assert type(backend).__name__ == "WindowsBackend", "expected Windows backend"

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
    assert window.width() >= 1000 and window.height() >= 700, "window too small"

    failures = 0
    from PySide6.QtWidgets import QTabWidget

    tabs = window.findChild(QTabWidget)
    if tabs is not None:
        print("tabs          :", [tabs.tabText(i) for i in range(tabs.count())])
        shots = [(f"tab {i} '{tabs.tabText(i)}'", i) for i in range(tabs.count())]
        for label, i in shots:
            tabs.setCurrentIndex(i)
            for _ in range(10):
                app.processEvents()
                time.sleep(0.02)
            failures += _grab(window, OUT_DIR, f"win_ui_smoke_tab{i}.png", label)
    else:
        # Release UI: single-page layout — screenshot every view instead.
        print("tabs          : none (release single-page UI)")
        for i in range(3):
            window._on_view_switched(i)
            for _ in range(15):
                app.processEvents()
                time.sleep(0.02)
            failures += _grab(window, OUT_DIR, f"win_ui_smoke_tab{i}.png", f"view {i}")

    window.close()
    app.processEvents()
    if failures:
        print(f"SMOKE FAILED ({failures} blank/missing tab screenshots)")
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
