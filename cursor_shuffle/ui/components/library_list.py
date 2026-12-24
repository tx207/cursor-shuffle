"""Theme library list widget and its custom item delegate.

The list holds pack rows and folder headers in one flat sequence; the tree
of folders lives in settings (``pack_folders``, see ``cursor_engines``).  The
window decides which rows are hidden (collapsed folders, search); this module
only paints them, and reports clicks and drops as signals.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from ..theme import tokens
from ..theme.icons import pixmap as svg_pixmap
# Item data roles (kept identical to the historical layout — tests read these).
ROLE_ID = Qt.ItemDataRole.UserRole
ROLE_USER = Qt.ItemDataRole.UserRole + 1
ROLE_COUNT = Qt.ItemDataRole.UserRole + 2
ROLE_ACTIVE = Qt.ItemDataRole.UserRole + 3
ROLE_PATH = Qt.ItemDataRole.UserRole + 4
ROLE_MIXED = Qt.ItemDataRole.UserRole + 5
ROLE_MISSING_ROLES = Qt.ItemDataRole.UserRole + 6
ROLE_MIXED_TAG = Qt.ItemDataRole.UserRole + 7
ROLE_MISSING_TAG = Qt.ItemDataRole.UserRole + 8
ROLE_VIRTUAL = Qt.ItemDataRole.UserRole + 9
ROLE_GENERATED = Qt.ItemDataRole.UserRole + 10
ROLE_SUBTITLE = Qt.ItemDataRole.UserRole + 11
ROLE_ACTIVE_TAG = Qt.ItemDataRole.UserRole + 12
ROLE_POOL_TAG = Qt.ItemDataRole.UserRole + 13
ROLE_ANIMATED = Qt.ItemDataRole.UserRole + 14
ROLE_THUMB = Qt.ItemDataRole.UserRole + 15
# Pack folders: a row is a pack (ROLE_ID set) or a folder header (ROLE_FOLDER).
ROLE_NODE_ID = Qt.ItemDataRole.UserRole + 16  # tree node id: pack id or folder id
ROLE_FOLDER = Qt.ItemDataRole.UserRole + 17
ROLE_DEPTH = Qt.ItemDataRole.UserRole + 18
ROLE_FOLDER_COLLAPSED = Qt.ItemDataRole.UserRole + 19
ROLE_FOLDER_COUNT = Qt.ItemDataRole.UserRole + 20
ROLE_UNDER_COLLAPSED = Qt.ItemDataRole.UserRole + 21

PACK_MIME = "application/x-cursor-shuffle-pack"
INDENT = 16  # px per folder level


def row_indent(index) -> int:
    return int(index.data(ROLE_DEPTH) or 0) * INDENT


class ThemeItemDelegate(QStyledItemDelegate):
    """56 px two-line list-row renderer.

    Layout: [40x40 cursor thumbnail] [name / source·count + badges].
    Folder headers: [chevron] [folder icon] [name] ....... [pack count].
    """

    ROW_HEIGHT = tokens.LIST_ITEM_HEIGHT
    CHECKBOX_SIZE = 18
    CHECKBOX_LEFT = 12
    THUMB_SIZE = 40

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        # No width of its own: the list stretches rows to its viewport.  The
        # natural text width made one long pack name widen every row, which
        # added a horizontal scrollbar and pushed the badges out of view.
        return QSize(0, self.ROW_HEIGHT)

    def _checkbox_rect(self, row_rect: QRect) -> QRect:
        return QRect(
            row_rect.left() + self.CHECKBOX_LEFT,
            row_rect.center().y() - (self.CHECKBOX_SIZE // 2),
            self.CHECKBOX_SIZE,
            self.CHECKBOX_SIZE,
        )

    @staticmethod
    def _badge_specs(index, pal: tokens.Palette, is_active: bool, is_checked: bool):
        badges: list[tuple[str, tuple[str, str, str]]] = []
        mixed_tag = str(index.data(ROLE_MIXED_TAG) or "")
        missing_tag = str(index.data(ROLE_MISSING_TAG) or "")
        active_tag = str(index.data(ROLE_ACTIVE_TAG) or "ACTIVE")
        pool_tag = str(index.data(ROLE_POOL_TAG) or "Pool")
        anim_tag = str(index.data(ROLE_ANIMATED) or "")
        if mixed_tag:
            badges.append((mixed_tag, (pal.badge_mixed_bg, pal.badge_mixed_border, pal.badge_mixed_fg)))
        if missing_tag:
            badges.append((missing_tag, (pal.badge_missing_bg, pal.badge_missing_border, pal.badge_missing_fg)))
        if anim_tag:
            badges.append((anim_tag, (pal.badge_anim_bg, pal.badge_anim_border, pal.badge_anim_fg)))
        if is_active:
            badges.append((active_tag, (pal.badge_active_bg, pal.badge_active_border, pal.badge_active_fg)))
        elif is_checked:
            badges.append((pool_tag, (pal.badge_pool_bg, pal.badge_pool_border, pal.badge_pool_fg)))
        return badges

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        pal = tokens.palette()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if index.data(ROLE_FOLDER):
            self._paint_folder(painter, option, index, pal)
        else:
            self._paint_pack(painter, option, index, pal)
        self._paint_drop_hint(painter, option, index, pal)
        painter.restore()

    def _paint_folder(self, painter: QPainter, option: QStyleOptionViewItem, index, pal) -> None:
        rect = option.rect.adjusted(4, 2, -4, -2)
        indent = row_indent(index)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if is_hover:
            painter.setBrush(QColor(pal.bg_hover))
            painter.setPen(QPen(QColor(pal.border), 1))
            painter.drawRoundedRect(rect, 8, 8)

        center_y = rect.center().y()
        left = rect.left() + 10 + indent
        collapsed = bool(index.data(ROLE_FOLDER_COLLAPSED))
        chevron = svg_pixmap("chevron-right" if collapsed else "chevron-down", pal.text_secondary, 14)
        painter.drawPixmap(QRect(left, center_y - 7, 14, 14), chevron)
        folder_icon = svg_pixmap("folder", pal.text_secondary, 16)
        painter.drawPixmap(QRect(left + 20, center_y - 8, 16, 16), folder_icon)

        count_text = str(int(index.data(ROLE_FOLDER_COUNT) or 0))
        count_font = QFont(option.font)
        count_font.setPointSize(9)
        painter.setFont(count_font)
        count_w = QFontMetrics(count_font).horizontalAdvance(count_text) + 14
        count_rect = QRect(rect.right() - 10 - count_w, center_y - 9, count_w, 18)
        painter.setBrush(QColor(pal.bg_well))
        painter.setPen(QPen(QColor(pal.border), 1))
        painter.drawRoundedRect(count_rect, 9, 9)
        painter.setPen(QColor(pal.text_secondary))
        painter.drawText(count_rect, Qt.AlignmentFlag.AlignCenter, count_text)

        name_font = QFont(option.font)
        name_font.setPointSize(10)
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(pal.text))
        name_left = left + 42
        name_width = max(20, count_rect.left() - 8 - name_left)
        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        elided = QFontMetrics(name_font).elidedText(name, Qt.TextElideMode.ElideRight, name_width)
        painter.drawText(QRect(name_left, rect.top(), name_width, rect.height()),
                         Qt.AlignmentFlag.AlignVCenter, elided)

    def _paint_pack(self, painter: QPainter, option: QStyleOptionViewItem, index, pal) -> None:
        rect = option.rect.adjusted(4 + row_indent(index), 2, -4, -2)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        is_mixed = bool(index.data(ROLE_MIXED))
        is_active = bool(index.data(ROLE_ACTIVE))

        if is_selected:
            painter.setBrush(QColor(pal.bg_selected))
            painter.setPen(QPen(QColor(pal.accent_border), 1))
            painter.drawRoundedRect(rect, 8, 8)
        elif is_hover:
            painter.setBrush(QColor(pal.bg_hover))
            painter.setPen(QPen(QColor(pal.border), 1))
            painter.drawRoundedRect(rect, 8, 8)

        # The checkbox geometry is needed before the tick is drawn.
        cb_rect = self._checkbox_rect(rect)
        is_checked = False
        if not is_mixed:
            check_state = index.data(Qt.ItemDataRole.CheckStateRole)
            is_checked = check_state == Qt.CheckState.Checked.value
            if is_checked:
                painter.setBrush(QColor(pal.accent))
                painter.setPen(QPen(QColor(pal.accent), 1))
            else:
                painter.setBrush(QColor(pal.bg_input))
                painter.setPen(QPen(QColor(pal.border_strong), 1))
            painter.drawRoundedRect(cb_rect, 4, 4)
            if is_checked:
                painter.setPen(QPen(QColor(pal.text_on_accent), 2,
                                    Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(cb_rect.left() + 4, cb_rect.center().y(),
                                 cb_rect.left() + 7, cb_rect.bottom() - 4)
                painter.drawLine(cb_rect.left() + 7, cb_rect.bottom() - 4,
                                 cb_rect.right() - 4, cb_rect.top() + 4)

        # Dual-cursor thumbnail: cached 40 px 'default' cursor plus a smaller
        # pointer accent so the row reads as a cursor pack at a glance.
        thumb_x = cb_rect.right() + 10 if not is_mixed else rect.left() + 12
        thumb_y = rect.center().y() - (self.THUMB_SIZE // 2)
        thumb_rect = QRect(thumb_x, thumb_y, self.THUMB_SIZE, self.THUMB_SIZE)
        painter.setBrush(QColor(pal.bg_well))
        painter.setPen(QPen(QColor(pal.border), 1))
        painter.drawRoundedRect(thumb_rect, 8, 8)
        icon: QIcon | None = index.data(Qt.ItemDataRole.DecorationRole)
        if not isinstance(icon, QIcon) or icon.isNull():
            icon = index.data(ROLE_THUMB)
        if isinstance(icon, QIcon) and not icon.isNull():
            inner = thumb_rect.adjusted(3, 3, -3, -3)
            icon.paint(painter, inner, Qt.AlignmentFlag.AlignCenter)

        badges = self._badge_specs(index, pal, is_active, is_checked)
        badge_space = 0
        badge_font = QFont(option.font)
        badge_font.setPointSize(7)
        badge_font.setBold(True)
        badge_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 104)
        fm_b = QFontMetrics(badge_font)
        badge_height = 18
        badge_gap = 4
        widths = [fm_b.horizontalAdvance(text) + 12 for text, _colors in badges]
        total_width = sum(widths) + badge_gap * max(0, len(badges) - 1)
        if badges:
            badge_space = total_width + 16
            bx = rect.right() - 10 - total_width
            by = rect.top() + 29
            painter.setFont(badge_font)
            for (badge_text, (bg, border, fg)), bw in zip(badges, widths):
                badge_rect = QRect(bx, by, bw, badge_height)
                painter.setBrush(QColor(bg))
                painter.setPen(QPen(QColor(border), 1))
                painter.drawRoundedRect(badge_rect, 6, 6)
                painter.setPen(QColor(fg))
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
                bx += bw + badge_gap

        # Badges share the subtitle line, so the name keeps the full row width.
        text_left = thumb_rect.right() + 12
        title_width = max(40, rect.right() - 10 - text_left)
        text_width = max(40, rect.right() - max(10, badge_space) - text_left)

        title_text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        is_user = bool(index.data(ROLE_USER))
        count = int(index.data(ROLE_COUNT) or 0)
        sub_text = str(index.data(ROLE_SUBTITLE) or "")
        if not sub_text:
            source_label = "Mixed" if is_mixed else ("User" if is_user else "System")
            sub_text = f"{source_label}  ·  {count} cursors"

        title_font = QFont(option.font)
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(pal.text))
        elided_title = QFontMetrics(title_font).elidedText(
            title_text, Qt.TextElideMode.ElideRight, title_width
        )
        painter.drawText(
            QRect(text_left, rect.top() + 8, title_width, 20),
            Qt.AlignmentFlag.AlignVCenter,
            elided_title,
        )

        sub_font = QFont(option.font)
        sub_font.setPointSize(9)
        painter.setFont(sub_font)
        painter.setPen(QColor(pal.text_secondary))
        elided_sub = QFontMetrics(sub_font).elidedText(
            sub_text, Qt.TextElideMode.ElideRight, text_width
        )
        painter.drawText(
            QRect(text_left, rect.top() + 29, text_width, 18),
            Qt.AlignmentFlag.AlignVCenter,
            elided_sub,
        )

        if is_mixed:
            # The Mixed entry is pinned above the normal library; a hairline
            # divider separates the sections without adding another label.
            divider_y = option.rect.bottom() - 1
            painter.setPen(QPen(QColor(pal.divider), 1))
            painter.drawLine(option.rect.left() + 12, divider_y, option.rect.right() - 12, divider_y)

    def _paint_drop_hint(self, painter: QPainter, option: QStyleOptionViewItem, index, pal) -> None:
        """Show where a dragged pack would land: a line before/after, or a box."""
        view = self.parent()
        node, mode = getattr(view, "drop_hint", ("", ""))
        if not mode or not node or str(index.data(ROLE_NODE_ID) or "") != node:
            return
        rect = option.rect
        painter.setPen(QPen(QColor(pal.accent), 2))
        if mode == "into":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(5, 3, -5, -3), 8, 8)
        elif mode == "before":
            painter.drawLine(rect.left() + 10 + row_indent(index), rect.top(), rect.right() - 10, rect.top())
        elif mode == "after":
            painter.drawLine(rect.left() + 10 + row_indent(index), rect.bottom(), rect.right() - 10, rect.bottom())


class ThemeLibraryList(QListWidget):
    """Library list: pack rows and folder headers, with drag-drop and menus.

    Dropping OS files imports packs (``filesDropped``).  Dragging a pack row
    onto a folder moves it in, onto another row places it before or after
    that row (``packDropped``).  A plain click on a folder header toggles it
    (``folderToggled``); the checkbox hit-area of pack rows is unchanged.
    """

    filesDropped = Signal(list)  # list[Path]
    packContextRequested = Signal(str, object)
    folderContextRequested = Signal(str, object)
    emptyContextRequested = Signal(object)
    folderToggled = Signal(str)
    packDropped = Signal(str, str, str)  # pack id, "into" | "before" | "after", target node id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("libraryList")
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSpacing(2)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._drop_active = False
        self.drop_hint: tuple[str, str] = ("", "")  # (node id, mode) while dragging packs
        self._update_drop_property()

    @staticmethod
    def _row_rect(item: QListWidgetItem, rect: QRect) -> QRect:
        return rect.adjusted(4 + int(item.data(ROLE_DEPTH) or 0) * INDENT, 2, -4, -2)

    def _checkbox_item_at(self, pos: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(pos)
        if item is None or item.data(ROLE_MIXED) or item.data(ROLE_FOLDER):
            return None
        row_rect = self._row_rect(item, self.visualItemRect(item))
        cb_rect = ThemeItemDelegate._checkbox_rect(
            self.itemDelegate(), row_rect
        ).adjusted(-4, -4, 4, 4)
        return item if cb_rect.contains(pos) else None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.position().toPoint())
            if item is not None and item.data(ROLE_FOLDER):
                # A folder header is a toggle, not a selection: it never
                # changes which pack the details panel shows.
                event.accept()
                self.folderToggled.emit(str(item.data(ROLE_NODE_ID) or ""))
                return
            item = self._checkbox_item_at(event.position().toPoint())
            if item is not None:
                # Keep the row stationary while the checkbox is pressed.  If
                # selection scrolls a partially visible row into view here,
                # the release event no longer lands on the same checkbox.
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            item = self._checkbox_item_at(event.position().toPoint())
            if item is not None:
                checked = (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                item.setCheckState(checked)
                # Do not move the selection here: toggling the pool tick is
                # not a selection change, and selecting would reload the
                # preview for every unmark.
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        row = self.itemAt(event.pos())
        if row is None:
            self.emptyContextRequested.emit(event.globalPos())
            event.accept()
            return
        if row.data(ROLE_FOLDER):
            self.folderContextRequested.emit(str(row.data(ROLE_NODE_ID) or ""), event.globalPos())
            event.accept()
            return
        theme_id = str(row.data(ROLE_ID) or "")
        if theme_id:
            self.packContextRequested.emit(theme_id, event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    # --- Pack drag (inside the list) ------------------------------------
    def startDrag(self, supported_actions) -> None:
        item = self.currentItem()
        if item is None or item.data(ROLE_FOLDER) or item.data(ROLE_MIXED) or not item.data(ROLE_ID):
            return
        mime = QMimeData()
        mime.setData(PACK_MIME, str(item.data(ROLE_ID)).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        rect = self.visualItemRect(item)
        drag.setPixmap(self.viewport().grab(rect))
        drag.setHotSpot(QPoint(16, rect.height() // 2))
        drag.exec(Qt.DropAction.MoveAction)
        self._set_drop_hint(("", ""))

    def _drop_target(self, pos: QPoint) -> tuple[str, str]:
        """Where a pack dropped at ``pos`` goes: (target node id, mode)."""
        item = self.itemAt(pos)
        if item is None or item.data(ROLE_MIXED):
            return "", "into"  # empty space or the pinned Mixed row: top level, at the end
        rect = self.visualItemRect(item)
        node = str(item.data(ROLE_NODE_ID) or "")
        y, top, height = pos.y(), rect.top(), rect.height()
        if item.data(ROLE_FOLDER):
            if y < top + height * 0.25:
                return node, "before"
            if y > top + height * 0.75:
                return node, "after"
            return node, "into"
        return node, ("before" if y < top + height / 2 else "after")

    def _set_drop_hint(self, hint: tuple[str, str]) -> None:
        if hint != self.drop_hint:
            self.drop_hint = hint
            self.viewport().update()

    # --- Drag & drop --------------------------------------------------------
    @staticmethod
    def _urls_to_paths(mime) -> list[Path]:
        if mime is None or not mime.hasUrls():
            return []
        paths: list[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    paths.append(Path(local))
        return paths

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(PACK_MIME):
            event.acceptProposedAction()
            return
        if self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            self._drop_active = True
            self._update_drop_property()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(PACK_MIME):
            self._set_drop_hint(self._drop_target(event.position().toPoint()))
            event.acceptProposedAction()
            return
        if self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_active = False
        self._set_drop_hint(("", ""))
        self._update_drop_property()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._drop_active = False
        self._update_drop_property()
        mime = event.mimeData()
        if mime.hasFormat(PACK_MIME):
            pack_id = bytes(mime.data(PACK_MIME)).decode("utf-8")
            node, mode = self._drop_target(event.position().toPoint())
            self._set_drop_hint(("", ""))
            event.acceptProposedAction()
            if pack_id:
                self.packDropped.emit(pack_id, mode, node)
            return
        paths = self._urls_to_paths(mime)
        self._set_drop_hint(("", ""))
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.filesDropped.emit(paths)

    def _update_drop_property(self) -> None:
        self.setProperty("dropActive", "true" if self._drop_active else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.viewport().update()
