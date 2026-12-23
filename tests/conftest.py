"""Shared test bootstrap: headless Qt plus the project root on sys.path.

Tests that touch settings or themes point ``CONFIG_DIR``/``USER_THEMES`` at a
temporary directory themselves, so the runner's real config is never written.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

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
