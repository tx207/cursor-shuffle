"""Floating toast overlay anchored to the bottom-right corner of the window."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QParallelAnimationGroup, QTimer, QVariantAnimation, Qt
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
)

from ..tokens import (
    TOAST_MARGIN_ABOVE_STATUS,
    TOAST_MARGIN_RIGHT,
    TOAST_STACK_MAX,
    TOAST_WIDTH_MAX,
)

_TOAST_GLYPHS = {"success": "\u2713", "error": "!", "info": "i"}


class ToastOverlay:
    """Owns the floating ``toast_bar`` and keeps it pinned bottom-right.

    One toast is visible at a time (the newest replaces the previous, the
    same behaviour the reveal/hide animations were written for); the
    overlay simply floats above the page content instead of pushing it.
    """

    def __init__(self, window):
        self._window = window
        self._host = window.centralWidget()
        self._installed = False

        bar = QFrame(self._host)
        bar.setObjectName("toastBar")
        bar.setProperty("kind", "success")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.setMaximumWidth(TOAST_WIDTH_MAX)
        toast_layout = QHBoxLayout(bar)
        toast_layout.setContentsMargins(10, 8, 8, 8)
        toast_layout.setSpacing(8)
        self.icon_lbl = QLabel("\u2713")
        self.icon_lbl.setObjectName("toastIcon")
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl = QLabel("")
        self.lbl.setObjectName("toastText")
        self.lbl.setWordWrap(True)
        self.close_btn = QPushButton("\u00d7")
        self.close_btn.setObjectName("toastCloseBtn")
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.clicked.connect(lambda _c=False: window.hide_toast(animated=True))
        toast_layout.addWidget(self.icon_lbl, 0)
        toast_layout.addWidget(self.lbl, 1)
        toast_layout.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.bar = bar
        self.opacity = QGraphicsOpacityEffect(bar)
        self.opacity.setOpacity(1.0)
        bar.setGraphicsEffect(self.opacity)
        bar.setVisible(False)

        self.timer = QTimer(window)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: window.hide_toast(animated=True))

        # Compatibility attributes on the window (tests + handlers).
        window.toast_bar = bar
        window.toast_lbl = self.lbl
        window.toast_icon_lbl = self.icon_lbl
        window.toast_close_btn = self.close_btn
        window._toast_opacity = self.opacity
        window._toast_timer = self.timer

    # --- Positioning --------------------------------------------------------
    def install_event_filter(self) -> None:
        if not self._installed and self._host is not None:
            self._host.installEventFilter(self._window)
            self._installed = True

    def reposition(self) -> None:
        if self._host is None:
            return
        bar = self.bar
        if not bar.isVisible():
            bar.setFixedWidth(TOAST_WIDTH_MAX)
            return
        host = self._host
        margin = TOAST_MARGIN_RIGHT
        width = min(TOAST_WIDTH_MAX, max(200, host.width() - margin * 2))
        bar.setFixedWidth(width)
        bar.adjustSize()
        hint = bar.sizeHint()
        height = max(bar.height(), hint.height())
        status_h = self._status_height()
        x = max(margin, host.width() - width - margin)
        y = max(12, host.height() - height - status_h - TOAST_MARGIN_ABOVE_STATUS)
        bar.move(x, y)
        bar.raise_()

    def _status_height(self) -> int:
        status = self._window.statusBar()
        if status is None or not status.isVisible():
            return 0
        return max(28, status.height())

    # --- Visibility ---------------------------------------------------------
    def stop_animation(self) -> None:
        window = self._window
        group = getattr(window, "_toast_anim_group", None)
        if group is not None:
            window._toast_anim_group = None
            group.stop()
            group.deleteLater()
        self.bar.setMaximumHeight(16777215)
        self.opacity.setOpacity(1.0)

    def show(self, message: str, kind: str, timeout_ms: int) -> None:
        window = self._window
        was_visible = self.bar.isVisible()
        self.stop_animation()
        self.bar.setProperty("kind", kind)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        self.icon_lbl.setText(_TOAST_GLYPHS.get(kind, "\u2713"))
        self.icon_lbl.style().unpolish(self.icon_lbl)
        self.icon_lbl.style().polish(self.icon_lbl)
        self.lbl.setText(message)
        self.bar.setMaximumHeight(16777215)
        self.bar.setVisible(True)
        self.reposition()

        if window.isVisible():
            group = QParallelAnimationGroup(window)
            opacity_anim = QVariantAnimation(group)
            if was_visible:
                opacity_anim.setDuration(120)
                opacity_anim.setStartValue(0.72)
                opacity_anim.setEndValue(1.0)
                opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self.opacity.setOpacity(0.72)
            else:
                self.opacity.setOpacity(0.0)
                opacity_anim.setDuration(150)
                opacity_anim.setStartValue(0.0)
                opacity_anim.setEndValue(1.0)
                opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            opacity_anim.valueChanged.connect(lambda v: self.opacity.setOpacity(float(v)))
            group.addAnimation(opacity_anim)

            def _done() -> None:
                if window._toast_anim_group is group:
                    window._toast_anim_group = None
                self.bar.setMaximumHeight(16777215)
                self.opacity.setOpacity(1.0)
                group.deleteLater()

            group.finished.connect(_done)
            window._toast_anim_group = group
            group.start()
        else:
            self.opacity.setOpacity(1.0)

        self.timer.start(timeout_ms)
        window.statusBar().showMessage(message, timeout_ms)

    def hide(self, *, animated: bool = False) -> None:
        window = self._window
        self.timer.stop()
        start_op = float(self.opacity.opacity())
        self.stop_animation()
        if not animated or not window.isVisible() or not self.bar.isVisible():
            self.bar.setMaximumHeight(16777215)
            self.bar.setVisible(False)
            self.opacity.setOpacity(1.0)
            return

        group = QParallelAnimationGroup(window)
        opacity_anim = QVariantAnimation(group)
        opacity_anim.setDuration(120)
        opacity_anim.setStartValue(start_op)
        opacity_anim.setEndValue(0.0)
        opacity_anim.setEasingCurve(QEasingCurve.Type.InQuad)
        opacity_anim.valueChanged.connect(lambda v: self.opacity.setOpacity(float(v)))
        group.addAnimation(opacity_anim)

        def _done() -> None:
            if window._toast_anim_group is group:
                window._toast_anim_group = None
            self.bar.setVisible(False)
            self.bar.setMaximumHeight(16777215)
            self.opacity.setOpacity(1.0)
            group.deleteLater()

        group.finished.connect(_done)
        window._toast_anim_group = group
        group.start()

    # --- MainWindow eventFilter hook ---------------------------------------
    def handle_host_event(self, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            if self.bar.isVisible():
                self.reposition()
        return False


__all__ = ["ToastOverlay", "TOAST_STACK_MAX"]
