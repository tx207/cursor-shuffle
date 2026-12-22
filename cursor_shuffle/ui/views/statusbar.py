"""Status bar view: left status slot and right platform summary slot."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QLabel

from ..theme.tokens import STATUS_BAR_HEIGHT


class StatusBarView:
    """Owns the two labels in the window status bar."""

    def __init__(self, window):
        self._window = window
        bar = window.statusBar()
        bar.setSizeGripEnabled(False)
        bar.setMinimumHeight(STATUS_BAR_HEIGHT)
        bar.setContentsMargins(14, 0, 14, 0)

        self.left_lbl = QLabel("")
        self.left_lbl.setObjectName("statusMono")
        self.left_lbl.setMinimumWidth(120)
        self.right_lbl = QLabel("")
        self.right_lbl.setObjectName("statusMono")
        self.right_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        bar.addWidget(self.left_lbl, 1)
        bar.addPermanentWidget(self.right_lbl)

        # Compatibility attributes read by handlers and tests.
        window.status_left_lbl = self.left_lbl
        window.status_right_lbl = self.right_lbl
        self.bar = bar
        self._left_full = ""
        self._right_full = ""

    def set_status(self, left: str, right: str) -> None:
        self._left_full = left
        self._right_full = right
        self.refit()

    def refit(self) -> None:
        """Elide the two status labels so the right summary is never clipped."""
        if not self.bar.isVisible():
            # Hidden windows have no meaningful width; keep the full text so
            # callers (and tests) can read the real status.
            if self.left_lbl.text() != self._left_full:
                self.left_lbl.setText(self._left_full)
            if self.right_lbl.text() != self._right_full:
                self.right_lbl.setText(self._right_full)
            return
        available = max(120, self.bar.width() - 36)
        right_metrics = QFontMetrics(self.right_lbl.font())
        right_text = right_metrics.elidedText(
            self._right_full, Qt.TextElideMode.ElideMiddle, max(80, available * 3 // 5)
        )
        right_width = right_metrics.horizontalAdvance(right_text)
        left_metrics = QFontMetrics(self.left_lbl.font())
        left_budget = max(80, available - right_width - 18)
        left_text = left_metrics.elidedText(
            self._left_full, Qt.TextElideMode.ElideRight, left_budget
        )
        if self.left_lbl.text() != left_text:
            self.left_lbl.setText(left_text)
        if self.right_lbl.text() != right_text:
            self.right_lbl.setText(right_text)
        # The stretch slot would otherwise push the permanent right label past
        # the window edge; cap the left label so both always fit.
        cap = max(80, available - right_width - 16)
        if self.left_lbl.maximumWidth() != cap:
            self.left_lbl.setMaximumWidth(cap)

__all__ = ["StatusBarView"]
