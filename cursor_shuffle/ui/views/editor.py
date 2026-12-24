"""Editor tab: still "Coming soon", with a bridge to the companion app.

The editor itself is the separate ``CsEditor`` app, not part of Cursor
Shuffle. This view keeps the placeholder on screen, but when the tab is
opened it asks ``core.editor_bridge`` whether ``CsEditor`` is installed
and, if so, starts it automatically. Nothing changes visually when the
companion is absent.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...core import editor_bridge


class EditorView(QWidget):
    """The Editor page: a coming-soon placeholder over the bridge."""

    def __init__(self, window):
        super().__init__()
        self._window = window
        self.setObjectName("editorPage")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = window._translated_label("editor_coming_soon")
        title.setObjectName("stateTitle")
        layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        self._launched = False
        # Injectable so tests can point the bridge at a fake install.
        self._find = editor_bridge.find_editor
        self._launch = editor_bridge.launch_editor

    def check_and_launch(self) -> bool:
        """Start ``CsEditor`` once per session when it is installed.

        Returns whether the app was started. A missing install leaves the
        placeholder untouched, and a failed start is retried next time the
        tab opens.
        """
        if self._launched:
            return True
        settings = getattr(self._window, "settings", None) or {}
        editor = self._find(settings.get("cseditor_path"))
        if editor is None:
            return False
        if not self._launch(editor):
            self._window.show_toast(
                self._window.tr_key("editor_launch_failed", name=editor_bridge.EDITOR_APP_NAME),
                kind="error",
                timeout_ms=3000,
            )
            return False
        self._launched = True
        self._window.show_toast(
            self._window.tr_key("editor_opened", name=editor_bridge.EDITOR_APP_NAME),
            kind="success",
            timeout_ms=2500,
        )
        return True
