"""Guarded access to QtWebEngine.

QtWebEngine is an optional dependency.  ``PySide6-Essentials`` — which is what
the public GitHub build and most Linux distributions ship — does **not** include
``PySide6.QtWebEngineWidgets``, and the shared libraries it needs (NSS, GBM,
Wayland, …) may be missing even when the wheel is installed.  Importing it can
therefore fail in more than one way, and the app must never crash because of it.

Everything that needs a real ``QWebEngineView`` goes through this module:

* :func:`webengine_available` — cheap, cached "can we actually use it?" probe
* :func:`webengine_unavailable_reason` — why not, for the fallback screen
* :func:`set_webengine_override` — tests force availability either way
* :class:`WebEngineKit` — the small factory surface :class:`~.window.ShopWindow`
  consumes.  The real implementation wraps QtWebEngine; tests inject a fake, so
  the tab logic is fully testable on a headless machine with no GPU.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

_PROBE_DONE = False
_AVAILABLE = False
_REASON = ""
_OVERRIDE: bool | None = None


class WebEngineUnavailable(RuntimeError):
    """Raised when something asks for a real view and there is none."""


@dataclass(frozen=True)
class WebEngineModules:
    """The QtWebEngine classes we use, once imported successfully."""

    core: Any
    widgets: Any
    channel: Any


_MODULES: WebEngineModules | None = None


def _probe() -> None:
    """Import QtWebEngine once, remembering exactly why it failed."""
    global _PROBE_DONE, _AVAILABLE, _REASON, _MODULES
    if _PROBE_DONE:
        return
    _PROBE_DONE = True
    try:
        from PySide6 import QtWebChannel, QtWebEngineCore, QtWebEngineWidgets
    except ImportError as exc:
        _AVAILABLE = False
        _REASON = f"QtWebEngine is not installed ({exc})"
        return
    except Exception as exc:  # pragma: no cover - defensive, e.g. missing NSS
        _AVAILABLE = False
        _REASON = f"QtWebEngine could not be loaded ({exc})"
        return
    _MODULES = WebEngineModules(core=QtWebEngineCore, widgets=QtWebEngineWidgets, channel=QtWebChannel)
    _AVAILABLE = True
    _REASON = ""


def prepare_before_application() -> None:
    """Import QtWebEngine *before* the ``QApplication`` exists.

    Qt requires either ``QtWebEngineWidgets`` to be imported before a
    ``QCoreApplication`` is created, or ``Qt.AA_ShareOpenGLContexts`` to be set
    before that.  The probe is lazy (it runs when the Shop tab is built, which
    is after the application exists), so without this the import can fail or
    the engine can be left uninitialised — and then the first web view aborts
    the whole process.  Call this right before creating ``QApplication``.

    Never raises: a missing or broken engine still degrades to the fallback
    page through the usual probe.
    """
    try:
        from PySide6 import QtCore

        QtCore.QCoreApplication.setAttribute(
            QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True
        )
    except Exception:  # pragma: no cover - PySide6 missing or too old
        pass
    _probe()


def webengine_available() -> bool:
    """True when ``QWebEngineView`` can actually be created in this process."""
    if _OVERRIDE is not None:
        return _OVERRIDE
    _probe()
    return _AVAILABLE


def webengine_unavailable_reason() -> str:
    """The full technical reason, for logs and diagnostics only.

    This can contain an absolute path and a raw ImportError, so it must never
    be shown to the user — see :func:`webengine_unavailable_summary`.
    """
    if _OVERRIDE is False:
        return "QtWebEngine is disabled for this session."
    _probe()
    return _REASON


def webengine_unavailable_summary() -> str:
    """A short, friendly reason that is safe to put in the UI.

    Deliberately says nothing about paths, file names or loader errors: the
    person reading it cannot act on those, and they leak details of the
    machine.  The detail stays available in the log.
    """
    reason = webengine_unavailable_reason().lower()
    if "disabled for this session" in reason:
        return "Disabled for this session."
    if "could not be loaded" in reason:
        return "The web engine could not be loaded on this system."
    if "not installed" in reason:
        return "The QtWebEngine component is not installed."
    return "The web engine is unavailable."


def webengine_modules() -> WebEngineModules:
    """The imported QtWebEngine modules, or raise :class:`WebEngineUnavailable`."""
    _probe()
    if not _AVAILABLE or _MODULES is None:
        raise WebEngineUnavailable(_REASON or "QtWebEngine is unavailable")
    return _MODULES


def set_webengine_override(value: bool | None) -> None:
    """Force :func:`webengine_available` to a fixed answer (tests only).

    ``None`` restores the real probe.
    """
    global _OVERRIDE
    _OVERRIDE = value


def reset_webengine_probe() -> None:
    """Forget the cached probe result (tests only)."""
    global _PROBE_DONE, _AVAILABLE, _REASON, _MODULES, _OVERRIDE
    _PROBE_DONE = False
    _AVAILABLE = False
    _REASON = ""
    _MODULES = None
    _OVERRIDE = None


class WebEngineKit(Protocol):
    """What :class:`~.window.ShopWindow` needs from a web engine.

    Both factories return objects that quack like the Qt classes the window
    uses, so tests can substitute fakes without a GPU, a network or a browser
    process.  See :func:`make_real_kit`.
    """

    def create_shop_profile(self) -> Any:
        """Named, persistent profile for the pinned shop tab (cache capped)."""

    def create_external_profile(self) -> Any:
        """A fresh off-the-record profile for one external tab."""

    def create_shop_view(self, profile: Any, parent: Any, hooks: Any = None) -> Any:
        """A web view bound to ``profile`` that carries the bridge.

        ``hooks`` are the page callbacks (``on_open_new_tab``,
        ``on_navigation_blocked``, ``on_load_failed``) supplied by the window.
        """

    def create_external_view(self, profile: Any, parent: Any, hooks: Any = None) -> Any:
        """A web view bound to ``profile`` that carries **no** bridge."""


def make_real_kit() -> WebEngineKit:
    """The real QtWebEngine kit.  Raises :class:`WebEngineUnavailable` if absent."""
    modules = webengine_modules()
    from .profiles import RealWebEngineKit

    return RealWebEngineKit(modules)


def get_web_engine() -> WebEngineKit | None:
    """The real kit, or ``None`` when the fallback UI should be shown."""
    if not webengine_available():
        return None
    try:
        return make_real_kit()
    except WebEngineUnavailable:
        return None
    except Exception:  # pragma: no cover - never let a broken engine crash the app
        return None


#: Signature of the callable ``ShopWindow`` uses to reach the system browser.
OpenExternalFn = Callable[[str], bool]


def default_open_external(url: str) -> bool:
    """Open ``url`` in the system browser (validated by the caller)."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    return bool(QDesktopServices.openUrl(QUrl(url)))


__all__ = [
    "OpenExternalFn",
    "WebEngineKit",
    "WebEngineModules",
    "WebEngineUnavailable",
    "default_open_external",
    "get_web_engine",
    "make_real_kit",
    "reset_webengine_probe",
    "set_webengine_override",
    "webengine_available",
    "webengine_modules",
    "webengine_unavailable_reason",
    "webengine_unavailable_summary",
]
