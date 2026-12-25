"""Shared test bootstrap: headless Qt plus the project root on sys.path.

Tests that touch settings or themes point ``CONFIG_DIR``/``USER_THEMES`` at a
temporary directory themselves, so the runner's real config is never written.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Qt must stay headless on CI and on developer machines without a display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")
# Never start, stop or signal the developer's tray agent; tests that exercise
# the agent name their own.
os.environ["CURSOR_SHUFFLE_AGENT"] = ""

# Make ``import cursor_shuffle`` work regardless of how pytest was invoked
# (``pytest`` vs ``python -m pytest``), where it was invoked from, and which
# test module happens to be collected first.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def _clean_up_qt_windows_after_test():
    """Prevent Qt windows from accumulating across the GUI test suite.

    ``processEvents()`` does not necessarily deliver deferred-delete events.
    Tests also use different close policies, so a closed MainWindow can remain
    alive until the end of the process.  Closing the application-owned top
    levels and flushing deferred deletes keeps later tests isolated and avoids
    exhausting the runner before the regression tests start.
    """
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    try:
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return

    app = QApplication.instance()
    if app is None:
        return
    for widget in list(app.topLevelWidgets()):
        if type(widget).__name__ not in {"MainWindow", "ShopWindow", "BlzGuideDialog"}:
            continue
        try:
            # Force the quit path even when the saved close behavior is tray or
            # minimize; the test has finished with this window.
            if hasattr(widget, "_quitting"):
                widget._quitting = True
            widget.close()
            widget.deleteLater()
        except Exception:
            # Cleanup must not hide the result of the test that just ran.
            continue
    try:
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
    except Exception:
        pass
