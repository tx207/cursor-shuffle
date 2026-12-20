"""Shared test bootstrap: headless Qt, the project root on sys.path, isolation.

Three things must hold for the suite to be meaningful on any machine:

* Qt must run without a display (``offscreen``), otherwise widget tests abort.
* ``import cursor_shuffle`` must work from any working directory.
* Nothing may write to the real user configuration.  Tests that need settings
  point ``CONFIG_DIR``/``USER_THEMES`` at a temporary directory themselves;
  this autouse fixture is the safety net that keeps a mistake from silently
  rewriting the developer's desktop cursor settings.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Qt must stay headless on CI and on developer machines without a display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")

# Make ``import cursor_shuffle`` work regardless of how pytest was invoked
# (``pytest`` vs ``python -m pytest``), where it was invoked from, and which
# test module happens to be collected first.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def _isolate_user_paths(tmp_path, monkeypatch):
    """Keep every test away from the real settings/themes directories."""
    from cursor_shuffle import randomizer, xcursor

    config_dir = tmp_path / "config"
    icons_dir = tmp_path / "icons"
    config_dir.mkdir()
    icons_dir.mkdir()
    monkeypatch.setattr(randomizer, "CONFIG_DIR", config_dir, raising=False)
    monkeypatch.setattr(randomizer, "CONFIG_FILE", config_dir / "settings.json", raising=False)
    monkeypatch.setattr(xcursor, "USER_THEMES", icons_dir, raising=False)
    monkeypatch.setattr(xcursor, "LOCAL_SHARE_THEMES", icons_dir, raising=False)
    try:  # the GUI module cannot be imported without the Qt stack
        from cursor_shuffle import ui
    except ImportError:  # pragma: no cover - minimal machines
        ui = None
    if ui is not None:
        # ui.py binds these at import time, so patch them there as well.
        monkeypatch.setattr(ui, "CONFIG_DIR", config_dir, raising=False)
        monkeypatch.setattr(ui, "CONFIG_FILE", config_dir / "settings.json", raising=False)
        monkeypatch.setattr(ui, "USER_THEMES", icons_dir, raising=False)
    yield
