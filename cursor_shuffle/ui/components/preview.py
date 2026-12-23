"""Cursor preview: checkerboard tile canvas + tile engine widget."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDrag,
    QEnterEvent,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QLayout,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cursor_engines.folder_tree import ROOT_ID, FolderTree
from ...core.i18n import Translator
from ...cursors.xcursor import (
    CursorFileGroup,
    cursor_role_for_filename,
    group_cursor_files,
    resolve_theme_inheritance_chain,
)
from ..theme import tokens
from ..deps import dep
from ..theme.icons import pixmap as svg_pixmap
from .widgets import (
    ButtonFeedbackController,
    ElidedLabel,
    ReflowRow,
    make_icon_button,
    refresh_button_icon,
)
from ..workers import _PreviewDecodeSignals, _PreviewDecodeTask

# Mostly the names Windows shows, where "Diagonal 1" is the one from top left to
# bottom right.
CURSOR_FRIENDLY_NAMES: dict[str, str] = {
    "left_ptr": "Default",
    "default": "Default",
    "hand2": "Pointer",
    "hand1": "Pointer",
    "pointer": "Pointer",
    "question_arrow": "Help",
    "help": "Help",
    "watch": "Busy",
    "left_ptr_watch": "Working",
    "progress": "Working",
    "wait": "Busy",
    "xterm": "Text Select",
    "text": "Text Select",
    "cross": "Precision",
    "crosshair": "Precision",
    "pencil": "Handwriting",
    "not-allowed": "Unavailable",
    "crossed_circle": "Unavailable",
    "sb_v_double_arrow": "Vertical Resize",
    "ns-resize": "Vertical Resize",
    "sb_h_double_arrow": "Horizontal Resize",
    "ew-resize": "Horizontal Resize",
    "fd_double_arrow": "Diagonal 2",
    "nesw-resize": "Diagonal 2",
    "bd_double_arrow": "Diagonal 1",
    "nwse-resize": "Diagonal 1",
    "fleur": "Move",
    "move": "Move",
    "all-scroll": "Move",
    "grab": "Grab",
    "grabbing": "Grabbing",
    "dnd-move": "Grabbing",
    "copy": "Copy",
    "link": "Link",
    "alias": "Link",
    "size_ver": "Vertical Resize",
    "size_hor": "Horizontal Resize",
    "size_bdiag": "Diagonal 2",
    "size_fdiag": "Diagonal 1",
    "up-arrow": "Up Arrow",
    "pin": "Location Select",
    "person": "Person Select",
}

CURSOR_FRIENDLY_TRANSLATION_KEYS = {
    "left_ptr": "role_default",
    "default": "role_default",
    "hand2": "role_pointer",
    "hand1": "role_pointer",
    "pointer": "role_pointer",
    "question_arrow": "role_help",
    "help": "role_help",
    "watch": "cursor_busy",
    "left_ptr_watch": "cursor_working",
    "progress": "cursor_working",
    "wait": "cursor_busy",
    "xterm": "role_text",
    "text": "role_text",
    "cross": "cursor_precision",
    "crosshair": "cursor_precision",
    "pencil": "cursor_handwriting",
    "not-allowed": "cursor_unavailable",
    "crossed_circle": "cursor_unavailable",
    "sb_v_double_arrow": "role_size_ver",
    "ns-resize": "role_size_ver",
    "sb_h_double_arrow": "role_size_hor",
    "ew-resize": "role_size_hor",
    "fd_double_arrow": "cursor_diagonal_2",
    "nesw-resize": "cursor_diagonal_2",
    "bd_double_arrow": "cursor_diagonal_1",
    "nwse-resize": "cursor_diagonal_1",
    "fleur": "role_fleur",
    "move": "role_fleur",
    "all-scroll": "role_fleur",
    "grab": "cursor_grab",
    "grabbing": "cursor_grabbing",
    "dnd-move": "cursor_grabbing",
    "copy": "cursor_copy",
    "link": "cursor_link",
    "alias": "cursor_link",
    "size_ver": "role_size_ver",
    "size_hor": "role_size_hor",
    "size_bdiag": "cursor_diagonal_2",
    "size_fdiag": "cursor_diagonal_1",
    "up-arrow": "role_up_arrow",
    "pin": "cursor_pin",
    "person": "cursor_person",
}

ESSENTIAL_CURSOR_NAMES: tuple[str, ...] = (
    "default",
    "left_ptr",
    "pointer",
    "hand2",
    "text",
    "xterm",
    "wait",
    "watch",
    "progress",
    "help",
    "crosshair",
    "not-allowed",
    "fleur",
    "up-arrow",
    "size_ver",
    "size_hor",
    "size_fdiag",
    "size_bdiag",
    "pencil",
)


def _cursor_stem(name: str) -> str:
    """The name the tables above use: Windows themes keep ``.cur``/``.ani``."""
    stem, _dot, suffix = name.rpartition(".")
    return stem if stem and suffix.lower() in ("cur", "ani") else name


# Mime type for dragging a cursor tile / folder inside the preview grid.
CURSOR_DRAG_MIME = "application/x-cursor-shuffle-cursor"

# Roles shown in the collapsed strip (the cursors a user recognizes at a
# glance), in strip order.  At most this many tiles are ever shown there.
MAIN_STRIP_ROLES: tuple[str, ...] = (
    "default",
    "pointer",
    "text",
    "wait",
    "progress",
    "help",
    "crosshair",
    "not-allowed",
    "fleur",
    "size_ver",
    "size_hor",
)
MAIN_STRIP_LIMIT = 8

# Height shared by every control in the preview header row.
_HEADER_CONTROL_HEIGHT = 28
# Tiles never get narrower than this; wider previews fit more columns.
_TILE_MIN_WIDTH = 88


def _background_colors(mode: str) -> tuple[QColor, QColor, QColor]:
    """Square A, square B and outline colours of a preview background."""
    if mode == "checker":
        return QColor("#C9CED8"), QColor("#AEB6C4"), QColor("#8E97A8")
    pal = tokens.palette("light" if mode == "light" else "dark")
    return QColor(pal.checker_a), QColor(pal.checker_b), QColor(pal.checker_border)


def _swatch_icon(mode: str, size: int = 14) -> QIcon:
    """A miniature of one preview background, used by the background picker."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    first, second, _border = _background_colors(mode)
    shape = QPainterPath()
    shape.addRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), 3, 3)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setClipPath(shape)
    half = size / 2
    for row in range(2):
        for col in range(2):
            painter.fillRect(QRectF(col * half, row * half, half, half), first if row == col else second)
    painter.setClipping(False)
    painter.setPen(QPen(QColor(tokens.palette().text_muted), 1))
    painter.drawPath(shape)
    painter.end()
    return QIcon(pixmap)


def _toggle_icon(off: tuple[str, str], on: tuple[str, str], size: int = 12) -> QIcon:
    """``(name, colour)`` per check state, so ``setChecked`` never desyncs it."""
    result = QIcon()
    for state, (name, color) in ((QIcon.State.Off, off), (QIcon.State.On, on)):
        pixmap = QPixmap(svg_pixmap(name, color, size * 2, 2.5))
        pixmap.setDevicePixelRatio(2.0)
        result.addPixmap(pixmap, QIcon.Mode.Normal, state)
    return result


class CheckerboardCanvas(QLabel):
    """Paint one cursor frame; the owner applies the application-wide cursor.

    A per-tile cursor falls back to the desktop pointer when leaving the tile.
    """

    def __init__(self, size: int = 50):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self._pixmap: QPixmap | None = None
        self._xhot = 0
        self._yhot = 0
        self._bg_mode = "dark"
        self._hovering = False
        self._preview_active = False
        self._override = False
        self._zoom = 1

    # --- State setters ----------------------------------------------------
    def set_background_mode(self, mode: str) -> None:
        """``"dark"``, ``"light"`` or ``"checker"`` (higher-contrast checker)."""
        self._bg_mode = mode if mode in ("dark", "light", "checker") else "dark"
        self.update()

    def set_zoom(self, zoom: int) -> None:
        zoom = 2 if int(zoom) >= 2 else 1
        if zoom == self._zoom:
            return
        self._zoom = zoom
        self.update()

    def set_override(self, override: bool) -> None:
        override = bool(override)
        if self._override == override:
            return
        self._override = override
        self.update()

    def set_preview_active(self, active: bool) -> None:
        """Mark the tile whose cursor is currently previewed app-wide."""
        if self._preview_active == active:
            return
        self._preview_active = active
        self.update()

    def _scaled_for_display(self) -> tuple[QPixmap | None, int, int]:
        """Return (pixmap, xhot, yhot) exactly as painted: fit tile, scale hotspot."""
        if self._pixmap is None or self._pixmap.isNull():
            return None, 0, 0
        max_dim = max(1, self.width() - 10)
        src_w, src_h = self._pixmap.width(), self._pixmap.height()
        longest = max(1, src_w, src_h)
        if self._zoom <= 1:
            if src_w <= max_dim and src_h <= max_dim:
                return self._pixmap, self._xhot, self._yhot
            scale = max_dim / longest
        else:
            scale = min(float(self._zoom), max_dim / longest)
        target_w = max(1, int(round(src_w * scale)))
        target_h = max(1, int(round(src_h * scale)))
        scaled = self._pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        hx = int(round(self._xhot * scaled.width() / max(1, src_w)))
        hy = int(round(self._yhot * scaled.height() / max(1, src_h)))
        hx = max(0, min(hx, scaled.width() - 1))
        hy = max(0, min(hy, scaled.height() - 1))
        return scaled, hx, hy

    def cursor_for_display(self) -> QCursor | None:
        """Build a native cursor from the frame currently painted on the tile.

        The tile paints a scaled copy of the decoded frame, so the preview
        cursor must be built from that *same* scaled image with a
        proportionally scaled hotspot; handing Qt the full-size pixmap and
        hotspot produced an oversized, offset cursor.
        """
        pixmap, hx, hy = self._scaled_for_display()
        if pixmap is None or pixmap.isNull():
            return None
        # QCursor images want unpremultiplied ARGB32; Xcursor frames arrive
        # premultiplied, which some compositors render with dark fringes.
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        if image.isNull():
            return None
        cursor_pix = QPixmap.fromImage(image)
        if cursor_pix.isNull():
            return None
        # Hand Qt a 1:1 image: the tile already scaled for the current screen.
        # A device-pixel-ratio tag here made some Linux compositors reject the
        # image, which is what fell back to the default Adwaita pointer.
        cursor_pix.setDevicePixelRatio(1.0)
        hx = max(0, min(int(hx), max(0, cursor_pix.width() - 1)))
        hy = max(0, min(int(hy), max(0, cursor_pix.height() - 1)))
        return QCursor(cursor_pix, hx, hy)

    def set_cursor_frame(self, pixmap: QPixmap | None, xhot: int = 0, yhot: int = 0) -> None:
        self._pixmap = pixmap
        self._xhot = xhot
        self._yhot = yhot
        self.update()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovering = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovering = False
        self.update()
        super().leaveEvent(event)

    def _checker_colors(self) -> tuple[QColor, QColor, QColor]:
        return _background_colors(self._bg_mode)

    def paintEvent(self, event) -> None:
        pal = tokens.palette()
        painter = QPainter(self)
        tile = 7
        c1, c2, border = self._checker_colors()
        for y in range(0, self.height(), tile):
            for x in range(0, self.width(), tile):
                painter.fillRect(x, y, tile, tile, c1 if ((x // tile + y // tile) % 2 == 0) else c2)

        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(0, 0, self.width() - 1, self.height() - 1, 6, 6)

        scaled, hx, hy = self._scaled_for_display()
        if scaled is not None and not scaled.isNull():
            px = (self.width() - scaled.width()) // 2
            py = (self.height() - scaled.height()) // 2
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(px, py, scaled)
            # Hotspot marker: a tiny accent ring where the cursor clicks.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(pal.accent), 1))
            painter.drawEllipse(QPointF(px + hx + 0.5, py + hy + 0.5), 2.2, 2.2)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._preview_active:
            painter.setPen(QPen(QColor(pal.accent), 2))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)
        elif self._hovering:
            hover = QColor(pal.accent)
            hover.setAlpha(120)
            painter.setPen(QPen(hover, 1))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        if self._override:
            # Small purple dot = this role is mapped to another cursor image.
            painter.setBrush(QColor(pal.purple))
            painter.setPen(QPen(QColor(pal.bg_surface), 1))
            painter.drawEllipse(QPointF(self.width() - 7.0, 7.0), 3.2, 3.2)
        painter.end()


class _DropHighlightWidget(QWidget):
    """Base for preview tiles/headers: forwards drag events to the preview."""

    _drop_highlight = False

    def _set_drop_highlight(self, active: bool) -> None:
        if self._drop_highlight != active:
            self._drop_highlight = active
            self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._drop_highlight:
            pal = tokens.palette()
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(pal.accent), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)
            painter.end()


class _PreviewTile(_DropHighlightWidget):
    """One cursor tile; drags delegate to :class:`CursorPreviewWidget`."""

    def __init__(self, owner, cursor_name: str):
        super().__init__()
        self._owner = owner
        self.cursor_name = cursor_name
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if self._owner._preview_drag_enter(self, event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._owner._preview_drag_move(self, event):
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._owner._preview_drag_leave(self)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        if self._owner._preview_drop(self, event):
            event.acceptProposedAction()
        else:
            event.ignore()


class _FolderHeader(_DropHighlightWidget):
    """A collapsible folder heading above its cursor tiles."""

    def __init__(self, owner, folder_id: str):
        super().__init__()
        self._owner = owner
        self.folder_id = folder_id
        self.setAcceptDrops(True)
        self.setFixedHeight(30)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 0, 8, 0)
        row.setSpacing(6)
        self.chevron_lbl = QLabel()
        self.chevron_lbl.setFixedWidth(16)
        self.chevron_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(18, 18)
        self.name_lbl = ElidedLabel("")
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("subtleText")
        row.addWidget(self.chevron_lbl)
        row.addWidget(self.icon_lbl)
        row.addWidget(self.name_lbl, 1)
        row.addWidget(self.count_lbl)

    def refresh(self, *, name: str, collapsed: bool, count_text: str) -> None:
        pal = tokens.palette()
        self.chevron_lbl.setPixmap(
            svg_pixmap("chevron-right" if collapsed else "chevron-down", pal.text_secondary, 12)
        )
        self.name_lbl.setText(name)
        self.count_lbl.setText(count_text)
        pal = tokens.palette()
        self.icon_lbl.setPixmap(svg_pixmap("folder", pal.accent_fg, 16))
        self.setToolTip(name)

    def dragEnterEvent(self, event) -> None:
        if self._owner._preview_drag_enter(self, event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._owner._preview_drag_move(self, event):
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._owner._preview_drag_leave(self)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        if self._owner._preview_drop(self, event):
            event.acceptProposedAction()
        else:
            event.ignore()


class _PreviewCanvas(QWidget):
    """Empty preview background: dropping here appends to the top level."""

    def __init__(self, owner):
        super().__init__()
        self._owner = owner
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if self._owner._preview_drag_enter(self, event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._owner._preview_drag_move(self, event):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if self._owner._preview_drop(self, event):
            event.acceptProposedAction()
        else:
            event.ignore()


class _TileScrollArea(QScrollArea):
    """Scroll area that reports the width its tiles may use.

    The signal comes from the viewport's own resize, so it carries the width
    left after a vertical scrollbar appears or disappears, and only once the
    layout has applied that width.
    """

    widthChanged = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._last_width = -1
        self.viewport().installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.viewport() and event.type() == QEvent.Type.Resize:
            width = self.viewport().width()
            if width != self._last_width:
                self._last_width = width
                self.widthChanged.emit(width)
        return super().eventFilter(obj, event)


class CursorPreviewWidget(QFrame):
    """Display static and animated cursors with click-driven application previews."""

    mappingChanged = Signal(str, str)
    restoreRequested = Signal()
    previewCursorActivated = Signal(str)
    previewCursorReleased = Signal()
    # (theme key, FolderTree snapshot) whenever the user regroups cursors.
    foldersChanged = Signal(str, dict)
    collapsedChanged = Signal(bool)

    def __init__(
        self,
        i18n: Translator,
        inherit_enabled: bool = True,
        *,
        collapsed: bool = False,
        folder_layouts: dict[str, dict] | None = None,
    ):
        super().__init__()
        self.setObjectName("card")
        self.i18n = i18n
        self._inherit_enabled = inherit_enabled
        self._current_theme_path: Path | None = None
        self._current_size = 32
        self._tiles: list[tuple[CheckerboardCanvas, QLabel]] = []
        self._tile_widgets: list[QWidget] = []
        self._tile_area_width = 0
        self._tile_columns = 0
        self._tile_cursor_names: list[str] = []
        self._cursor_files: dict[str, tuple[Path, str]] = {}
        self._cursor_groups: list[CursorFileGroup] = []
        self._group_by_member: dict[str, CursorFileGroup] = {}
        self._group_by_rep: dict[str, CursorFileGroup] = {}
        self._folder_layouts: dict[str, dict] = {
            str(key): FolderTree.sanitize_data(value)
            for key, value in (folder_layouts or {}).items()
        }
        self._folder_tree = FolderTree()
        self._folder_theme_key = ""
        self._folder_headers: dict[str, _FolderHeader] = {}
        self._mappings: dict[str, str] = {}
        self._animations: list[tuple[int, list[tuple[QPixmap, int, int, int]]]] = []
        self._frame_idx = 0
        # Async decode state: generation discards stale worker results when
        # the user switches theme/size before decoding finished.
        self._generation = 0
        self._pending_decodes = 0
        self._blocking_decode = False
        self._decode_cancel_event = threading.Event()
        self._decode_requests: dict[int, int] = {}
        self._next_decode_request = 0
        self._deferred_decodes: list[tuple[int, str, str]] = []
        self._loaded_key: tuple | None = None
        self._suspended = False
        self._zoom = 1
        self._playing = True
        self._mode = "all"
        self._bg_mode = "dark"
        # No QObject parent: a running QRunnable can outlive the widget during
        # teardown.  The pool is explicitly cancelled before the widget dies.
        self._decode_signals = _PreviewDecodeSignals()
        self._decode_signals.decoded.connect(self._on_tile_decoded)
        self._decode_pool = QThreadPool(self)
        self._decode_pool.setMaxThreadCount(2)
        self._compact_mode = False
        self._collapsed_mode = False
        self._press_pending: dict | None = None
        self._press_dragging = False
        self._preview_cursor_active = False
        self._active_tile_index: int | None = None
        self._override_applied = False
        self._swallow_release = False
        app = QApplication.instance()
        self._event_filter_installed = False
        if app is not None:
            app.installEventFilter(self)
            self._event_filter_installed = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(12)
        # A stacked selector row needs more height than the fixed minimum; the
        # preview then grows its minimum instead of letting rows overlap.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.title_lbl = QLabel(i18n.tr("preview_title"))
        self.title_lbl.setObjectName("sectionTitle")

        # The "Animated" badge doubles as play/pause and is only shown for
        # themes that actually animate.  Checked means paused.
        self.btn_play = QPushButton(i18n.tr("preview_anim_badge"))
        self.btn_play.setObjectName("animChip")
        self.btn_play.setCheckable(True)
        self.btn_play.setToolTip(i18n.tr("preview_pause_hint"))
        self.btn_play.setFixedHeight(_HEADER_CONTROL_HEIGHT)
        self.btn_play.clicked.connect(self._on_play_toggled)
        self.btn_play.setVisible(False)

        bg_seg = QFrame()
        bg_seg.setObjectName("segmentedControl")
        bg_seg.setFixedHeight(_HEADER_CONTROL_HEIGHT)
        seg_lay = QHBoxLayout(bg_seg)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)
        self._bg_group = QButtonGroup(self)
        self._bg_group.setExclusive(True)

        # Swatches show each background itself; the name lives in the tooltip.
        self.btn_bg_dark = QPushButton()
        self.btn_bg_light = QPushButton()
        self.btn_bg_checker = QPushButton()
        for index, (button, _mode, name_key, hint_key) in enumerate(self._background_buttons()):
            button.setObjectName("segBtn")
            button.setProperty("swatch", True)
            button.setCheckable(True)
            button.setFixedSize(24, 20)
            button.setIconSize(QSize(14, 14))
            button.setToolTip(i18n.tr(hint_key))
            button.setAccessibleName(i18n.tr(name_key))
            self._bg_group.addButton(button, index)
            seg_lay.addWidget(button)
        self.btn_bg_dark.setChecked(True)
        self._bg_group.idClicked.connect(self._on_bg_mode_clicked)

        self.btn_zoom = QPushButton(i18n.tr("preview_zoom_1x"))
        self.btn_zoom.setObjectName("toggleChip")
        self.btn_zoom.setCheckable(True)
        self.btn_zoom.setToolTip(i18n.tr("preview_zoom_hint"))
        self.btn_zoom.setFixedHeight(_HEADER_CONTROL_HEIGHT)
        self.btn_zoom.setMinimumWidth(34)  # "1x" and "2x" must not shift neighbours
        self.btn_zoom.clicked.connect(self._on_zoom_toggled)

        self.inherit_toggle = QPushButton(i18n.tr("preview_inherit_chk"))
        self.inherit_toggle.setObjectName("toggleChip")
        self.inherit_toggle.setCheckable(True)
        self.inherit_toggle.setChecked(inherit_enabled)
        self.inherit_toggle.setToolTip(i18n.tr("preview_inherit_hint"))
        self.inherit_toggle.setFixedHeight(_HEADER_CONTROL_HEIGHT)
        self.inherit_toggle.toggled.connect(self._on_inherit_toggled)

        self.restore_btn = make_icon_button("rotate-ccw", self._restore_tooltip(), size=_HEADER_CONTROL_HEIGHT)
        self.restore_btn.setAccessibleName(i18n.tr("preview_restore"))
        self.restore_btn.clicked.connect(self.restore_original)

        # Collapse swaps the whole grid for a one-row strip of main cursors.
        self.btn_collapse = QPushButton()
        self.btn_collapse.setObjectName("iconBtn")
        self.btn_collapse.setCheckable(True)
        self.btn_collapse.setFixedSize(_HEADER_CONTROL_HEIGHT, _HEADER_CONTROL_HEIGHT)
        self.btn_collapse.setToolTip(i18n.tr("btn_preview_collapse_hint"))
        self.btn_collapse.setAccessibleName(i18n.tr("btn_preview_collapse"))
        self.btn_collapse.toggled.connect(lambda checked: self.set_collapsed(checked))

        # Folder menu: group the cursors of this pack, or reset the grouping.
        self.btn_new_folder = make_icon_button(
            "folder", i18n.tr("preview_new_folder_hint"), size=_HEADER_CONTROL_HEIGHT
        )
        self.btn_new_folder.setObjectName("iconBtn")
        self.btn_new_folder.setAccessibleName(i18n.tr("preview_new_folder_hint"))
        self.btn_new_folder.setFixedSize(_HEADER_CONTROL_HEIGHT, _HEADER_CONTROL_HEIGHT)
        folder_menu = QMenu(self.btn_new_folder)
        self._act_new_cursor_folder = folder_menu.addAction(
            i18n.tr("folder_new"), lambda: self._prompt_new_folder()
        )
        self._act_reset_cursor_layout = folder_menu.addAction(
            i18n.tr("preview_reset_layout"), self.reset_cursor_layout
        )
        self.btn_new_folder.setMenu(folder_menu)

        title_group = QHBoxLayout()
        title_group.addWidget(self.title_lbl)
        title_group.addWidget(self.btn_play)
        title_group.addStretch()
        display_group = QHBoxLayout()
        display_group.addWidget(self.restore_btn)
        display_group.addWidget(self.btn_collapse)
        display_group.addWidget(self.btn_new_folder)
        display_group.addWidget(bg_seg)
        display_group.addWidget(self.btn_zoom)
        display_group.addWidget(self.inherit_toggle)
        display_group.addStretch()
        header_row = ReflowRow(title_group, display_group, spacing=8)
        outer.addWidget(header_row)

        well = QFrame()
        well.setObjectName("previewWell")
        well_lay = QVBoxLayout(well)
        well_lay.setContentsMargins(10, 10, 10, 10)
        well_lay.setSpacing(8)

        selector_group = QHBoxLayout()

        target_col = QVBoxLayout()
        target_col.setSpacing(4)
        target_col.addStretch(1)
        self.target_label = QLabel(i18n.tr("preview_cursor_type"))
        self.target_label.setObjectName("subtleText")
        self.target_selector = QComboBox()
        self.target_selector.setEditable(True)
        self.target_selector.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.target_selector.setMaximumHeight(34)
        self.target_selector.setMaximumWidth(220)
        self.target_selector.setMinimumContentsLength(8)
        self.target_selector.setMaxVisibleItems(8)
        self.target_selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target_selector.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.target_selector.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.target_selector.completer().setMaxVisibleItems(8)
        self.target_selector.lineEdit().setClearButtonEnabled(True)
        self.target_selector.lineEdit().setPlaceholderText(i18n.tr("preview_search"))
        self.target_selector.setToolTip(i18n.tr("preview_cursor_type_hint"))
        self.target_selector.currentIndexChanged.connect(self._on_target_changed)
        target_col.addWidget(self.target_label)
        target_col.addWidget(self.target_selector)
        target_col.addStretch(1)
        selector_group.addLayout(target_col, 1)

        source_col = QVBoxLayout()
        source_col.setSpacing(4)
        source_col.addStretch(1)
        self.source_label = QLabel(i18n.tr("preview_use_cursor"))
        self.source_label.setObjectName("subtleText")
        self.source_selector = QComboBox()
        self.source_selector.setEditable(True)
        self.source_selector.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.source_selector.setMaximumHeight(34)
        self.source_selector.setMaximumWidth(220)
        self.source_selector.setMinimumContentsLength(8)
        self.source_selector.setMaxVisibleItems(8)
        self.source_selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.source_selector.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.source_selector.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.source_selector.completer().setMaxVisibleItems(8)
        self.source_selector.lineEdit().setClearButtonEnabled(True)
        self.source_selector.lineEdit().setPlaceholderText(i18n.tr("preview_search"))
        self.source_selector.setToolTip(i18n.tr("preview_use_cursor_hint"))
        self.source_selector.currentIndexChanged.connect(self._on_source_changed)
        source_col.addWidget(self.source_label)
        source_col.addWidget(self.source_selector)
        source_col.addStretch(1)
        selector_group.addLayout(source_col, 1)
        selector_group.addStretch()

        self.default_btn = QPushButton(i18n.tr("preview_default"))
        self.default_btn.setProperty("btnSize", "sm")
        self.default_btn.setMaximumHeight(34)
        self.default_btn.setMaximumWidth(120)
        self.default_btn.setToolTip(i18n.tr("preview_default_hint"))
        self.default_btn.clicked.connect(self.restore_selected_cursor)
        self.default_btn.setEnabled(False)
        action_group = QHBoxLayout()
        action_group.addWidget(self.default_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        # Essential / All filter for large packs.
        self.mode_selector = QFrame()
        self.mode_selector.setObjectName("segmentedControl")
        mode_lay = QHBoxLayout(self.mode_selector)
        mode_lay.setContentsMargins(3, 3, 3, 3)
        mode_lay.setSpacing(2)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self.btn_mode_essential = QPushButton(i18n.tr("preview_mode_essential"))
        self.btn_mode_essential.setObjectName("segBtn")
        self.btn_mode_essential.setCheckable(True)
        self.btn_mode_all = QPushButton(i18n.tr("preview_mode_all"))
        self.btn_mode_all.setObjectName("segBtn")
        self.btn_mode_all.setCheckable(True)
        self.btn_mode_all.setChecked(True)
        self._mode_group.addButton(self.btn_mode_essential, 0)
        self._mode_group.addButton(self.btn_mode_all, 1)
        self._mode_group.idClicked.connect(self._on_mode_clicked)
        mode_lay.addWidget(self.btn_mode_essential)
        mode_lay.addWidget(self.btn_mode_all)
        self.mode_selector.setVisible(False)
        action_group.addWidget(self.mode_selector, alignment=Qt.AlignmentFlag.AlignVCenter)
        action_group.addStretch()

        selection_row = ReflowRow(selector_group, action_group, spacing=10)
        selection_row.layout().setContentsMargins(8, 8, 8, 4)
        well_lay.addWidget(selection_row)

        self._preview_content = _PreviewCanvas(self)
        self._preview_grid = QGridLayout(self._preview_content)
        self._preview_grid.setContentsMargins(8, 8, 8, 8)
        self._preview_grid.setSpacing(12)

        self._preview_scroll = _TileScrollArea()
        self._preview_scroll.setWidgetResizable(True)
        self._preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._preview_scroll.setMinimumHeight(200)
        self._preview_scroll.setWidget(self._preview_content)
        self._preview_scroll.widthChanged.connect(self._on_tile_area_width_changed)
        self._preview_scroll.verticalScrollBar().valueChanged.connect(
            lambda _value: self._drain_deferred_decodes()
        )
        well_lay.addWidget(self._preview_scroll, 1)

        # Collapsed strip: only the main cursors, in one row beside the header.
        self._strip_widget = _PreviewCanvas(self)
        self._strip_layout = QHBoxLayout(self._strip_widget)
        self._strip_layout.setContentsMargins(6, 4, 6, 4)
        self._strip_layout.setSpacing(8)
        self._strip_layout.addStretch(1)
        self._strip_widget.setVisible(False)
        well_lay.addWidget(self._strip_widget)

        self.hint_lbl = QLabel(i18n.tr("preview_hint"))
        self.hint_lbl.setObjectName("subtleText")
        self.hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_lbl.setToolTip(i18n.tr("preview_hint_tooltip"))
        well_lay.addWidget(self.hint_lbl)

        outer.addWidget(well, 1)

        self._outer_layout = outer
        self._header_row = header_row
        self._well_layout = well_lay
        self._selection_row = selection_row
        self._target_col = target_col
        self._source_col = source_col

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._advance_animation)
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        self._refresh_icon_buttons()
        if collapsed:
            self.set_collapsed(True, emit=False)

    # --- Header helpers ----------------------------------------------------
    def _background_buttons(self) -> tuple[tuple[QPushButton, str, str, str], ...]:
        """``(button, mode, name key, tooltip key)`` in ``_bg_group`` id order."""
        return (
            (self.btn_bg_dark, "dark", "dark", "preview_bg_dark_hint"),
            (self.btn_bg_light, "light", "preview_light_bg", "preview_bg_light_hint"),
            (self.btn_bg_checker, "checker", "preview_bg_checker", "preview_bg_checker_hint"),
        )

    def _restore_tooltip(self) -> str:
        return f"{self.i18n.tr('preview_restore')}: {self.i18n.tr('preview_restore_hint')}"

    def _refresh_icon_buttons(self) -> None:
        pal = tokens.palette()
        self.btn_play.setIcon(_toggle_icon(("pause", pal.badge_anim_fg), ("play", pal.text_secondary)))
        self.inherit_toggle.setIcon(_toggle_icon(("circle", pal.text_muted), ("check", pal.accent_fg)))
        for button, mode, _name_key, _hint_key in self._background_buttons():
            button.setIcon(_swatch_icon(mode))
        refresh_button_icon(self.restore_btn)
        self.btn_collapse.setIcon(
            _toggle_icon(
                ("sidebar-collapse", pal.text_secondary),
                ("sidebar-expand", pal.text_secondary),
            )
        )
        refresh_button_icon(self.btn_new_folder)

    def refresh_theme_icons(self) -> None:
        """Legacy alias used by retranslation/tests."""
        self._refresh_icon_buttons()

    def retranslate_ui(self) -> None:
        """Refresh preview controls and labels without rebuilding decoded frames."""
        self.title_lbl.setText(self.i18n.tr("preview_title"))
        self.btn_play.setText(self.i18n.tr("preview_anim_badge"))
        for button, _mode, name_key, hint_key in self._background_buttons():
            button.setToolTip(self.i18n.tr(hint_key))
            button.setAccessibleName(self.i18n.tr(name_key))
        self.inherit_toggle.setText(self.i18n.tr("preview_inherit_chk"))
        self.inherit_toggle.setToolTip(self.i18n.tr("preview_inherit_hint"))
        self.restore_btn.setAccessibleName(self.i18n.tr("preview_restore"))
        self.restore_btn.setToolTip(self._restore_tooltip())
        self.target_label.setText(self.i18n.tr("preview_cursor_type"))
        self.source_label.setText(self.i18n.tr("preview_use_cursor"))
        self.btn_play.setToolTip(self.i18n.tr("preview_play_hint" if self.btn_play.isChecked() else "preview_pause_hint"))
        self.btn_zoom.setText(self.i18n.tr("preview_zoom_2x" if self._zoom >= 2 else "preview_zoom_1x"))
        self.btn_zoom.setToolTip(self.i18n.tr("preview_zoom_hint"))
        self.btn_mode_essential.setText(self.i18n.tr("preview_mode_essential"))
        self.btn_mode_all.setText(self.i18n.tr("preview_mode_all"))
        self.hint_lbl.setToolTip(self.i18n.tr("preview_hint_tooltip"))
        self._update_hint()
        self.target_selector.setToolTip(self.i18n.tr("preview_cursor_type_hint"))
        self.source_selector.setToolTip(self.i18n.tr("preview_use_cursor_hint"))
        self.target_selector.lineEdit().setPlaceholderText(self.i18n.tr("preview_search"))
        self.source_selector.lineEdit().setPlaceholderText(self.i18n.tr("preview_search"))
        self.default_btn.setText(self.i18n.tr("preview_default"))
        self.default_btn.setToolTip(self.i18n.tr("preview_default_hint"))
        self.btn_collapse.setToolTip(self.i18n.tr("btn_preview_collapse_hint"))
        self.btn_collapse.setAccessibleName(
            self.i18n.tr("btn_preview_expand" if self._collapsed_mode else "btn_preview_collapse")
        )
        self.btn_new_folder.setToolTip(self.i18n.tr("preview_new_folder_hint"))
        self.btn_new_folder.setAccessibleName(self.i18n.tr("preview_new_folder_hint"))
        self._act_new_cursor_folder.setText(self.i18n.tr("folder_new"))
        self._act_reset_cursor_layout.setText(self.i18n.tr("preview_reset_layout"))
        self._arrange_preview_tiles()

        for selector in (self.target_selector, self.source_selector):
            current_data = selector.currentData()
            line_text = selector.lineEdit().text()
            index = selector.currentIndex()
            selected_item_text = selector.itemText(index) if index >= 0 else ""
            is_editing_search = line_text != selected_item_text
            was_blocked = selector.blockSignals(True)
            for index in range(selector.count()):
                name = selector.itemData(index)
                if isinstance(name, str):
                    selector.setItemText(index, self._cursor_option_label(name))
            if is_editing_search:
                selector.lineEdit().setText(line_text)
            elif isinstance(current_data, str):
                current_index = selector.findData(current_data)
                if current_index >= 0:
                    selector.setCurrentIndex(current_index)
            selector.blockSignals(was_blocked)
            selector.lineEdit().setCursorPosition(0)

        for name, (_canvas, label) in zip(self._tile_cursor_names, self._tiles):
            label.setText(self._cursor_option_label(name))

    # --- Layout -----------------------------------------------------------
    def _visible_rep_set(self) -> set[str]:
        return {group.representative for group in self._visible_groups()}

    def _columns_that_fit(self) -> int:
        """Return how many tiles fit side by side in the preview viewport."""
        if not self._tile_area_width:
            return 4 if self._compact_mode else 6  # not laid out yet
        margins = self._preview_grid.contentsMargins()
        spacing = self._preview_grid.horizontalSpacing()
        width = self._tile_area_width - margins.left() - margins.right()
        columns = (width + spacing) // (_TILE_MIN_WIDTH + spacing)
        visible = len(self._visible_rep_set()) if self._cursor_groups else len(self._tile_widgets)
        return max(1, min(columns, visible or columns))

    def _on_tile_area_width_changed(self, width: int) -> None:
        self._tile_area_width = width
        if self._tile_widgets and self._columns_that_fit() != self._tile_columns:
            self._arrange_preview_tiles()

    def _tile_widget_for(self, name: str) -> QWidget | None:
        try:
            index = self._tile_cursor_names.index(name)
        except ValueError:
            return None
        return self._tile_widgets[index]

    def _arrange_preview_tiles(self) -> None:
        """Place tiles (and folder headings) for the current width/mode.

        Expanded: folder headings span the grid and their tiles flow below,
        exactly like a file-manager grouping.  Collapsed: the same tile
        widgets move into the one-row main-cursor strip instead.
        """
        if getattr(self, "_collapsed_mode", False):
            self._arrange_strip_tiles()
            return
        while self._preview_grid.count():
            item = self._preview_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().setVisible(False)
        self._tile_columns = columns = self._columns_that_fit()
        # Equal stretch spreads the tiles over the whole width; columns left
        # over from a wider layout must not keep a share of it.
        for column in range(max(columns, self._preview_grid.columnCount())):
            self._preview_grid.setColumnStretch(column, 1 if column < columns else 0)
        visible = self._visible_rep_set()
        rows = self._folder_tree.flatten() if self._cursor_groups else []
        placed_headers: set[str] = set()
        if rows:
            row = col = 0
            for entry in rows:
                if entry.kind == "folder":
                    header = self._folder_headers.get(entry.node_id)
                    if header is None:
                        continue
                    if entry.item_count and not (
                        visible & set(self._folder_tree.descendant_item_ids(entry.node_id))
                    ):
                        continue
                    if col:
                        row += 1
                        col = 0
                    header.refresh(
                        name=entry.name,
                        collapsed=entry.collapsed,
                        count_text=self.i18n.tr("folder_items", count=entry.item_count),
                    )
                    self._preview_grid.addWidget(header, row, 0, 1, columns)
                    header.setVisible(True)
                    placed_headers.add(entry.node_id)
                    row += 1
                    continue
                if entry.node_id not in visible:
                    continue
                tile = self._tile_widget_for(entry.node_id)
                if tile is None:
                    continue
                self._preview_grid.addWidget(tile, row, col)
                tile.setVisible(True)
                col += 1
                if col >= columns:
                    col = 0
                    row += 1
        else:
            for index, tile in enumerate(self._tile_widgets):
                tile.setVisible(True)
                self._preview_grid.addWidget(tile, index // columns, index % columns)
        for folder_id, header in self._folder_headers.items():
            if folder_id not in placed_headers:
                header.setVisible(False)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def _main_strip_groups(self) -> list[CursorFileGroup]:
        """The groups shown in the collapsed strip: main roles, at most 8."""
        visible = self._visible_groups() if self._cursor_groups else []
        by_role = {}
        for group in visible:
            if group.role is not None and group.role not in by_role:
                by_role[group.role] = group
        chosen = [by_role[role] for role in MAIN_STRIP_ROLES if role in by_role]
        if not chosen:
            chosen = list(visible)
        return chosen[:MAIN_STRIP_LIMIT]

    def _arrange_strip_tiles(self) -> None:
        """Move tile widgets into the collapsed main-cursor strip."""
        while self._strip_layout.count():
            item = self._strip_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().setVisible(False)
        self._strip_layout.addStretch(1)
        for header in self._folder_headers.values():
            header.setVisible(False)
        while self._preview_grid.count():
            item = self._preview_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().setVisible(False)
        strip_names = {group.representative for group in self._main_strip_groups()}
        for name in self._tile_cursor_names:
            if name not in strip_names:
                tile = self._tile_widget_for(name)
                if tile is not None:
                    tile.setVisible(False)
        for group in self._main_strip_groups():
            tile = self._tile_widget_for(group.representative)
            if tile is None:
                continue
            self._strip_layout.insertWidget(self._strip_layout.count() - 1, tile)
            tile.setVisible(True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._suspended and self.parent() is None:
            self.set_suspended(False)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def _apply_collapsed_height(self) -> None:
        """Minimum/maximum height for the expanded vs collapsed preview."""
        if self._collapsed_mode:
            self.setMinimumHeight(150)
            self.setMaximumHeight(210)
            self._preview_scroll.setMinimumHeight(0)
        else:
            self.setMinimumHeight(250 if self._compact_mode else 280)
            self.setMaximumHeight(16_777_215)
            self._preview_scroll.setMinimumHeight(90 if self._compact_mode else 120)

    def set_collapsed(self, collapsed: bool, *, emit: bool = True) -> None:
        """Shrink the preview to a strip holding only the main cursors.

        The mapping selectors and hint hide with the grid; expanding brings
        the full folder-organized grid back.  Emits :signal:`collapsedChanged`
        so the owner can persist the choice (and give the freed room to the
        pack library next to the preview).
        """
        collapsed = bool(collapsed)
        if collapsed == self._collapsed_mode and hasattr(self, "_strip_widget"):
            self.btn_collapse.blockSignals(True)
            self.btn_collapse.setChecked(collapsed)
            self.btn_collapse.blockSignals(False)
            self._apply_collapsed_height()
            return
        self._collapsed_mode = collapsed
        blocked = self.btn_collapse.blockSignals(True)
        self.btn_collapse.setChecked(collapsed)
        self.btn_collapse.blockSignals(blocked)
        self.btn_collapse.setAccessibleName(
            self.i18n.tr("btn_preview_expand" if collapsed else "btn_preview_collapse")
        )
        self._preview_scroll.setVisible(not collapsed)
        self._strip_widget.setVisible(collapsed)
        self._selection_row.setVisible(not collapsed)
        self.hint_lbl.setVisible(not collapsed)
        self._apply_collapsed_height()
        self._arrange_preview_tiles()
        if emit:
            self.collapsedChanged.emit(collapsed)

    def is_collapsed(self) -> bool:
        return bool(getattr(self, "_collapsed_mode", False))

    def set_compact_density(self, compact: bool) -> None:
        """Use a shorter preview and tighter inner spacing in narrow windows."""
        self._compact_mode = compact
        self._apply_collapsed_height()

        outer_margins = (12, 10, 12, 8) if compact else (16, 14, 16, 12)
        well_margins = (6, 6, 6, 6) if compact else (10, 10, 10, 10)
        selection_margins = (4, 4, 4, 4) if compact else (8, 8, 8, 8)
        grid_margins = (2, 2, 2, 2) if compact else (8, 8, 8, 8)
        self._outer_layout.setContentsMargins(*outer_margins)
        self._outer_layout.setSpacing(8 if compact else 12)
        self._header_row.set_spacing(6 if compact else 8)
        self._well_layout.setContentsMargins(*well_margins)
        self._well_layout.setSpacing(4 if compact else 8)
        self._selection_row.layout().setContentsMargins(*selection_margins)
        self._selection_row.set_spacing(6 if compact else 10)
        self._target_col.setSpacing(3 if compact else 4)
        self._source_col.setSpacing(3 if compact else 4)
        self._preview_grid.setContentsMargins(*grid_margins)
        self._preview_grid.setSpacing(8 if compact else 12)
        self._arrange_preview_tiles()

    # --- Display options --------------------------------------------------
    def _on_bg_mode_clicked(self, idx: int) -> None:
        mode = {0: "dark", 1: "light", 2: "checker"}.get(idx, "dark")
        self._bg_mode = mode
        for canvas, _label in self._tiles:
            canvas.set_background_mode(mode)

    def _on_zoom_toggled(self, checked: bool) -> None:
        self._zoom = 2 if checked else 1
        self.btn_zoom.setText(self.i18n.tr("preview_zoom_2x" if checked else "preview_zoom_1x"))
        for canvas, _label in self._tiles:
            canvas.set_zoom(self._zoom)
        self._feedback.pulse(self.btn_zoom, "info")

    def _on_play_toggled(self, paused: bool) -> None:
        self._playing = not paused
        self.btn_play.setToolTip(
            self.i18n.tr("preview_play_hint" if paused else "preview_pause_hint")
        )
        self._restart_animation()

    def _on_mode_clicked(self, idx: int) -> None:
        mode = "essential" if idx == 0 else "all"
        if mode == self._mode:
            return
        self._mode = mode
        if self._current_theme_path is None:
            return
        self._loaded_key = None
        self.load_theme(
            self._current_theme_path,
            self._current_size,
            self._mappings,
            blocking=self._blocking_decode,
            force=True,
        )

    def _visible_groups(self) -> list[CursorFileGroup]:
        """Distinct cursor groups for the current Essential/All mode."""
        if not self._cursor_groups:
            return [
                CursorFileGroup(name, (name,), cursor_role_for_filename(name), path)
                for name, (path, _theme) in sorted(self._cursor_files.items())
            ]
        if self._mode != "essential":
            return list(self._cursor_groups)
        essential_roles = {
            role
            for role in (cursor_role_for_filename(n) for n in ESSENTIAL_CURSOR_NAMES)
            if role is not None
        }
        return [
            group for group in self._cursor_groups
            if group.role in essential_roles
            or _cursor_stem(group.representative) in ESSENTIAL_CURSOR_NAMES
            or _cursor_stem(group.representative) in CURSOR_FRIENDLY_NAMES
        ]

    def _visible_tile_names(self) -> list[str]:
        return [group.representative for group in self._visible_groups()]

    # --- Cursor folders (FolderTree-backed) --------------------------------

    def folder_layout(self, theme_key: str | None = None) -> dict:
        """The persisted folder snapshot for a theme (defaults to the shown one)."""
        key = theme_key or self._folder_theme_key
        if key == self._folder_theme_key and self._folder_tree is not None:
            return self._folder_tree.to_dict()
        return self._folder_layouts.get(key, {})

    def set_folder_layouts(self, layouts: dict[str, dict] | None) -> None:
        """Replace every stored per-theme cursor layout (owner persists these)."""
        self._folder_layouts = {
            str(key): FolderTree.sanitize_data(value)
            for key, value in (layouts or {}).items()
        }

    def set_folder_layout(self, theme_key: str, data: dict | None) -> None:
        """Store one theme's layout; re-arrange immediately if it is shown."""
        self._folder_layouts[str(theme_key)] = FolderTree.sanitize_data(data or {})
        if str(theme_key) == self._folder_theme_key:
            reps = [g.representative for g in self._cursor_groups]
            self._folder_tree = FolderTree.from_dict(
                self._folder_layouts[str(theme_key)], known_ids=reps
            )
            self._folder_tree.reconcile(reps)
            self._sync_folder_headers()
            self._arrange_preview_tiles()

    def _emit_folder_layout(self) -> None:
        if not self._folder_theme_key:
            return
        data = self._folder_tree.to_dict()
        self._folder_layouts[self._folder_theme_key] = data
        self.foldersChanged.emit(self._folder_theme_key, data)

    def _expand_folder_ancestors(self, node_id: str) -> None:
        parent = self._folder_tree.parent_of(node_id) or ROOT_ID
        while parent:
            self._folder_tree.set_collapsed(parent, False)
            parent = self._folder_tree.parent_of(parent) or ROOT_ID

    def create_cursor_folder(self, name: str, parent_id: str = ROOT_ID) -> str:
        """Create a cursor folder; returns its id (``""`` if it cannot)."""
        folder_id = self._folder_tree.create_folder(name or "", parent_id=parent_id)
        if folder_id:
            self._expand_folder_ancestors(folder_id)
            self._sync_folder_headers()
            self._emit_folder_layout()
            self._arrange_preview_tiles()
        return folder_id

    def rename_cursor_folder(self, folder_id: str, name: str) -> bool:
        if self._folder_tree.rename_folder(folder_id, name):
            self._emit_folder_layout()
            self._arrange_preview_tiles()
            return True
        return False

    def ungroup_cursor_folder(self, folder_id: str) -> bool:
        if self._folder_tree.delete_folder(folder_id):
            self._sync_folder_headers()
            self._emit_folder_layout()
            self._arrange_preview_tiles()
            return True
        return False

    def toggle_cursor_folder(self, folder_id: str) -> bool:
        collapsed = self._folder_tree.toggle_collapsed(folder_id)
        self._emit_folder_layout()
        self._arrange_preview_tiles()
        return collapsed

    def move_cursor(
        self, node_id: str, parent_id: str = ROOT_ID, index: int | None = None
    ) -> bool:
        """Move a cursor/folder to ``index`` in ``parent_id`` (drag & drop)."""
        if self._folder_tree.move(node_id, parent_id=parent_id, index=index):
            self._expand_folder_ancestors(node_id)
            self._sync_folder_headers()
            self._emit_folder_layout()
            self._arrange_preview_tiles()
            return True
        return False

    def move_cursor_before(self, node_id: str, target_id: str, *, after: bool = False) -> bool:
        if self._folder_tree.move_before(node_id, target_id, after=after):
            self._expand_folder_ancestors(node_id)
            self._sync_folder_headers()
            self._emit_folder_layout()
            self._arrange_preview_tiles()
            return True
        return False

    def reset_cursor_layout(self) -> None:
        """Drop all folders/order for this theme back to the default order."""
        reps = [group.representative for group in self._cursor_groups]
        self._folder_tree = FolderTree()
        self._folder_tree.reconcile(reps)
        for header in self._folder_headers.values():
            header.deleteLater()
        self._folder_headers.clear()
        self._emit_folder_layout()
        self._arrange_preview_tiles()

    def _prompt_new_folder(self, parent_id: str = ROOT_ID, with_item: str | None = None) -> str:
        name, ok = QInputDialog.getText(
            self,
            self.i18n.tr("preview_folder_prompt_title"),
            self.i18n.tr("folder_name_prompt"),
        )
        if not ok or not name.strip():
            return ""
        folder_id = self.create_cursor_folder(name, parent_id=parent_id)
        if folder_id and with_item:
            self._folder_tree.move_into(with_item, folder_id)
            self._emit_folder_layout()
            self._arrange_preview_tiles()
        return folder_id

    def _prompt_rename_folder(self, folder_id: str) -> None:
        current = self._folder_tree.folder_name(folder_id)
        name, ok = QInputDialog.getText(
            self,
            self.i18n.tr("folder_rename"),
            self.i18n.tr("folder_name_prompt"),
            text=current,
        )
        if ok and name.strip():
            self.rename_cursor_folder(folder_id, name)

    def _sync_folder_headers(self) -> None:
        """Create header widgets for folders that contain visible cursors."""
        visible = self._visible_rep_set()
        wanted: dict[str, str] = {}
        for row in self._folder_tree.flatten(include_collapsed=True):
            if row.kind != "folder":
                continue
            descendants = set(self._folder_tree.descendant_item_ids(row.node_id))
            if visible & descendants:
                wanted[row.node_id] = row.name
        for folder_id in list(self._folder_headers):
            if folder_id not in wanted:
                self._folder_headers.pop(folder_id).deleteLater()
        for folder_id in wanted:
            if folder_id not in self._folder_headers:
                header = _FolderHeader(self, folder_id)
                header.setParent(self._preview_content)
                self._folder_headers[folder_id] = header

    # --- Click-driven preview cursor ---------------------------------------
    def is_preview_cursor_active(self) -> bool:
        return self._preview_cursor_active

    def _update_hint(self) -> None:
        if not hasattr(self, "hint_lbl"):
            return
        key = "preview_hint_active" if self._preview_cursor_active else "preview_hint"
        self.hint_lbl.setText(self.i18n.tr(key))

    def _tile_index_for(self, widget: QWidget | None) -> int | None:
        """Return the preview tile that owns ``widget`` (canvas, label or tile)."""
        node = widget
        while node is not None:
            for index, tile in enumerate(self._tile_widgets):
                if node is tile:
                    return index
            node = node.parentWidget()
        return None

    def _apply_override_cursor(self, cursor: QCursor) -> None:
        if self._override_applied:
            QApplication.changeOverrideCursor(cursor)
            return
        QApplication.setOverrideCursor(cursor)
        self._override_applied = True

    def refresh_preview_cursor(self) -> None:
        """Re-apply the preview cursor for the active tile's current frame."""
        if not self._preview_cursor_active:
            return
        index = self._active_tile_index
        if index is None or not 0 <= index < len(self._tiles):
            self.dismiss_preview_cursor()
            return
        cursor = self._tiles[index][0].cursor_for_display()
        if cursor is not None:
            self._apply_override_cursor(cursor)

    def active_preview_cursor_path(self) -> Path | None:
        """Return the cursor file shown by the active preview tile, if any."""
        index = self._active_tile_index
        if index is None or not 0 <= index < len(self._tile_cursor_names):
            return None
        name = self._tile_cursor_names[index]
        source = self._mappings.get(name, name)
        info = self._cursor_files.get(source)
        return info[0] if info else None

    def activate_preview_cursor(self, index: int) -> bool:
        """Show ``index``'s cursor for the whole app; any click dismisses it."""
        if not 0 <= index < len(self._tiles):
            return False
        canvas = self._tiles[index][0]
        cursor = canvas.cursor_for_display()
        if cursor is None:
            return False
        if (
            self._active_tile_index is not None
            and self._active_tile_index < len(self._tiles)
        ):
            self._tiles[self._active_tile_index][0].set_preview_active(False)
        self._active_tile_index = index
        self._preview_cursor_active = True
        canvas.set_preview_active(True)
        self._apply_override_cursor(cursor)
        self._update_hint()
        name = self._tile_cursor_names[index] if index < len(self._tile_cursor_names) else ""
        self.previewCursorActivated.emit(name)
        return True

    def dismiss_preview_cursor(self) -> None:
        """Restore the normal pointer and clear the active tile ring."""
        was_active = self._preview_cursor_active
        index = self._active_tile_index
        if index is not None and 0 <= index < len(self._tiles):
            self._tiles[index][0].set_preview_active(False)
        self._active_tile_index = None
        self._preview_cursor_active = False
        self._swallow_release = False
        if self._override_applied:
            self._override_applied = False
            QApplication.restoreOverrideCursor()
        if hasattr(self, "hint_lbl"):
            self._update_hint()
        if was_active:
            self.previewCursorReleased.emit()

    def _folder_id_for(self, widget: QWidget | None) -> str | None:
        node = widget
        while node is not None:
            if isinstance(node, _FolderHeader):
                return node.folder_id
            node = node.parentWidget()
        return None

    def _click_tile(self, index: int) -> bool:
        """The click half of the press/release pair (see :meth:`eventFilter`)."""
        if self._preview_cursor_active:
            if index == self._active_tile_index:
                self.dismiss_preview_cursor()
            else:
                self.activate_preview_cursor(index)
            return True
        return self.activate_preview_cursor(index)

    def _drag_payload(self, kind: str, node_id: str) -> QMimeData:
        mime = QMimeData()
        mime.setData(
            CURSOR_DRAG_MIME,
            json.dumps({"kind": kind, "id": node_id}).encode("utf-8"),
        )
        mime.setText(node_id)
        return mime

    def _parse_drag_mime(self, mime) -> tuple[str, str] | None:
        if mime is None:
            return None
        if mime.hasFormat(CURSOR_DRAG_MIME):
            try:
                payload = json.loads(bytes(mime.data(CURSOR_DRAG_MIME)).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None
            kind, node_id = str(payload.get("kind") or ""), str(payload.get("id") or "")
            return (kind, node_id) if kind in ("cursor", "folder") and node_id else None
        text = mime.text() if mime.hasText() else ""
        if text in self._group_by_rep:
            return ("cursor", text)
        if text and self._folder_tree.is_folder(text):
            return ("folder", text)
        return None

    def _start_tile_drag(self, pending: dict) -> None:
        source = pending.get("widget")
        if source is None:
            return
        drag = QDrag(source)
        drag.setMimeData(self._drag_payload(pending["kind"], pending["id"]))
        pixmap = source.grab()
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            point = pending.get("pos")
            if point is not None:
                hot = source.mapFromGlobal(point)
                drag.setHotSpot(QPoint(max(0, hot.x()), max(0, hot.y())))
        self._press_dragging = True
        drag.exec(Qt.DropAction.MoveAction)
        self._press_dragging = False
        self._press_pending = None
        self._swallow_release = True

    def _preview_drag_enter(self, widget, event) -> bool:
        if self._parse_drag_mime(event.mimeData()) is None:
            return False
        self._clear_drop_highlights()
        if isinstance(widget, _DropHighlightWidget):
            widget._set_drop_highlight(True)
        return True

    def _preview_drag_move(self, widget, event) -> bool:
        return self._parse_drag_mime(event.mimeData()) is not None

    def _preview_drag_leave(self, widget) -> None:
        self._clear_drop_highlights()

    def _clear_drop_highlights(self) -> None:
        for tile in self._tile_widgets:
            if isinstance(tile, _PreviewTile):
                tile._set_drop_highlight(False)
        for header in self._folder_headers.values():
            header._set_drop_highlight(False)

    def _preview_drop(self, widget, event) -> bool:
        parsed = self._parse_drag_mime(event.mimeData())
        self._clear_drop_highlights()
        if parsed is None:
            return False
        kind, node_id = parsed
        tree = self._folder_tree
        if isinstance(widget, _FolderHeader):
            folder_id = widget.folder_id
            if not tree.move_into(node_id, folder_id):
                return False
            tree.set_collapsed(folder_id, False)
            self._expand_folder_ancestors(node_id)
        elif isinstance(widget, _PreviewTile):
            after = False
            position = event.position() if hasattr(event, "position") else None
            if position is not None:
                after = position.x() > widget.width() / 2
            if not tree.move_before(node_id, widget.cursor_name, after=after):
                return False
            self._expand_folder_ancestors(node_id)
        else:  # preview background: back to the top level, at the end
            if not tree.move_into(node_id, ROOT_ID):
                return False
        self._sync_folder_headers()
        self._emit_folder_layout()
        self._arrange_preview_tiles()
        return True

    def _show_tile_context_menu(self, name: str, global_pos: QPoint) -> None:
        menu = QMenu(self)
        if name in self._tile_cursor_names:
            menu.addAction(
                name,
                lambda: self._click_tile(self._tile_cursor_names.index(name)),
            )
        menu.addSeparator()
        move_menu = menu.addMenu(self.i18n.tr("move_to_folder"))
        parent = self._folder_tree.parent_of(name)
        if parent:
            move_menu.addAction(
                self.i18n.tr("move_to_top_level"),
                lambda: self.move_cursor(name, ROOT_ID),
            )
        folder_rows = [
            row for row in self._folder_tree.flatten(include_collapsed=True)
            if row.kind == "folder" and row.node_id != parent
        ]
        for row in folder_rows:
            label = "    " * row.depth + row.name
            move_menu.addAction(
                label, lambda _fid=row.node_id, n=name: self.move_cursor(n, _fid)
            )
        move_menu.addAction(
            self.i18n.tr("new_folder_with_item"),
            lambda: self._prompt_new_folder(with_item=name),
        )
        menu.exec(global_pos)

    def _show_folder_context_menu(self, folder_id: str, global_pos: QPoint) -> None:
        menu = QMenu(self)
        folder = next(
            (r for r in self._folder_tree.flatten(include_collapsed=True)
             if r.kind == "folder" and r.node_id == folder_id),
            None,
        )
        if folder is not None and folder.collapsed:
            menu.addAction(self.i18n.tr("folder_expand"), lambda: self.toggle_cursor_folder(folder_id))
        else:
            menu.addAction(self.i18n.tr("folder_collapse_action"), lambda: self.toggle_cursor_folder(folder_id))
        menu.addAction(self.i18n.tr("folder_rename"), lambda: self._prompt_rename_folder(folder_id))
        menu.addAction(
            self.i18n.tr("folder_new"),
            lambda: self._prompt_new_folder(parent_id=folder_id),
        )
        menu.addSeparator()
        menu.addAction(self.i18n.tr("folder_ungroup"), lambda: self.ungroup_cursor_folder(folder_id))
        menu.exec(global_pos)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Turn preview clicks into app-wide cursor preview without extra UI.

        Clicks land here before any widget sees them, so a click that only
        dismisses (or starts) the preview never triggers the widget underneath.
        A press that *moves* past Qt's drag distance instead starts a
        drag & drop of the tile/folder (activation waits for the release,
        so a plain click behaves exactly as before), and a right-click
        opens the folder menu for the tile/header.
        """
        etype = event.type()
        if etype == QEvent.Type.KeyPress:
            key = event.key() if hasattr(event, "key") else None
            if key == Qt.Key.Key_Escape:
                self._press_pending = None
                self._press_dragging = False
            if self._preview_cursor_active and key == Qt.Key.Key_Escape:
                self.dismiss_preview_cursor()
                return True
            return False
        if etype == QEvent.Type.MouseMove:
            pending = self._press_pending
            if pending is not None and not self._press_dragging:
                buttons = event.buttons() if hasattr(event, "buttons") else Qt.MouseButton.NoButton
                if buttons & Qt.MouseButton.LeftButton:
                    global_pos = (
                        event.globalPosition().toPoint()
                        if hasattr(event, "globalPosition")
                        else pending["pos"]
                    )
                    distance = QApplication.startDragDistance()
                    if (global_pos - pending["pos"]).manhattanLength() > distance:
                        self._start_tile_drag(pending)
                        return True
            return False
        if etype == QEvent.Type.MouseButtonPress:
            widget = watched if isinstance(watched, QWidget) else None
            if widget is None:
                return False
            folder_id = self._folder_id_for(widget)
            index = self._tile_index_for(widget)
            button = event.button() if hasattr(event, "button") else Qt.MouseButton.NoButton
            global_pos = (
                event.globalPosition().toPoint()
                if hasattr(event, "globalPosition")
                else widget.mapToGlobal(QPoint(0, 0))
            )
            if button == Qt.MouseButton.RightButton:
                if folder_id is not None:
                    self._show_folder_context_menu(folder_id, global_pos)
                    return True
                if index is not None:
                    self._show_tile_context_menu(self._tile_cursor_names[index], global_pos)
                    return True
                return False
            if button != Qt.MouseButton.LeftButton:
                return False
            if folder_id is not None:
                self._press_pending = {
                    "kind": "folder", "id": folder_id, "pos": global_pos, "widget": widget,
                }
                self._press_dragging = False
                self._swallow_release = True
                return True
            if index is not None:
                self._press_pending = {
                    "kind": "cursor",
                    "id": self._tile_cursor_names[index],
                    "pos": global_pos,
                    "widget": widget,
                    "index": index,
                }
                self._press_dragging = False
                self._swallow_release = True
                return True
            if self._preview_cursor_active:
                # Any other click removes the preview.
                self.dismiss_preview_cursor()
                self._swallow_release = True
                return True
            return False
        if etype == QEvent.Type.MouseButtonRelease:
            pending, self._press_pending = self._press_pending, None
            if pending is not None:
                was_dragging, self._press_dragging = self._press_dragging, False
                if was_dragging:
                    self._swallow_release = False
                    return True
                if pending["kind"] == "folder":
                    self.toggle_cursor_folder(pending["id"])
                    self._swallow_release = False
                    return True
                self._swallow_release = False
                return self._click_tile(pending["index"])
            if self._swallow_release:
                self._swallow_release = False
                return True
            return False
        if etype == QEvent.Type.MouseButtonDblClick:
            widget = watched if isinstance(watched, QWidget) else None
            if widget is None or not hasattr(event, "button"):
                return False
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            index = self._tile_index_for(widget)
            if self._preview_cursor_active:
                if index is None or index == self._active_tile_index:
                    self.dismiss_preview_cursor()
                else:
                    self.activate_preview_cursor(index)
                self._swallow_release = True
                return True
            if index is not None:
                self._swallow_release = self.activate_preview_cursor(index)
                return self._swallow_release
            return False
        return False

    def _on_inherit_toggled(self, checked: bool) -> None:
        self._inherit_enabled = checked
        if self._current_theme_path is not None:
            self.load_theme(self._current_theme_path, self._current_size, self._mappings)

    def _cancel_pending_decodes(self) -> None:
        """Cancel queued work and cooperatively stop running decode workers."""
        self._decode_cancel_event.set()
        self._decode_pool.clear()
        self._decode_cancel_event = threading.Event()
        self._pending_decodes = 0
        self._decode_requests.clear()
        self._deferred_decodes.clear()

    def clear_preview(self) -> None:
        self.dismiss_preview_cursor()
        self._press_pending = None
        self._press_dragging = False
        self._generation += 1
        self._cancel_pending_decodes()
        self._loaded_key = None
        self._anim_timer.stop()
        self._animations.clear()
        self.btn_play.setVisible(False)
        for tile in self._tile_widgets:
            tile.deleteLater()
        for header in self._folder_headers.values():
            header.deleteLater()
        self._folder_headers.clear()
        self._cursor_groups = []
        self._group_by_member = {}
        self._group_by_rep = {}
        while self._preview_grid.count():
            self._preview_grid.takeAt(0)
        while self._strip_layout.count():
            self._strip_layout.takeAt(0)
        self._strip_layout.addStretch(1)
        self._tiles.clear()
        self._tile_widgets.clear()
        self._tile_cursor_names.clear()
        self._cursor_files.clear()
        for selector in (self.target_selector, self.source_selector):
            selector.blockSignals(True)
            selector.clear()
            selector.blockSignals(False)
            selector.setEnabled(False)
        self._preview_scroll.verticalScrollBar().setValue(0)
        self.default_btn.setEnabled(False)
        self.mode_selector.setVisible(False)

    def set_suspended(self, suspended: bool, *, reload: bool = True) -> None:
        """Release preview resources while hidden and reload only on return."""
        if self._suspended == suspended:
            return
        self._suspended = suspended
        if suspended:
            self.clear_preview()
        elif reload and self._current_theme_path is not None:
            self.load_theme(
                self._current_theme_path,
                self._current_size,
                self._mappings,
                force=True,
            )

    def _uninstall_event_filter(self) -> None:
        """Detach this preview from the application-wide event stream."""
        if not getattr(self, "_event_filter_installed", False):
            return
        self._event_filter_installed = False
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except (RuntimeError, TypeError):
                pass

    def shutdown(self) -> None:
        """Stop timers/work before the owning window is destroyed."""
        self._suspended = True
        self.dismiss_preview_cursor()
        if hasattr(self, "_feedback"):
            self._feedback.stop_all()
        self.clear_preview()
        self._decode_pool.clear()
        self._uninstall_event_filter()

    def event(self, event) -> bool:
        # The widget can be deleted by its parent window; detach the
        # application-wide filter before Qt destroys the Python object.
        if event is not None and event.type() == QEvent.Type.DeferredDelete:
            self._uninstall_event_filter()
        return super().event(event)

    def load_theme(
        self,
        theme_path: Path,
        preferred_size: int = 32,
        mappings: dict[str, str] | None = None,
        *,
        blocking: bool = False,
        force: bool = False,
    ) -> None:
        theme_path = Path(theme_path)
        mappings = dict(mappings or {})
        load_key = (
            str(theme_path),
            int(preferred_size),
            tuple(sorted(mappings.items())),
            bool(self._inherit_enabled),
            bool(blocking),
            str(self._mode),
        )
        if self._suspended:
            # Remember the request, but do not decode until the window is shown.
            self._current_theme_path = theme_path
            self._current_size = preferred_size
            self._mappings = mappings
            self.clear_preview()
            return
        if not force and load_key == self._loaded_key:
            return

        self._blocking_decode = blocking
        selected_target = self.target_selector.currentData()
        self._current_theme_path = theme_path
        self._current_size = preferred_size
        self._mappings = mappings
        self.clear_preview()
        self._loaded_key = load_key
        self._frame_idx = 0

        cursors_dir = theme_path / "cursors"
        if not cursors_dir.is_dir():
            self._loaded_key = None
            return

        chain = resolve_theme_inheritance_chain(theme_path) if self._inherit_enabled else [theme_path]
        for dir_idx, theme_dir in enumerate(chain):
            cursor_dir = theme_dir / "cursors"
            if not cursor_dir.is_dir():
                continue
            try:
                entries = sorted(cursor_dir.iterdir(), key=lambda path: path.name)
            except OSError:
                continue
            for path in entries:
                if path.is_file():
                    self._cursor_files.setdefault(
                        path.name, (path, "" if dir_idx == 0 else theme_dir.name)
                    )

        # One tile per distinct cursor: alias names (left_ptr/arrow/X_cursor/
        # hash files…) collapse into their canonical-role group, so a Linux
        # pack no longer floods the preview with the same image dozens of
        # times.  Mappings normalize to group representatives on both sides.
        self._cursor_groups = group_cursor_files(self._cursor_files)
        self._group_by_member = {
            member: group for group in self._cursor_groups for member in group.members
        }
        self._group_by_rep = {group.representative: group for group in self._cursor_groups}

        def _rep_of(name: object) -> str | None:
            if not isinstance(name, str):
                return None
            group = self._group_by_member.get(name)
            return group.representative if group is not None else None

        normalized: dict[str, str] = {}
        for target_name, source_name in self._mappings.items():
            target_rep, source_rep = _rep_of(target_name), _rep_of(source_name)
            if target_rep and source_rep and target_rep != source_rep:
                normalized[target_rep] = source_rep
        self._mappings = normalized

        if _rep_of(selected_target) is None:
            selected_target = self._cursor_groups[0].representative if self._cursor_groups else None
        else:
            selected_target = _rep_of(selected_target)
        selected_source = (
            self._mappings.get(selected_target, selected_target)
            if isinstance(selected_target, str)
            else None
        )

        # Folder layout for this theme (persisted via foldersChanged).
        self._folder_theme_key = theme_path.name
        stored_layout = self._folder_layouts.get(self._folder_theme_key)
        reps = [group.representative for group in self._cursor_groups]
        self._folder_tree = FolderTree.from_dict(stored_layout, known_ids=reps)
        layout_changed = self._folder_tree.reconcile(reps)
        visible_reps = self._visible_rep_set()
        self._sync_folder_headers()

        # Create tiles in folder order so folder headers can span the grid.
        ordered_reps: list[str] = []
        for entry in self._folder_tree.flatten(include_collapsed=True):
            if entry.kind == "item" and entry.node_id in visible_reps:
                ordered_reps.append(entry.node_id)
        for rep in reps:  # safety net; reconcile already placed every rep
            if rep in visible_reps and rep not in ordered_reps:
                ordered_reps.append(rep)
        for index, name in enumerate(ordered_reps):
            tile = _PreviewTile(self, name)
            cell = QVBoxLayout(tile)
            cell.setContentsMargins(4, 4, 4, 4)
            cell.setSpacing(4)
            cell.setAlignment(Qt.AlignmentFlag.AlignCenter)

            canvas = CheckerboardCanvas(56)
            canvas.set_background_mode(self._bg_mode)
            canvas.set_zoom(self._zoom)
            canvas.set_override(self._mappings.get(name, name) != name)
            label = ElidedLabel(self._cursor_option_label(name))
            label.setObjectName("subtleText")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cell.addWidget(canvas, alignment=Qt.AlignmentFlag.AlignCenter)
            cell.addWidget(label)

            self._tile_widgets.append(tile)
            self._tiles.append((canvas, label))
            self._tile_cursor_names.append(name)
            source = self._mappings.get(name, name)
            if self._blocking_decode or self._tile_should_decode(index):
                self._load_tile_cursor(index, name, source, restart_timer=False)
            else:
                self._deferred_decodes.append((index, name, source))
        self._arrange_preview_tiles()
        if stored_layout is not None and layout_changed:
            self._emit_folder_layout()
        QTimer.singleShot(0, self._drain_deferred_decodes)
        self.target_selector.blockSignals(True)
        self.source_selector.blockSignals(True)
        for group in self._cursor_groups:
            name = group.representative
            option = self._cursor_option_label(name)
            self.target_selector.addItem(option, name)
            self.source_selector.addItem(option, name)
        target_index = self.target_selector.findData(selected_target)
        source_index = self.source_selector.findData(selected_source)
        self.target_selector.setCurrentIndex(target_index)
        self.source_selector.setCurrentIndex(source_index)
        self.target_selector.blockSignals(False)
        self.source_selector.blockSignals(False)
        # Editable combo boxes otherwise scroll to the cursor at the end of
        # the text, hiding the beginning when the compact layout is narrow.
        self.target_selector.lineEdit().setCursorPosition(0)
        self.source_selector.lineEdit().setCursorPosition(0)
        self.target_selector.setEnabled(bool(self._cursor_files))
        self.source_selector.setEnabled(bool(self._cursor_files))
        self.default_btn.setEnabled(bool(self._cursor_files))
        self.mode_selector.setVisible(len(self._cursor_groups) > len(ESSENTIAL_CURSOR_NAMES) // 2)
        self._restart_animation()

    def _cursor_option_label(self, name: str) -> str:
        stem = _cursor_stem(name)
        key = CURSOR_FRIENDLY_TRANSLATION_KEYS.get(stem)
        friendly = self.i18n.tr(key) if key else CURSOR_FRIENDLY_NAMES.get(stem, name)
        return friendly if friendly == name else f"{friendly} ({name})"

    def _on_target_changed(self, _index: int) -> None:
        target = self.target_selector.currentData()
        if not isinstance(target, str) or target not in self._cursor_files:
            self.default_btn.setEnabled(False)
            return
        source = self._mappings.get(target, target)
        source_index = self.source_selector.findData(source)
        self.source_selector.blockSignals(True)
        self.source_selector.setCurrentIndex(source_index)
        self.source_selector.blockSignals(False)
        self.source_selector.lineEdit().setCursorPosition(0)
        self.target_selector.lineEdit().setCursorPosition(0)
        self.default_btn.setEnabled(True)

    def _on_source_changed(self, _index: int) -> None:
        self.source_selector.lineEdit().setCursorPosition(0)
        target = self.target_selector.currentData()
        source = self.source_selector.currentData()
        if isinstance(target, str) and isinstance(source, str):
            self._on_mapping_changed(target, source)

    def _on_mapping_changed(self, target: str, source: str) -> None:
        # Normalize alias names to their group representative: the stored
        # mapping (and the generated theme) works per distinct cursor.
        target_group = self._group_by_member.get(target)
        if target_group is not None:
            target = target_group.representative
        source_group = self._group_by_member.get(source)
        if source_group is not None:
            source = source_group.representative
        if source == target:
            self._mappings.pop(target, None)
        else:
            self._mappings[target] = source
        if self._current_theme_path is not None:
            self._loaded_key = (
                str(self._current_theme_path),
                int(self._current_size),
                tuple(sorted(self._mappings.items())),
                bool(self._inherit_enabled),
                bool(self._blocking_decode),
                str(self._mode),
            )

        try:
            target_index = self._tile_cursor_names.index(target)
        except ValueError:
            target_index = -1
        if target_index >= 0:
            self._tiles[target_index][0].set_override(source != target)
            self._load_tile_cursor(target_index, target, source)
        self.default_btn.setEnabled(True)
        self.mappingChanged.emit(target, source)

    def restore_selected_cursor(self) -> None:
        target = self.target_selector.currentData()
        if isinstance(target, str) and target in self._cursor_files:
            source_index = self.source_selector.findData(target)
            if source_index >= 0:
                self.source_selector.setCurrentIndex(source_index)
                self._feedback.pulse(self.default_btn, "info")

    @staticmethod
    def _pixmap_for_tile(frame_img, xhot: int, yhot: int) -> tuple[QPixmap, int, int]:
        pix = QPixmap.fromImage(frame_img) if isinstance(frame_img, QImage) else frame_img
        if pix.width() > 128 or pix.height() > 128:
            old_width, old_height = pix.width(), pix.height()
            pix = pix.scaled(
                128, 128,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            xhot = int(round(xhot * pix.width() / max(1, old_width)))
            yhot = int(round(yhot * pix.height() / max(1, old_height)))
        pix.setDevicePixelRatio(1.0)
        return pix, xhot, yhot

    def _frames_for_tile(self, raw_frames) -> list[tuple[QPixmap, int, int, int]]:
        """Decode raw Xcursor frames down to tile-sized pixmaps."""
        frames: list[tuple[QPixmap, int, int, int]] = []
        for frame_img, xhot, yhot, delay in raw_frames or []:
            pix, scaled_xhot, scaled_yhot = self._pixmap_for_tile(frame_img, xhot, yhot)
            if not pix.isNull():
                frames.append((pix, scaled_xhot, scaled_yhot, int(delay)))
        return frames

    def _apply_tile_frames(
        self,
        index: int,
        name: str,
        source: str,
        inherited_from: str,
        frames: list[tuple[QPixmap, int, int, int]],
    ) -> None:
        """Paint decoded frames onto tile ``index`` (or a placeholder tooltip)."""
        canvas, label = self._tiles[index]
        if not frames:
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} uses {source} (unsupported or invalid Xcursor file)")
            label.setToolTip(canvas.toolTip())
            return
        pix, xhot, yhot, _delay = frames[0]
        canvas.set_cursor_frame(pix, xhot, yhot)
        if index == self._active_tile_index:
            self.refresh_preview_cursor()
        tip = self._tile_tooltip(name, source, pix, inherited_from)
        group = self._group_by_rep.get(name)
        if group is not None and len(group.members) > 1:
            aliases = ", ".join(m for m in group.members if m != name)
            tip += f"\n{self.i18n.tr('preview_aliases_tooltip', count=len(group.members) - 1, names=aliases)}"
        canvas.setToolTip(tip)
        label.setToolTip(tip)
        if len(frames) > 1:
            self._remember_animation(index, frames)

    def _load_tile_cursor(
        self,
        index: int,
        name: str,
        source: str,
        restart_timer: bool = True,
    ) -> None:
        self._animations = [item for item in self._animations if item[0] != index]
        if not self._blocking_decode:
            self._schedule_tile_decode(index, name, source)
            if restart_timer:
                self._restart_animation()
            return
        canvas, label = self._tiles[index]
        cursor_info = self._cursor_files.get(source)
        if cursor_info is None:
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} (source cursor not found)")
            label.setToolTip(canvas.toolTip())
            if restart_timer:
                self._restart_animation()
            return

        cursor_path, inherited_from = cursor_info
        raw_frames = dep("parse_xcursor")(cursor_path, self._current_size)
        self._apply_tile_frames(
            index, name, source, inherited_from, self._frames_for_tile(raw_frames)
        )
        if restart_timer:
            self._restart_animation()

    @staticmethod
    def _tile_tooltip(name: str, source: str, pix: QPixmap, inherited_from: str = "") -> str:
        friendly = CURSOR_FRIENDLY_NAMES.get(name, name)
        source_friendly = CURSOR_FRIENDLY_NAMES.get(source, source)
        tip = (
            f"{friendly} ({name}) uses {source_friendly} ({source}) · "
            f"{pix.width()}x{pix.height()}px"
        )
        if inherited_from:
            tip += f" · Inherits: {inherited_from}"
        return tip

    def _schedule_tile_decode(self, index: int, name: str, source: str) -> None:
        if self._suspended:
            return
        # A mapping change supersedes an older request for the same tile.
        self._deferred_decodes = [item for item in self._deferred_decodes if item[0] != index]
        cursor_info = self._cursor_files.get(source)
        payload = {"name": name, "source": source}
        if cursor_info is None:
            self._next_decode_request += 1
            self._decode_requests[index] = self._next_decode_request
            canvas, label = self._tiles[index]
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} (source cursor not found)")
            label.setToolTip(canvas.toolTip())
            return
        cursor_path, inherited_from = cursor_info
        payload["inherited_from"] = inherited_from
        # Keep queued task retention bounded.  Deferred tiles are drained as
        # workers finish, rather than queuing an entire large cursor pack.
        if self._pending_decodes >= 48:
            self._deferred_decodes.append((index, name, source))
            return
        self._next_decode_request += 1
        request_id = self._next_decode_request
        self._decode_requests[index] = request_id
        payload["request_id"] = request_id
        self._pending_decodes += 1
        task = _PreviewDecodeTask(
            self._decode_signals, self._generation, index, payload,
            cursor_path, self._current_size, self._decode_cancel_event,
        )
        self._decode_pool.start(task)

    def _tile_should_decode(self, index: int) -> bool:
        """Return whether a tile is in the preview's current visible rows."""
        if self._blocking_decode:
            return True
        if index < 0 or index >= len(self._tile_widgets):
            return False
        if index < len(self._tile_cursor_names):
            parent = self._folder_tree.parent_of(self._tile_cursor_names[index]) or ROOT_ID
            while parent:
                row = next(
                    (r for r in self._folder_tree.flatten(include_collapsed=True)
                     if r.kind == "folder" and r.node_id == parent),
                    None,
                )
                if row is not None and row.collapsed:
                    return False  # hidden until the folder expands
                parent = self._folder_tree.parent_of(parent) or ROOT_ID
        viewport = self._preview_scroll.viewport()
        # Before the first layout there is no useful geometry.  Decode a small
        # initial batch so async previews still populate as soon as shown.
        if viewport.height() <= 0 or self._preview_content.height() <= 0:
            return index < 24
        tile = self._tile_widgets[index]
        top = self._preview_scroll.verticalScrollBar().value()
        return tile.y() < top + viewport.height() and tile.y() + tile.height() > top

    def _drain_deferred_decodes(self) -> None:
        if self._suspended:
            return
        remaining: list[tuple[int, str, str]] = []
        for index, name, source in list(self._deferred_decodes):
            if self._pending_decodes >= 48 or not self._tile_should_decode(index):
                remaining.append((index, name, source))
                continue
            self._schedule_tile_decode(index, name, source)
        self._deferred_decodes = remaining

    def _on_tile_decoded(self, generation: int, index: int, payload: dict, qimages) -> None:
        if generation != self._generation or self._suspended:
            return  # stale result from a previous theme/size or a hidden window
        self._pending_decodes = max(0, self._pending_decodes - 1)
        if not isinstance(payload, dict):
            self._drain_deferred_decodes()
            return
        request_id = payload.get("request_id")
        if index >= len(self._tiles) or request_id != self._decode_requests.get(index):
            # A newer mapping request owns this tile; do not overwrite it.
            self._drain_deferred_decodes()
            return
        self._decode_requests.pop(index, None)
        name = payload.get("name", "")
        source = payload.get("source", name)
        inherited_from = payload.get("inherited_from", "")
        # Tiles are at most 56 px; retaining full-size animation frames
        # wastes memory without improving what the user can see.
        self._apply_tile_frames(
            index, name, source, inherited_from, self._frames_for_tile(qimages)
        )
        self._drain_deferred_decodes()
        if self._pending_decodes == 0:
            self._restart_animation()

    def _remember_animation(self, index: int, frames: list[tuple[QPixmap, int, int, int]]) -> None:
        """Bound animation retention while preserving a representative loop."""
        if len(frames) > 32:
            frames = [frames[(i * (len(frames) - 1)) // 31] for i in range(32)]
        self._animations = [item for item in self._animations if item[0] != index]
        self._animations.append((index, frames))
        total_pixels = sum(
            pix.width() * pix.height()
            for _tile_index, animation_frames in self._animations
            for pix, _xhot, _yhot, _delay in animation_frames
        )
        while self._animations and total_pixels > 4_000_000:
            _old_index, old_frames = self._animations.pop(0)
            total_pixels -= sum(
                pix.width() * pix.height() for pix, _xhot, _yhot, _delay in old_frames
            )

    def _restart_animation(self) -> None:
        self._anim_timer.stop()
        self._animations = [item for item in self._animations if item[1]]
        has_animation = bool(self._animations)
        self.btn_play.setVisible(has_animation)
        if has_animation and self._playing:
            min_delay = min(frames[0][3] for _index, frames in self._animations)
            self._anim_timer.start(max(40, min_delay))

    def restore_original(self) -> None:
        self._mappings.clear()
        if self._current_theme_path is not None:
            self.load_theme(self._current_theme_path, self._current_size)
        self._feedback.pulse(self.restore_btn, "info")
        self.restoreRequested.emit()

    def _advance_animation(self) -> None:
        if self._suspended or not self._animations:
            self._anim_timer.stop()
            return
        self._frame_idx += 1
        for tile_idx, frames in list(self._animations):
            if not frames or tile_idx >= len(self._tiles):
                continue
            pix, xhot, yhot, _delay = frames[self._frame_idx % len(frames)]
            self._tiles[tile_idx][0].set_cursor_frame(pix, xhot, yhot)
            if tile_idx == self._active_tile_index:
                self.refresh_preview_cursor()


__all__ = [
    "CURSOR_DRAG_MIME",
    "CURSOR_FRIENDLY_NAMES",
    "CURSOR_FRIENDLY_TRANSLATION_KEYS",
    "CheckerboardCanvas",
    "CursorPreviewWidget",
    "ESSENTIAL_CURSOR_NAMES",
    "MAIN_STRIP_ROLES",
]
