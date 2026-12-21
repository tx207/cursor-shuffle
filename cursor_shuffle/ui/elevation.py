"""Elevation emulation for the Corporate Clean appearance.

Qt stylesheets cannot express the Corporate Clean spec's ``box-shadow``,
``transform`` (hover lift / active scale) or offset focus ring, so this
module emulates all three with the mechanisms Qt does offer:

* **Box shadow** — a :class:`QGraphicsDropShadowEffect` per elevated widget,
  animated (150 ms, ease-out) between the spec's rest step
  (``0 1px 2px rgba(15,23,42,.06)``) and hover step
  (``0 4px 12px rgba(15,23,42,.08)``).  Qt's blur kernel is wider than a CSS
  blur radius, so the rest blur is widened slightly to stay visible.
* **Hover lift / active scale** — the widget geometry is shifted up 2 px on
  hover (the deepening shadow does most of the visual work) and shrunk to
  98% around its centre while a primary button is pressed.  Both moves are
  guarded: the original geometry is only restored when the widget still sits
  exactly where the emulation put it, so a layout that reclaims the widget
  mid-hover/press (resize, repolish) always wins.
* **Offset focus ring** — a transparent sibling overlay paints the spec's
  ring: a 2 px gap in the canvas colour, then a 2 px Action Blue
  (``border_focus``) rounded rect outside it.  It follows the focused
  widget's geometry and never takes focus or mouse events itself.

Only the ``corporate`` appearance is elevated; dark/light keep their flat
look.  :func:`sync_elevation` is called by ``stylesheet.apply_*`` after every
appearance change, and the controller (installed once on the application)
also attaches lazily to widgets shown later (dialogs, menus, other pages)
while Corporate is active.  Widgets that already carry a graphics effect
(the toast's opacity effect, the page-fade effect) are skipped — Qt allows
only one effect per widget.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import weakref

try:
    import shiboken6
except ImportError:  # pragma: no cover - PySide6 always ships shiboken6
    shiboken6 = None

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QToolButton,
    QGraphicsDropShadowEffect,
    QWidget,
)

from . import tokens

# --- Corporate Clean elevation specs -----------------------------------------
# (offset_y, blur_radius, shadow alpha) for the two spec shadow steps.
_SHADOW_RGB = (15, 23, 42)
_SHADOW_REST = (1.0, 4.0, 18)
_SHADOW_HOVER = (4.0, 12.0, 30)
_PRESSED_PROGRESS = 0.35  # active drops the lift: shadow relaxes toward rest
_ANIMATION_MS = 150  # spec: ease-out, nothing over 200ms
_LIFT_PX = 2
_PRESS_SCALE = 0.98

_RING_GAP = 2
_RING_WIDTH = 2
_RING_MARGIN = 1  # antialiasing breathing room outside the ring band
_RING_EXPAND = _RING_GAP + _RING_WIDTH + _RING_MARGIN

_CARD_OBJECT_NAMES = frozenset({"card", "actionBar", "statePanel", "previewWell"})
# toastBar is deliberately absent: it permanently carries a
# QGraphicsOpacityEffect for its fade animation (one effect per widget).
_BUTTON_OBJECT_NAMES = frozenset({"primaryBtn", "accentGhostBtn"})
_RING_TYPES = (QPushButton, QToolButton, QComboBox, QSpinBox, QLineEdit, QPlainTextEdit, QTextEdit)
_WATCHED_EVENTS = frozenset(
    {
        QEvent.Type.Enter,
        QEvent.Type.Leave,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.Show,
        QEvent.Type.Hide,
        QEvent.Type.Move,
        QEvent.Type.Resize,
        QEvent.Type.EnabledChange,
        QEvent.Type.FocusIn,
        QEvent.Type.FocusOut,
    }
)


def _kind_for(widget: object) -> str | None:
    """Return the elevation kind for ``widget`` (``card``/``button``/``popup``)."""
    if isinstance(widget, (QMenu, QDialog)):
        return "popup"
    if isinstance(widget, QPushButton):
        return "button" if widget.objectName() in _BUTTON_OBJECT_NAMES else None
    if isinstance(widget, QFrame):
        return "card" if widget.objectName() in _CARD_OBJECT_NAMES else None
    return None


def _ring_radius(widget: QWidget) -> int:
    """Corporate corner radius of a ring target, mirroring the stylesheet."""
    if widget.objectName() == "infoBtn":
        return 15
    if widget.objectName() == "viewTabBtn":
        return 9
    return 8


@dataclass
class _Entry:
    widget_ref: weakref.ref
    kind: str
    effect: QGraphicsDropShadowEffect | None = None
    anim: QVariantAnimation | None = field(default=None, repr=False)
    progress: float = 0.0
    hovered: bool = False
    pressed: bool = False
    base_pos: QPoint | None = None       # pre-lift position
    press_rect: QRect | None = None      # pre-scale geometry
    pressed_rect: QRect | None = None    # shrunk geometry we applied

    def widget(self) -> QWidget | None:
        w = self.widget_ref()
        return w if isinstance(w, QWidget) else None


class _FocusRing(QWidget):
    """Transparent sibling that paints the offset focus ring around a widget."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.radius = 8
        self.gap_color = QColor("#f8fafc")
        self.ring_color = QColor("#3b82f6")

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name
        super().paintEvent(event)
        rect = self.rect().adjusted(_RING_EXPAND, _RING_EXPAND, -_RING_EXPAND, -_RING_EXPAND)
        if rect.width() < 4 or rect.height() < 4:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = float(self.radius)
        # Gap band: everything between the widget edge and the ring, painted
        # in the canvas colour so the ring floats off the widget (spec:
        # 0 0 0 2px canvas, 0 0 0 4px Action Blue).
        gap_outer = QRectF(rect).adjusted(-_RING_GAP, -_RING_GAP, _RING_GAP, _RING_GAP)
        fill_path = QPainterPath()
        fill_path.setFillRule(Qt.FillRule.OddEvenFill)
        fill_path.addRoundedRect(gap_outer, radius + _RING_GAP, radius + _RING_GAP)
        fill_path.addRoundedRect(QRectF(rect), radius, radius)
        painter.fillPath(fill_path, self.gap_color)
        # Ring band: 2px Action Blue stroke centred _RING_GAP+1px outside.
        ring_rect = QRectF(rect).adjusted(
            -(_RING_GAP + _RING_WIDTH / 2),
            -(_RING_GAP + _RING_WIDTH / 2),
            _RING_GAP + _RING_WIDTH / 2,
            _RING_GAP + _RING_WIDTH / 2,
        )
        ring_radius = radius + _RING_GAP + _RING_WIDTH / 2
        painter.setPen(QPen(self.ring_color, _RING_WIDTH))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(ring_rect, ring_radius, ring_radius)
        painter.end()


class ElevationController(QObject):
    """Application-wide owner of shadow/lift/ring emulation state."""

    def __init__(self, app):
        super().__init__(app)
        self._app_ref = weakref.ref(app)
        self._entries: dict[int, _Entry] = {}
        self._ring: _FocusRing | None = None
        self._ring_target_ref: weakref.ReferenceType | None = None
        app.installEventFilter(self)
        focus_changed = getattr(app, "focusChanged", None)
        if focus_changed is not None:
            focus_changed.connect(self._on_focus_changed)

    # --- Introspection for tests/diagnostics --------------------------------
    @property
    def focus_ring(self) -> _FocusRing | None:
        return self._live_ring()

    def _live_ring(self) -> _FocusRing | None:
        """The ring widget, or ``None`` once its C++ object is gone.

        The ring is a child of the focused widget's parent, so deleting that
        subtree (closing a window/dialog) destroys it while this controller
        still holds a Python reference to the dead wrapper.
        """
        ring = self._ring
        if ring is None:
            return None
        if shiboken6 is not None and not shiboken6.isValid(ring):
            self._ring = None
            return None
        return ring

    def _is_active(self) -> bool:
        return tokens.active_mode() == "corporate"

    # --- Attachment ----------------------------------------------------------
    def sync(self, root: QWidget | None = None) -> None:
        """Attach/detach elevation to match the active appearance.

        With ``root`` given, only that subtree is scanned (used for lazily
        shown windows); without it every top-level widget is rescanned and
        entries that no longer exist or qualify are detached.
        """
        if not self._is_active():
            for wid in list(self._entries):
                self._forget(wid, detach=True)
            self._hide_ring()
            return
        app = self._app_ref()
        roots = [root] if root is not None else list(app.topLevelWidgets()) if app else []
        seen: set[int] = set()
        for top in roots:
            for widget in self._candidates(top):
                if self._attach(widget) is not None:
                    seen.add(id(widget))
        if root is None:
            for wid in list(self._entries):
                if wid not in seen:
                    self._forget(wid, detach=True)
        # A widget may already hold focus when Corporate is switched on.
        if app is not None:
            focused = app.focusWidget()
            if focused is not None and self._is_ring_target(focused):
                self._show_ring(focused)

    def _candidates(self, root: QWidget):
        yield root
        yield from root.findChildren(QFrame)
        yield from root.findChildren(QPushButton)
        yield from root.findChildren(QMenu)
        yield from root.findChildren(QDialog)

    def _attach(self, widget: QWidget) -> _Entry | None:
        kind = _kind_for(widget)
        if kind is None:
            return None
        wid = id(widget)
        existing = self._entries.get(wid)
        if existing is not None and existing.widget() is widget:
            return existing
        effect = widget.graphicsEffect()
        if effect is not None and not isinstance(effect, QGraphicsDropShadowEffect):
            return None  # foreign effect (toast fade, page fade): leave it be
        entry = _Entry(widget_ref=weakref.ref(widget), kind=kind)
        if effect is None:
            effect = QGraphicsDropShadowEffect(widget)
            effect.setColor(QColor(*_SHADOW_RGB, _SHADOW_REST[2]))
            widget.setGraphicsEffect(effect)
        entry.effect = effect
        entry.progress = 1.0 if kind == "popup" else 0.0
        anim = QVariantAnimation(self)
        anim.setDuration(_ANIMATION_MS)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda v, wid=wid: self._on_anim_value(wid, v))
        entry.anim = anim
        self._entries[wid] = entry
        self._apply_progress(entry, entry.progress)
        widget.destroyed.connect(lambda _o=None, wid=wid: self._forget(wid, detach=False))
        return entry

    def _forget(self, wid: int, *, detach: bool) -> None:
        entry = self._entries.pop(wid, None)
        if entry is None:
            return
        if entry.anim is not None:
            entry.anim.stop()
        widget = entry.widget()
        if widget is None:
            return
        if detach:
            self._restore_lift(entry)
            self._restore_press(entry)
            if entry.effect is not None and widget.graphicsEffect() is entry.effect:
                widget.setGraphicsEffect(None)
        if self._ring_target_ref is not None and self._ring_target_ref() is widget:
            self._hide_ring()

    # --- Shadow animation ----------------------------------------------------
    def _apply_progress(self, entry: _Entry, progress: float) -> None:
        entry.progress = float(progress)
        effect = entry.effect
        if effect is None:
            return
        p = max(0.0, min(1.0, entry.progress))
        offset = _SHADOW_REST[0] + (_SHADOW_HOVER[0] - _SHADOW_REST[0]) * p
        blur = _SHADOW_REST[1] + (_SHADOW_HOVER[1] - _SHADOW_REST[1]) * p
        alpha = round(_SHADOW_REST[2] + (_SHADOW_HOVER[2] - _SHADOW_REST[2]) * p)
        effect.setOffset(0.0, offset)
        effect.setBlurRadius(blur)
        effect.setColor(QColor(*_SHADOW_RGB, alpha))

    def _on_anim_value(self, wid: int, value) -> None:
        entry = self._entries.get(wid)
        if entry is not None:
            self._apply_progress(entry, float(value))

    def _animate_to(self, entry: _Entry, target: float) -> None:
        if entry.anim is None or entry.kind == "popup":
            self._apply_progress(entry, target)
            return
        entry.anim.stop()
        entry.anim.setStartValue(entry.progress)
        entry.anim.setEndValue(target)
        entry.anim.start()

    # --- Lift / press geometry ----------------------------------------------
    def _lift(self, entry: _Entry) -> None:
        widget = entry.widget()
        if widget is None or entry.base_pos is not None or entry.kind == "popup":
            return
        if not widget.isEnabled() or not widget.isVisible():
            return
        # Moving up under a cursor hugging the bottom edge would fire
        # leave/enter and flicker; the shadow still deepens in that case.
        local = widget.mapFromGlobal(QCursor.pos())
        if local.y() >= widget.height() - _LIFT_PX:
            return
        pos = widget.pos()
        entry.base_pos = QPoint(pos)
        widget.move(pos.x(), pos.y() - _LIFT_PX)

    def _restore_lift(self, entry: _Entry) -> None:
        widget = entry.widget()
        if widget is None or entry.base_pos is None:
            return
        base, entry.base_pos = entry.base_pos, None
        # Only put the widget back if it is still exactly where the lift
        # left it; a layout that reclaimed it meanwhile is authoritative.
        if widget.pos() == QPoint(base.x(), base.y() - _LIFT_PX):
            widget.move(base)

    def _press_scale(self, entry: _Entry) -> None:
        widget = entry.widget()
        if widget is None or entry.press_rect is not None:
            return
        geo = widget.geometry()
        entry.press_rect = QRect(geo)
        new_w = max(1, round(geo.width() * _PRESS_SCALE))
        new_h = max(1, round(geo.height() * _PRESS_SCALE))
        entry.pressed_rect = QRect(
            geo.x() + (geo.width() - new_w) // 2,
            geo.y() + (geo.height() - new_h) // 2,
            new_w,
            new_h,
        )
        widget.setGeometry(entry.pressed_rect)

    def _restore_press(self, entry: _Entry) -> None:
        widget = entry.widget()
        if widget is None or entry.press_rect is None:
            entry.press_rect = entry.pressed_rect = None
            return
        original, shrunk = entry.press_rect, entry.pressed_rect
        entry.press_rect = entry.pressed_rect = None
        if shrunk is not None and widget.geometry() == shrunk:
            widget.setGeometry(original)

    # --- State transitions ----------------------------------------------------
    def _entry_chain(self, obj: object) -> list[_Entry]:
        """Entries for ``obj`` and each elevated ancestor, deepest first."""
        chain: list[_Entry] = []
        widget = obj if isinstance(obj, QWidget) else None
        while widget is not None:
            entry = self._entries.get(id(widget))
            if entry is not None and entry.widget() is widget:
                chain.append(entry)
            widget = widget.parentWidget()
        return chain

    def _refresh_entry(self, entry: _Entry) -> None:
        widget = entry.widget()
        if widget is None or entry.kind == "popup":
            return
        enabled = widget.isEnabled()
        hovered = entry.hovered and enabled
        if entry.pressed and enabled:
            target = _PRESSED_PROGRESS
        elif hovered:
            target = 1.0
        else:
            target = 0.0
        self._animate_to(entry, target)
        if hovered and not entry.pressed:
            self._lift(entry)
        else:
            self._restore_lift(entry)

    def _set_hovered(self, entry: _Entry, hovered: bool) -> None:
        if entry.hovered == hovered:
            return
        entry.hovered = hovered
        self._refresh_entry(entry)

    def _cursor_inside(self, entry: _Entry) -> bool:
        widget = entry.widget()
        if widget is None:
            return False
        return widget.rect().contains(widget.mapFromGlobal(QCursor.pos()))

    # --- Focus ring ------------------------------------------------------------
    def _is_ring_target(self, widget: object) -> bool:
        return (
            isinstance(widget, _RING_TYPES)
            and widget.isEnabled()
            and widget.isVisible()
            and widget.focusPolicy() != Qt.FocusPolicy.NoFocus
        )

    def _on_focus_changed(self, _old, new) -> None:
        if self._is_active() and new is not None and self._is_ring_target(new):
            self._show_ring(new)
        else:
            self._hide_ring()

    def _show_ring(self, target: QWidget) -> None:
        parent = target.parentWidget()
        if parent is None:
            self._hide_ring()
            return
        ring = self._live_ring()
        if ring is None or ring.parentWidget() is not parent:
            if ring is not None:
                ring.deleteLater()
            ring = _FocusRing(parent)
            self._ring = ring
        pal = tokens.palette()
        ring.radius = _ring_radius(target)
        ring.gap_color = QColor(pal.bg_app)
        ring.ring_color = QColor(pal.border_focus)
        self._ring_target_ref = weakref.ref(target)
        if not target.property("_csRingGuard"):
            target.setProperty("_csRingGuard", True)
            target.destroyed.connect(lambda _o=None: self._hide_ring())
        self._sync_ring()
        ring.show()
        ring.raise_()
        ring.update()

    def _hide_ring(self) -> None:
        self._ring_target_ref = None
        ring = self._live_ring()
        if ring is not None:
            ring.hide()

    def _sync_ring(self) -> None:
        target = self._ring_target_ref() if self._ring_target_ref else None
        ring = self._live_ring()
        if target is None or ring is None:
            return
        geo = target.geometry()
        ring.setGeometry(
            geo.x() - _RING_EXPAND,
            geo.y() - _RING_EXPAND,
            geo.width() + 2 * _RING_EXPAND,
            geo.height() + 2 * _RING_EXPAND,
        )
        ring.raise_()

    # --- Application-wide event filter ----------------------------------------
    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt override name
        etype = event.type()
        if etype not in _WATCHED_EVENTS:
            return False
        if not self._is_active():
            return False
        if etype == QEvent.Type.Show:
            self._on_show(obj)
        elif etype == QEvent.Type.Enter:
            for entry in self._entry_chain(obj):
                self._set_hovered(entry, True)
        elif etype == QEvent.Type.Leave:
            for entry in self._entry_chain(obj):
                if not self._cursor_inside(entry):
                    self._set_hovered(entry, False)
        elif etype == QEvent.Type.MouseButtonPress:
            entry = self._entries.get(id(obj)) if isinstance(obj, QWidget) else None
            if entry is not None and entry.kind == "button" and entry.widget() is obj:
                entry.pressed = True
                self._restore_lift(entry)  # active drops the lift (spec)
                self._refresh_entry(entry)
                self._press_scale(entry)
        elif etype == QEvent.Type.MouseButtonRelease:
            entry = self._entries.get(id(obj)) if isinstance(obj, QWidget) else None
            if entry is not None and entry.pressed and entry.widget() is obj:
                entry.pressed = False
                self._restore_press(entry)
                if not self._cursor_inside(entry):
                    entry.hovered = False
                self._refresh_entry(entry)
        elif etype == QEvent.Type.EnabledChange:
            entry = self._entries.get(id(obj)) if isinstance(obj, QWidget) else None
            if entry is not None and entry.widget() is obj and not obj.isEnabled():
                entry.pressed = False
                entry.hovered = False
                self._restore_press(entry)
                self._refresh_entry(entry)
        elif etype == QEvent.Type.Hide:
            entry = self._entries.get(id(obj)) if isinstance(obj, QWidget) else None
            if entry is not None and entry.widget() is obj:
                entry.pressed = False
                entry.hovered = False
                self._restore_press(entry)
                self._refresh_entry(entry)
            if self._ring_target_ref is not None and self._ring_target_ref() is obj:
                self._hide_ring()
        elif etype == QEvent.Type.FocusIn:
            if self._is_ring_target(obj):
                self._show_ring(obj)
        elif etype == QEvent.Type.FocusOut:
            if self._ring_target_ref is not None and self._ring_target_ref() is obj:
                self._hide_ring()
        elif etype in (QEvent.Type.Move, QEvent.Type.Resize):
            if self._ring_target_ref is not None and self._ring_target_ref() is obj:
                ring = self._live_ring()
                if ring is not None and ring.isVisible():
                    self._sync_ring()
        return False

    def _on_show(self, obj) -> None:
        if not isinstance(obj, QWidget):
            return
        if _kind_for(obj) is not None:
            self._attach(obj)
        elif obj.isWindow():
            self.sync(obj)


_CONTROLLER: ElevationController | None = None


def elevation_controller(app=None) -> ElevationController | None:
    """Return the process-wide controller, creating it on first use."""
    global _CONTROLLER
    if app is None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
    if app is None:
        return None
    if _CONTROLLER is None or _CONTROLLER._app_ref() is not app:
        _CONTROLLER = ElevationController(app)
    return _CONTROLLER


def sync_elevation(app=None) -> None:
    """Re-sync elevation with the active appearance (called on any switch)."""
    controller = elevation_controller(app)
    if controller is not None:
        controller.sync()


__all__ = ["ElevationController", "elevation_controller", "sync_elevation"]
