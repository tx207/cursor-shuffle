"""Pointer gestures that temporarily override the cursor shape.

Three features share the one application override-cursor stack, so a single
manager owns it and each feature only states what it currently wants:

* the click preview (:mod:`.preview`) — the cursor being previewed;
* shake-to-locate — a vigorously shaken pointer is briefly enlarged, like
  macOS, so it can be found again;
* hide-while-typing — typing in a text field hides the pointer, which comes
  back a short wait after the last keypress instead of at once.

Priority is preview > shake > hidden: an explicit preview always wins, a
deliberate shake means "where is my pointer?", and hiding is the fallback.
Only the manager calls ``set/change/restoreOverrideCursor``, exactly once per
transition, so the owners can never pop each other's cursor off the stack.

No application-wide event filter is installed (see the note in
:mod:`.preview`): the typing hider attaches to the focused text widget only,
via ``QApplication.focusChanged``, and the shake detector polls
``QCursor.pos()`` on a timer while the window is shown.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QTextEdit, QWidget

from ...core.randomizer import sanitize_typing_cursor_delay_ms
from ...cursors.xcursor import parse_xcursor_images

# Enlarged so a shaken pointer can be spotted anywhere on the screen.
SHAKE_CURSOR_TARGET_PX = 112
SHAKE_CURSOR_FALLBACK_PX = 96
# How long the enlarged pointer stays big after the shaking stops.
SHAKE_HOLD_MS = 900


def default_enlarged_arrow_cursor(target_px: int = SHAKE_CURSOR_FALLBACK_PX) -> QCursor:
    """A plain enlarged arrow, used when no themed cursor is available."""
    size = max(16, int(target_px))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(1.0)

    def point(x: float, y: float) -> QPointF:
        return QPointF(x * size, y * size)

    path = QPainterPath()
    # A classic pointer outline: tip, right edge, tail notch, tail, base.
    outline = (
        (0.09, 0.03), (0.88, 0.45), (0.51, 0.53), (0.63, 0.92),
        (0.50, 0.97), (0.37, 0.60), (0.09, 0.80),
    )
    path.moveTo(point(*outline[0]))
    for coords in outline[1:]:
        path.lineTo(point(*coords))
    path.closeSubpath()

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#111111"), max(2.0, size * 0.035), Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.fillPath(path, QColor("#ffffff"))
    painter.drawPath(path)
    painter.end()

    hx = max(0, min(size - 1, int(round(outline[0][0] * size))))
    hy = max(0, min(size - 1, int(round(outline[0][1] * size))))
    return QCursor(pixmap, hx, hy)


def enlarged_cursor_for_theme(
    theme_dir: Path | str,
    preferred_size: int = 64,
    target_px: int = SHAKE_CURSOR_TARGET_PX,
) -> QCursor | None:
    """The theme's own default cursor, scaled up for shake-to-locate.

    Returns ``None`` when the theme has no decodable default cursor, so the
    caller can fall back to :func:`default_enlarged_arrow_cursor`.
    """
    theme_dir = Path(theme_dir)
    for name in ("default", "left_ptr", "default.cur", "arrow.cur", "Arrow.cur", "left_ptr.cur"):
        path = theme_dir / name
        try:
            if not path.is_file():
                continue
            frames = parse_xcursor_images(path, preferred_size)
        except Exception:  # a damaged theme must never break the shake gesture
            continue
        if not frames:
            continue
        image, xhot, yhot, _delay = frames[0]
        if image.isNull():
            continue
        pixmap = QPixmap.fromImage(image.convertToFormat(QImage.Format.Format_ARGB32))
        if pixmap.isNull():
            continue
        width, height = pixmap.width(), pixmap.height()
        longest = max(width, height)
        hx, hy = xhot, yhot
        if longest < target_px:
            scale = target_px / longest
            pixmap = pixmap.scaled(
                max(1, int(round(width * scale))),
                max(1, int(round(height * scale))),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            hx = int(round(xhot * pixmap.width() / max(1, width)))
            hy = int(round(yhot * pixmap.height() / max(1, height)))
        pixmap.setDevicePixelRatio(1.0)
        hx = max(0, min(hx, max(0, pixmap.width() - 1)))
        hy = max(0, min(hy, max(0, pixmap.height() - 1)))
        return QCursor(pixmap, hx, hy)
    return None


class ShakeDetector:
    """Decide whether recent pointer movement is a vigorous shake.

    A shake travels a long path in a short window yet ends near where it
    started — unlike a fast straight move, whose displacement is as large as
    its path.  Pure arithmetic, so it can be fed synthetic samples.
    """

    WINDOW_MS = 450
    MIN_PATH_PX = 480.0
    MAX_DISPLACEMENT_RATIO = 0.40
    MIN_REVERSALS = 3
    MIN_SEGMENT_PX = 6.0

    def __init__(self) -> None:
        self._samples: deque[tuple[int, float, float]] = deque()

    def __len__(self) -> int:
        return len(self._samples)

    def clear(self) -> None:
        self._samples.clear()

    def feed(self, x: float, y: float, t_ms: int) -> bool:
        """Record one sample; return whether the recent movement is a shake."""
        if self._samples and t_ms < self._samples[-1][0]:
            self.clear()
        self._samples.append((int(t_ms), float(x), float(y)))
        cutoff = t_ms - self.WINDOW_MS
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        if len(self._samples) < 4:
            return False

        path = 0.0
        points = list(self._samples)
        for (_, x0, y0), (_, x1, y1) in zip(points, points[1:]):
            path += ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        if path < self.MIN_PATH_PX:
            return False
        first, last = self._samples[0], self._samples[-1]
        displacement = ((last[1] - first[1]) ** 2 + (last[2] - first[2]) ** 2) ** 0.5
        if displacement > self.MAX_DISPLACEMENT_RATIO * path:
            return False
        # A very long back-and-forth scribble counts even when its direction
        # changes are hard to attribute to a single axis.
        return path >= 2 * self.MIN_PATH_PX or self._reversals() >= self.MIN_REVERSALS

    def _reversals(self) -> int:
        count = 0
        last_x = last_y = 0
        points = list(self._samples)
        for (_, x0, y0), (_, x1, y1) in zip(points, points[1:]):
            dx, dy = x1 - x0, y1 - y0
            if abs(dx) >= self.MIN_SEGMENT_PX:
                sign = 1 if dx > 0 else -1
                if last_x and sign != last_x:
                    count += 1
                last_x = sign
            if abs(dy) >= self.MIN_SEGMENT_PX:
                sign = 1 if dy > 0 else -1
                if last_y and sign != last_y:
                    count += 1
                last_y = sign
        return count


class CursorOverrideManager(QObject):
    """Own the single override-cursor push every pointer gesture shares."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        big_cursor_provider: Callable[[], QCursor | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._big_cursor_provider = big_cursor_provider
        self._preview_cursor: QCursor | None = None
        self._typing_hidden = False
        self._shake_enlarged = False
        self._applied = False
        self._blank_cursor = QCursor(Qt.CursorShape.BlankCursor)

    # -- owner requests -----------------------------------------------------
    def set_preview_cursor(self, cursor: QCursor | None) -> None:
        """Accept the click preview's cursor (or ``None`` when it ends)."""
        self._preview_cursor = cursor
        self._apply()

    def set_typing_hidden(self, hidden: bool) -> None:
        self._typing_hidden = bool(hidden)
        self._apply()

    def set_shake_enlarged(self, enlarged: bool) -> None:
        self._shake_enlarged = bool(enlarged)
        self._apply()

    def release_all(self) -> None:
        """Drop every owner's request and restore the normal pointer."""
        self._preview_cursor = None
        self._typing_hidden = False
        self._shake_enlarged = False
        self._apply()

    # -- state (read by the gesture helpers and tests) ----------------------
    @property
    def typing_hidden(self) -> bool:
        return self._typing_hidden

    @property
    def shake_enlarged(self) -> bool:
        return self._shake_enlarged

    @property
    def preview_cursor(self) -> QCursor | None:
        return self._preview_cursor

    # -- the one push on the QApplication stack -----------------------------
    def _desired_cursor(self) -> QCursor | None:
        if self._preview_cursor is not None:
            return self._preview_cursor
        if self._shake_enlarged:
            if self._big_cursor_provider is not None:
                try:
                    cursor = self._big_cursor_provider()
                except Exception:  # the provider must never break the gesture
                    cursor = None
                if cursor is not None:
                    return cursor
            return default_enlarged_arrow_cursor()
        if self._typing_hidden:
            return self._blank_cursor
        return None

    def _apply(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        desired = self._desired_cursor()
        if desired is None:
            if self._applied:
                self._applied = False
                app.restoreOverrideCursor()
            return
        if self._applied:
            app.changeOverrideCursor(desired)
        else:
            app.setOverrideCursor(desired)
            self._applied = True


def _is_text_edit_widget(widget: object) -> bool:
    """Whether ``widget`` is a text field the user can type into.

    Read-only fields are excluded: the settings page's read-only command
    hint and the log viewer take no text, and ``HotkeyEdit`` captures whole
    shortcuts rather than typed text (the pointer is wanted there).
    """
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
        return not widget.isReadOnly()
    return False


# Pressing only these never puts text anywhere, so it must not hide the pointer.
_MODIFIER_ONLY_KEYS = frozenset(
    {
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_CapsLock,
        Qt.Key.Key_NumLock,
        Qt.Key.Key_ScrollLock,
        Qt.Key.Key_Super_L,
        Qt.Key.Key_Super_R,
    }
)


class TypingCursorHider(QObject):
    """Hide the pointer while the user types in a text field.

    The pointer comes back only after ``delay_ms`` without a keypress — not
    the moment a key is released — so it does not flicker between keystrokes.
    ``QApplication.focusChanged`` decides which single text widget this
    hider is attached to; no application-wide event filter is installed.
    """

    def __init__(
        self,
        manager: CursorOverrideManager,
        parent: QObject | None = None,
        *,
        enabled: bool = True,
        delay_ms: int = 1500,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._enabled = bool(enabled)
        self._delay_ms = sanitize_typing_cursor_delay_ms(delay_ms)
        self._watched: QWidget | None = None
        self._restore_timer = QTimer(self)
        self._restore_timer.setSingleShot(True)
        self._restore_timer.timeout.connect(self.restore)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)
            # A field may already have focus when this hider is created, in
            # which case focusChanged will not fire for it again.
            self._set_watched_widget(app.focusWidget())

    # -- settings ------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def delay_ms(self) -> int:
        return self._delay_ms

    @property
    def is_hidden(self) -> bool:
        return self._manager.typing_hidden

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.restore()

    def set_delay_ms(self, delay_ms: int) -> None:
        self._delay_ms = sanitize_typing_cursor_delay_ms(delay_ms)
        if self._restore_timer.isActive():
            self._restore_timer.start(self._delay_ms)

    # -- typing ---------------------------------------------------------------
    def note_typing(self) -> None:
        """Hide the pointer now and restart the wait for it to return."""
        if not self._enabled:
            return
        self._manager.set_typing_hidden(True)
        self._restore_timer.start(self._delay_ms)

    def restore(self) -> None:
        """Bring the pointer back at once (the timer does this by timeout)."""
        self._restore_timer.stop()
        self._manager.set_typing_hidden(False)

    # -- focus tracking ---------------------------------------------------------
    def _on_focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        self._set_watched_widget(new)

    def _set_watched_widget(self, new: QWidget | None) -> None:
        if self._watched is not None and self._watched is not new:
            try:
                self._watched.removeEventFilter(self)
            except RuntimeError:
                pass  # the previously watched widget was already deleted
            self._watched = None
        if new is not None and self._watched is None and _is_text_edit_widget(new):
            new.installEventFilter(self)
            self._watched = new

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if (
            event.type() == QEvent.Type.KeyPress
            and _is_text_edit_widget(watched)
            and event.key() not in _MODIFIER_ONLY_KEYS  # type: ignore[attr-defined]
        ):
            self.note_typing()
        return super().eventFilter(watched, event)


class ShakeCursorEnlarger(QObject):
    """Enlarge the pointer briefly after a vigorous shake (macOS-style).

    ``QCursor.pos()`` is polled on a timer while the window is shown, so no
    event filter is needed and moves over child widgets are seen the same as
    moves over the window itself.
    """

    def __init__(
        self,
        manager: CursorOverrideManager,
        parent: QObject | None = None,
        *,
        enabled: bool = True,
        window: QWidget | None = None,
        hold_ms: int = SHAKE_HOLD_MS,
        poll_ms: int = 25,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._enabled = bool(enabled)
        self._window = window
        self._hold_ms = max(1, int(hold_ms))
        self.detector = ShakeDetector()
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self.shrink)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(max(1, int(poll_ms)))
        self._poll_timer.timeout.connect(self._poll_cursor)
        self._last_poll_pos: tuple[int, int] | None = None

    # -- settings / lifecycle ---------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def is_enlarged(self) -> bool:
        return self._manager.shake_enlarged

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.shrink()
            self.stop_polling()
        elif self._window is not None and self._window.isVisible():
            self.start_polling()

    def start_polling(self) -> None:
        if self._enabled and not self._poll_timer.isActive():
            self._poll_timer.start()

    def stop_polling(self) -> None:
        self._poll_timer.stop()

    # -- shake handling ------------------------------------------------------------
    def feed_position(self, x: float, y: float, t_ms: int | None = None) -> bool:
        """Feed one pointer sample; return whether the pointer is enlarged."""
        if not self._enabled:
            return False
        if t_ms is None:
            t_ms = int(time.monotonic() * 1000)
        if self._manager.shake_enlarged:
            # Still being waved around: stay enlarged a little longer.
            self._hold_timer.start(self._hold_ms)
            return True
        if self.detector.feed(float(x), float(y), int(t_ms)):
            self._manager.set_shake_enlarged(True)
            self._hold_timer.start(self._hold_ms)
            return True
        return False

    def shrink(self) -> None:
        """Return to the normal pointer and forget the shake samples."""
        self._hold_timer.stop()
        self._manager.set_shake_enlarged(False)
        self.detector.clear()

    def _poll_cursor(self) -> None:
        if self._window is not None and (
            not self._window.isVisible() or self._window.isMinimized()
        ):
            # Minimized windows still report isVisible() (e.g. the
            # --background fallback that starts minimized behind the tray),
            # but the pointer over other apps is not ours to watch.
            return
        pos = QCursor.pos()
        current = (pos.x(), pos.y())
        if current == self._last_poll_pos:
            # Standing still must not keep the enlarged pointer (or the
            # detector's window) alive forever.
            return
        self._last_poll_pos = current
        self.feed_position(*current)


__all__ = [
    "SHAKE_CURSOR_FALLBACK_PX",
    "SHAKE_CURSOR_TARGET_PX",
    "SHAKE_HOLD_MS",
    "CursorOverrideManager",
    "ShakeCursorEnlarger",
    "ShakeDetector",
    "TypingCursorHider",
    "default_enlarged_arrow_cursor",
    "enlarged_cursor_for_theme",
]
