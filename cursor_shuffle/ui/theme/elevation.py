"""Cute elevation effects have been removed.

The shadow / hover-lift / focus-ring emulation was disabled because app-wide
QObject event filters combined with the MainWindow widget tree trigger a
segfault inside Shiboken on Python 3.14 with PySide6 6.12.x.

This module remains as a no-op stub so existing imports keep working.
"""

from __future__ import annotations


class ElevationController:
    """No-op stub. Elevation effects are disabled."""

    def __init__(self, app) -> None:
        pass

    def sync(self, root=None) -> None:
        pass


_CONTROLLER: ElevationController | None = None


def elevation_controller(app=None) -> ElevationController | None:
    """Return a no-op controller (elevation is disabled)."""
    return None


def sync_elevation(app=None) -> None:
    """No-op: elevation is disabled."""
    pass


__all__ = ["ElevationController", "elevation_controller", "sync_elevation"]
