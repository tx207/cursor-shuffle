"""Small shared widgets and factories for the flat utility design.

Everything here is styled by objectName through :mod:`stylesheet`; nothing
embeds its own QSS.  ``ButtonFeedbackController`` keeps the historical public
surface (``attach``/``pulse``/``set_busy``/``stop_all`` and the ``_overlay_for``
lookup tests use) but paints a flat, brief confirmation ring instead of the
old ripple/shine gradients.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyle,
    QStyleOptionSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..theme import tokens
from ..theme.icons import icon as svg_icon
from ..theme.icons import pixmap as svg_pixmap


class SettingsComboBox(QComboBox):
    """Keep wheel scrolling on the settings page from changing selections."""

    def wheelEvent(self, event) -> None:
        event.ignore()


class SettingsSpinBox(QSpinBox):
    """Allow page scrolling over numeric settings and show clear +/- controls."""

    def wheelEvent(self, event) -> None:
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)

        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        style = self.style()
        plus_rect = style.subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxUp,
            self,
        )
        minus_rect = style.subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxDown,
            self,
        )

        painter = QPainter(self)
        # Dark appearance keeps the historical slate colour (tests sample the
        # painted pixel); light appearances (light, cute, retro) use a darker
        # glyph for contrast on their pale grounds.
        pal = tokens.palette()
        if pal.is_light:
            color = QColor(pal.text_secondary if self.isEnabled() else pal.text_disabled)
        else:
            color = QColor("#cbd5e1" if self.isEnabled() else "#626b79")
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        half_length = 4
        for rect, draw_vertical in ((plus_rect, True), (minus_rect, False)):
            if not rect.isValid():
                continue
            center = rect.center()
            painter.drawLine(center.x() - half_length, center.y(),
                             center.x() + half_length, center.y())
            if draw_vertical:
                painter.drawLine(center.x(), center.y() - half_length,
                                 center.x(), center.y() + half_length)
        painter.end()


_MODIFIER_KEYS = {
    Qt.Key.Key_Meta: Qt.KeyboardModifier.MetaModifier,
    Qt.Key.Key_Super_L: Qt.KeyboardModifier.MetaModifier,
    Qt.Key.Key_Super_R: Qt.KeyboardModifier.MetaModifier,
    Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier,
    Qt.Key.Key_Alt: Qt.KeyboardModifier.AltModifier,
    Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier,
}
# In the order in which QKeySequence writes them.
_MODIFIER_NAMES = (
    (Qt.KeyboardModifier.MetaModifier, "Meta"),
    (Qt.KeyboardModifier.ControlModifier, "Ctrl"),
    (Qt.KeyboardModifier.AltModifier, "Alt"),
    (Qt.KeyboardModifier.ShiftModifier, "Shift"),
)
_NO_KEYS = (
    0, Qt.Key.Key_unknown, Qt.Key.Key_AltGr, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock, Qt.Key.Key_ScrollLock,
)


class HotkeyEdit(QLineEdit):
    """Shortcut field that is filled in by pressing the shortcut, not by typing it.

    Focusing it (or Enter/Space/a click while it has the focus) starts
    listening. The next shortcut is taken, Esc keeps the old one. It stops
    listening after that, so the new shortcut can be tried straight away.
    """

    captured = Signal(str)
    rejected = Signal(str)  # would take a key away from typing

    def __init__(self, shortcut: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._shortcut = ""
        self._listening = False
        self.setObjectName("monoEdit")
        self.setReadOnly(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_shortcut(shortcut)

    def shortcut(self) -> str:
        return self._shortcut

    def set_shortcut(self, shortcut: str) -> None:
        self._shortcut = QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.PortableText) or shortcut
        self._stop_listening()

    def is_listening(self) -> bool:
        return self._listening

    def _start_listening(self) -> None:
        self._listening = True
        self.clear()  # shows the "press a shortcut" placeholder

    def _stop_listening(self) -> None:
        self._listening = False
        self.setText(self._shortcut)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        if event.reason() not in (Qt.FocusReason.ActiveWindowFocusReason, Qt.FocusReason.PopupFocusReason):
            self._start_listening()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._stop_listening()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        self._start_listening()

    def event(self, event) -> bool:
        if self._listening:
            if event.type() == QEvent.Type.ShortcutOverride:
                event.accept()  # the app's own shortcuts must not run now
                return True
            if event.type() == QEvent.Type.KeyPress:
                # Before QWidget takes Tab; only a plain Tab moves the focus.
                held = event.modifiers() & ~Qt.KeyboardModifier.ShiftModifier
                if event.key() not in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) or held:
                    self.keyPressEvent(event)
                    return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if not self._listening:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                self._start_listening()
            else:
                super().keyPressEvent(event)
            return
        event.accept()
        key = event.key()
        modifiers = event.modifiers()
        if key in _MODIFIER_KEYS:
            self._show_held(modifiers | _MODIFIER_KEYS[key])
            return
        if event.isAutoRepeat() or key in _NO_KEYS:
            return
        if key == Qt.Key.Key_Escape and modifiers == Qt.KeyboardModifier.NoModifier:
            self._stop_listening()
            return
        if key == Qt.Key.Key_Backtab:
            key = Qt.Key.Key_Tab
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            key = self._unshifted_digit(event) or key
        bits = sum(flag.value for flag, _name in _MODIFIER_NAMES if modifiers & flag)
        shortcut = QKeySequence(bits | int(key)).toString(QKeySequence.SequenceFormat.PortableText)
        if not shortcut:
            return
        types_text = not bits & ~Qt.KeyboardModifier.ShiftModifier.value
        if types_text and not (
            Qt.Key.Key_F1 <= key <= Qt.Key.Key_F35 or key in (Qt.Key.Key_Print, Qt.Key.Key_Pause)
        ):
            self.clear()
            self.rejected.emit(shortcut)
            return
        self.set_shortcut(shortcut)
        self.captured.emit(self._shortcut)

    def keyReleaseEvent(self, event) -> None:
        if self._listening and event.key() in _MODIFIER_KEYS:
            self._show_held(event.modifiers() & ~_MODIFIER_KEYS[event.key()])
        super().keyReleaseEvent(event)

    def _show_held(self, modifiers) -> None:
        self.setText("".join(f"{name}+" for flag, name in _MODIFIER_NAMES if modifiers & flag))

    @staticmethod
    def _unshifted_digit(event) -> int:
        """Shift+1 arrives as "!", which GNOME cannot bind; return the "1" behind it."""
        if sys.platform == "win32":
            code = event.nativeVirtualKey()
            return code if 0x30 <= code <= 0x39 else 0
        code = event.nativeScanCode()
        return Qt.Key.Key_0 + (code - 9) % 10 if 10 <= code <= 19 else 0


class ElidedLabel(QLabel):
    """One-line label that ends in "…" instead of widening its layout.

    Only the painted text is shortened; ``text()`` stays complete.
    """

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:
        rect = self.contentsRect()
        painter = QPainter(self)
        self.drawFrame(painter)  # the background and border of the stylesheet
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(
            rect,
            self.alignment(),
            self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width()),
        )
        painter.end()


class ReflowRow(QWidget):
    """Two groups of controls sharing one line, stacked when they do not fit.

    The parent layout ignores this row's width, so a narrow window restacks
    the row instead of pushing the whole panel past the window edge.
    """

    def __init__(self, *groups: QBoxLayout, spacing: int = 6):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._groups = groups
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        for index, group in enumerate(groups):
            self._box.addLayout(group, 1 if index == 0 else 0)
        self.set_spacing(spacing)

    def set_spacing(self, spacing: int) -> None:
        for layout in (self._box, *self._groups):
            layout.setSpacing(spacing)

    def is_stacked(self) -> bool:
        return self._box.direction() == QBoxLayout.Direction.TopToBottom

    def event(self, event) -> bool:
        handled = super().event(event)
        # LayoutRequest covers changed content: translations, hidden buttons.
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            margins = self._box.contentsMargins()
            needed = margins.left() + margins.right()
            needed += self._box.spacing() * (len(self._groups) - 1)
            needed += sum(group.minimumSize().width() for group in self._groups)
            direction = (
                QBoxLayout.Direction.TopToBottom
                if needed > self.width()
                else QBoxLayout.Direction.LeftToRight
            )
            if direction != self._box.direction():
                self._box.setDirection(direction)
                # A stacked row is taller; the parent must learn it before it
                # places the siblings below.
                self.updateGeometry()
                if self.parentWidget() is not None and self.parentWidget().layout() is not None:
                    self.parentWidget().layout().invalidate()
        return handled


class _ButtonFeedbackOverlay(QWidget):
    """Flat confirmation ring / busy outline drawn over a button.

    No gradients, glows or ripples: hover/press feedback is done by the
    stylesheet, and this overlay only adds a brief accent ring on
    ``pulse()`` and a subtle animated outline while a button is busy.
    """

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setGeometry(button.rect())
        self.hide()

        self._pulse_strength = 0.0
        self._pulse_kind = "success"
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setDuration(320)
        self._pulse_anim.setStartValue(1.0)
        self._pulse_anim.setEndValue(0.0)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pulse_anim.valueChanged.connect(self._on_pulse_value)
        self._pulse_anim.finished.connect(self._maybe_hide)

        self._busy = False
        self._busy_pos = 0.0
        self._busy_anim = QVariantAnimation(self)
        self._busy_anim.setDuration(1100)
        self._busy_anim.setStartValue(0.0)
        self._busy_anim.setEndValue(1.0)
        self._busy_anim.setLoopCount(-1)
        self._busy_anim.valueChanged.connect(self._on_busy_value)

        self._hover_active = False
        self._press_strength = 0.0
        self._press_anim = QVariantAnimation(self)
        self._press_anim.setDuration(135)
        self._press_anim.setStartValue(1.0)
        self._press_anim.setEndValue(0.0)
        self._press_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_anim.valueChanged.connect(self._on_press_value)
        self._press_anim.finished.connect(self._maybe_hide)

    # --- Compatibility helpers -------------------------------------------
    def _ensure_visible(self) -> None:
        if not self._button.isVisible():
            return
        self.setGeometry(self._button.rect())
        self.show()
        self.raise_()

    def _is_active(self) -> bool:
        return (
            self._busy
            or self._pulse_strength > 0.005
            or self._press_strength > 0.005
            or self._hover_active
        )

    def _maybe_hide(self) -> None:
        if not self._is_active():
            self.hide()

    def _on_pulse_value(self, value) -> None:
        self._pulse_strength = float(value)
        self.update()

    def _on_busy_value(self, value) -> None:
        self._busy_pos = float(value)
        self.update()

    def _on_press_value(self, value) -> None:
        self._press_strength = float(value)
        self.update()

    def set_hovered(self, hovered: bool) -> None:
        # Hover visuals come from the stylesheet; the overlay only tracks the
        # state so a pending ring survives the pointer leaving the button.
        self._hover_active = bool(hovered)
        if hovered and self._button.isVisible():
            self._ensure_visible()
        elif not hovered:
            self._maybe_hide()

    def set_pressed(self, pressed: bool) -> None:
        """Flash a flat press tint; fades out after release."""
        if not self._button.isEnabled():
            return
        self._press_anim.stop()
        if pressed:
            self._press_strength = 1.0
            self._ensure_visible()
            self.update()
        elif self._press_strength > 0.0:
            self._press_anim.start()

    def pulse(self, kind: str = "success") -> None:
        if not self._button.isEnabled():
            return
        self._pulse_kind = kind
        self._pulse_strength = 1.0
        self._pulse_anim.stop()
        self._ensure_visible()
        self._pulse_anim.start()

    def set_busy(self, busy: bool) -> None:
        if self._busy == busy:
            return
        self._busy = busy
        if busy:
            self._ensure_visible()
            self._busy_anim.start()
        else:
            self._busy_anim.stop()
            self._maybe_hide()
            self.update()

    def stop_all(self) -> None:
        self._busy = False
        self._hover_active = False
        self._pulse_strength = 0.0
        self._press_strength = 0.0
        for anim in (self._pulse_anim, self._busy_anim, self._press_anim):
            anim.stop()
        self.hide()

    # --- Painting ---------------------------------------------------------
    def paintEvent(self, event) -> None:
        if not self._is_active():
            return
        w = float(self.width())
        h = float(self.height())
        if w <= 1.0 or h <= 1.0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = 6.0
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        painter.setClipPath(clip_path)

        if self._busy:
            alpha = int(200 * (0.35 + 0.65 * abs(0.5 - self._busy_pos) * 2.0))
            pen = QPen(QColor(tokens.palette().warning))
            pen.setWidthF(1.5)
            pen.setColor(QColor(
                pen.color().red(), pen.color().green(), pen.color().blue(), max(80, alpha)
            ))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), radius, radius)

        if self._press_strength > 0.005:
            pal = tokens.palette()
            tint = QColor(pal.accent)
            tint.setAlpha(int(46 * self._press_strength))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)

        if self._pulse_strength > 0.005:
            pal = tokens.palette()
            if self._pulse_kind == "error":
                ring = QColor(pal.danger)
            elif self._pulse_kind == "info":
                ring = QColor(pal.info)
            else:
                ring = QColor(pal.accent)
            ring.setAlpha(int(230 * self._pulse_strength))
            pen = QPen(ring, 1.6)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), radius, radius)
        painter.end()


class ButtonFeedbackController(QObject):
    """Installs pointing-hand cursor and flat pulse/busy feedback on buttons."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._overlays: dict[int, _ButtonFeedbackOverlay] = {}

    def _overlay_for(self, button: QPushButton, *, create: bool = True):
        btn_id = id(button)
        overlay = self._overlays.get(btn_id)
        if overlay is None and create:
            overlay = _ButtonFeedbackOverlay(button)
            self._overlays[btn_id] = overlay
            button.destroyed.connect(
                lambda _obj=None, bid=btn_id: self._overlays.pop(bid, None)
            )
        return overlay

    @staticmethod
    def _sync_cursor(widget: QWidget) -> None:
        if widget.isEnabled():
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            widget.unsetCursor()

    def attach(self, root: QWidget) -> None:
        """Attach pointer-cursor feedback to interactive controls under ``root``."""
        buttons = list(root.findChildren(QPushButton))
        if isinstance(root, QPushButton):
            buttons.insert(0, root)
        for btn in buttons:
            if btn.property("_cs_feedback_installed"):
                continue
            btn.setProperty("_cs_feedback_installed", True)
            btn.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            self._sync_cursor(btn)
            btn.installEventFilter(self)
            btn.pressed.connect(self._on_button_pressed)
            btn.released.connect(self._on_button_released)

        for control_cls in (QCheckBox, QSlider):
            for ctrl in root.findChildren(control_cls):
                if ctrl.property("_cs_cursor_installed"):
                    continue
                ctrl.setProperty("_cs_cursor_installed", True)
                self._sync_cursor(ctrl)
                ctrl.installEventFilter(self)

    def _on_button_pressed(self) -> None:
        """Use Qt activation signals for mouse and keyboard feedback alike."""
        button = self.sender()
        if not isinstance(button, QPushButton) or not button.isEnabled():
            return
        overlay = self._overlay_for(button, create=True)
        if overlay is not None:
            overlay.set_pressed(True)

    def _on_button_released(self) -> None:
        button = self.sender()
        if isinstance(button, QPushButton):
            overlay = self._overlay_for(button, create=False)
            if overlay is not None:
                overlay.set_pressed(False)

    def pulse(self, button: QPushButton | None, kind: str = "success") -> None:
        if button is None or not button.isEnabled():
            return
        overlay = self._overlay_for(button, create=True)
        if overlay is not None:
            overlay.pulse(kind)

    def set_busy(self, button: QPushButton | None, busy: bool) -> None:
        if button is None:
            return
        overlay = self._overlay_for(button, create=busy)
        if overlay is not None:
            overlay.set_busy(busy)

    def stop_all(self) -> None:
        for overlay in list(self._overlays.values()):
            try:
                overlay.stop_all()
            except RuntimeError:
                pass

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if isinstance(obj, QPushButton):
            if etype in (QEvent.Type.HoverEnter, QEvent.Type.Enter):
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.set_hovered(True)
            elif etype in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.set_hovered(False)
            elif etype == QEvent.Type.Show:
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None and overlay._is_active():
                    overlay._ensure_visible()
            elif etype == QEvent.Type.Resize:
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.setGeometry(obj.rect())
            elif etype == QEvent.Type.Hide:
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.stop_all()
            elif etype == QEvent.Type.EnabledChange:
                self._sync_cursor(obj)
                if not obj.isEnabled():
                    overlay = self._overlay_for(obj, create=False)
                    if overlay is not None:
                        overlay.stop_all()
        elif isinstance(obj, (QCheckBox, QSlider)) and etype == QEvent.Type.EnabledChange:
            self._sync_cursor(obj)
        return False


# --- Factories / building blocks ---------------------------------------------


def make_card(object_name: str = "card") -> QFrame:
    """Create a flat hairline-bordered card."""
    card = QFrame()
    card.setObjectName(object_name)
    return card


def make_section_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("sectionTitle")
    return lbl


def make_pill(text: str, object_name: str = "positionPill") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName(object_name)
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lbl


def make_info_btn(tooltip: str, on_click) -> QPushButton:
    """Subtle circular info button."""
    btn = QPushButton("i")
    btn.setObjectName("infoBtn")
    btn.setFixedSize(24, 24)
    btn.setToolTip(tooltip)
    btn.clicked.connect(on_click)
    return btn


def make_icon_button(icon_name: str, tooltip: str = "", *, size: int = 30, flat: bool = True) -> QPushButton:
    """Square icon-only button (inline SVG, no text)."""
    btn = QPushButton()
    btn.setObjectName("iconBtn" if flat else "")
    if flat:
        btn.setProperty("flat", True)
    btn.setFixedSize(size, size)
    btn.setIconSize(QSize(max(14, size - 12), max(14, size - 12)))
    btn.setToolTip(tooltip)
    _refresh_icon(btn, icon_name)
    return btn


def _refresh_icon(btn: QPushButton, icon_name: str) -> None:
    pal = tokens.palette()
    btn.setIcon(svg_icon(icon_name, pal.text_secondary, 18))
    btn.setProperty("_iconName", icon_name)


def refresh_button_icon(btn: QPushButton, icon_name: str | None = None) -> None:
    """Re-colour an inline SVG icon button for the active appearance."""
    name = icon_name or btn.property("_iconName")
    if not name:
        return
    pal = tokens.palette()
    color = pal.accent if btn.isChecked() else pal.text_secondary
    btn.setIcon(svg_icon(str(name), color, 18))


def make_separator() -> QFrame:
    sep = QFrame()
    sep.setObjectName("separator")
    sep.setFixedHeight(1)
    return sep


def make_state_panel(icon_name: str, title: str, body: str) -> tuple[QFrame, QLabel, QLabel, QLabel]:
    """Centered empty/no-results/incomplete state card.

    Returns ``(panel, icon_label, title_label, body_label)`` so callers can
    update the texts when the language or data changes.
    """
    panel = QFrame()
    panel.setObjectName("statePanel")
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(24, 28, 24, 28)
    lay.setSpacing(10)
    # Center the group vertically only.  A fully-centered layout (or a
    # per-widget AlignCenter) sizes labels by their single-line size hint,
    # so wordWrap never gets the panel's content width and long titles/body
    # text overflow the panel edges instead of wrapping inside it.  The
    # labels therefore fill the layout width and center their *text*; only
    # the fixed-size icon is centered as a widget.
    lay.setAlignment(Qt.AlignmentFlag.AlignVCenter)

    icon_lbl = QLabel()
    icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon_lbl.setFixedSize(40, 40)
    pal = tokens.palette()
    icon_lbl.setPixmap(svg_pixmap(icon_name, pal.text_muted, 28))
    lay.addWidget(icon_lbl, alignment=Qt.AlignmentFlag.AlignHCenter)

    title_lbl = QLabel(title)
    title_lbl.setObjectName("stateTitle")
    title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title_lbl.setWordWrap(True)
    lay.addWidget(title_lbl)

    body_lbl = QLabel(body)
    body_lbl.setObjectName("stateBody")
    body_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    body_lbl.setWordWrap(True)
    body_lbl.setMaximumWidth(420)
    lay.addWidget(body_lbl)
    return panel, icon_lbl, title_lbl, body_lbl


def refresh_state_panel(state, icon_name: str) -> None:
    panel, icon_lbl, _title, _body = state
    icon_lbl.setPixmap(svg_pixmap(icon_name, tokens.palette().text_muted, 28))


def is_windows() -> bool:
    return sys.platform == "win32"


__all__ = [
    "ButtonFeedbackController",
    "ElidedLabel",
    "HotkeyEdit",
    "ReflowRow",
    "SettingsComboBox",
    "SettingsSpinBox",
    "make_card",
    "make_icon_button",
    "make_info_btn",
    "make_pill",
    "make_section_title",
    "make_separator",
    "make_state_panel",
    "refresh_button_icon",
    "refresh_state_panel",
]
