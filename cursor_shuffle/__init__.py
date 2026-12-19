"""Cursor Shuffle — cross-platform cursor theme manager."""

from __future__ import annotations

APP_ID = "io.github.tx207.cursor-shuffle"
APP_NAME = "Cursor Shuffle"
APP_SLUG = "cursor-shuffle"
_FALLBACK_VERSION = "1.1.0.1"
# Release workflows replace this value explicitly.  Source builds must not
# silently report an older nearby Git tag after the source has changed.
_RELEASE_VERSION = ""


def _resolve_app_version() -> str:
    return (_RELEASE_VERSION or _FALLBACK_VERSION).lstrip("v")


APP_VERSION = _resolve_app_version()

LEGACY_CONFIG_DIRS = ("cursorpack-manager", "cursor-manager")
LEGACY_APP_ID = "io.github.tx207.cursor-manager"

__all__ = [
    "APP_ID", "APP_NAME", "APP_SLUG", "APP_VERSION",
    "LEGACY_CONFIG_DIRS", "LEGACY_APP_ID",
]
