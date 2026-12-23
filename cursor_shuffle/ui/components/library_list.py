"""Theme library list widget and its custom item delegate."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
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
# Folder rows (FolderTree-backed grouping of packs).  Folder rows carry no
# ROLE_ID, so existing theme-id loops simply skip them.
ROLE_KIND = Qt.ItemDataRole.UserRole + 16  # "pack" | "folder"
ROLE_FOLDER_ID = Qt.ItemDataRole.UserRole + 17  # a folder row's own id
ROLE_DEPTH = Qt.ItemDataRole.UserRole + 18
ROLE_COLLAPSED = Qt.ItemDataRole.UserRole + 19
ROLE_PARENT_FOLDER = Qt.ItemDataRole.UserRole + 20
ROLE_UNDER_COLLAPSED = Qt.ItemDataRole.UserRole + 21

# Mime type for dragging a pack/folder row inside the library list.
PACK_DRAG_MIME = "application/x-cursor-shuffle-pack"
FOLDER_ROW_HEIGHT = 38
DEPTH_INDENT = 18


class ThemeItemDelegate(QStyledItemDelegate):
    """56 px two-line list-row renderer.

    Layout: [pool checkbox] [40x40 cursor thumbnail] [name / source·count + badges].
    The checkbox is a separate hit-area (see :class:`ThemeLibraryList`) so a
    row click selects while only the checkbox toggles pool membership.
    """

    ROW_HEIGHT = tokens.LIST_ITEM_HEIGHT
    CHECKBOX_SIZE = 18
    CHECKBOX_LEFT = 12
    THUMB_SIZE = 40

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        # No width of its own: the list stretches rows to its viewport.  The
        # natural text width made one long pack name widen every row, which
        # added a horizontal scrollbar and pushed the badges out of view.
        height = FOLDER_ROW_HEIGHT if str(index.data(ROLE_KIND) or "") == "folder" else self.ROW_HEIGHT
        return QSize(0, height)

    def _checkbox_rect(self, row_rect: QRect, depth: int = 0) -> QRect:
        return QRect(
            row_rect.left() + self.CHECKBOX_LEFT + depth * DEPTH_INDENT,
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

    def _paint_folder_row(self, painter, option, index, rect: QRect, is_hover: bool) -> None:
        """A collapsible folder heading: chevron, folder glyph, name, count."""
        pal = tokens.palette()
        depth = int(index.data(ROLE_DEPTH) or 0)
        folder_id = str(index.data(ROLE_FOLDER_ID) or "")
        list_widget = self.parent()
        drop_into = bool(
            list_widget is not None
            and list_widget.property("dropTargetId") == folder_id
            and list_widget.property("dropInto") == "true"
        )
        if drop_into:
            painter.setBrush(QColor(pal.bg_selected))
            painter.setPen(QPen(QColor(pal.accent), 2))
            painter.drawRoundedRect(rect, 8, 8)
        elif is_hover:
            painter.setBrush(QColor(pal.bg_hover))
            painter.setPen(QPen(QColor(pal.border), 1))
            painter.drawRoundedRect(rect, 8, 8)

        left = rect.left() + 12 + depth * DEPTH_INDENT
        chevron_name = "chevron-right" if bool(index.data(ROLE_COLLAPSED)) else "chevron-down"
        chevron_pix = svg_pixmap(chevron_name, pal.text_secondary, 12)
        chevron_rect = QRect(left + 2, rect.center().y() - 6, 12, 12)
        painter.drawPixmap(chevron_rect, chevron_pix)

        icon: QIcon | None = index.data(Qt.ItemDataRole.DecorationRole)
        icon_rect = QRect(left + 18, rect.center().y() - 9, 18, 18)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, icon_rect, Qt.AlignmentFlag.AlignCenter)
        else:
            # Fallback folder glyph so a folder row is never a blank strip.
            painter.setBrush(QColor(pal.accent_soft))
            painter.setPen(QPen(QColor(pal.accent_border), 1))
            painter.drawRoundedRect(icon_rect, 3, 3)

        text_left = icon_rect.right() + 8
        count_text = str(index.data(ROLE_SUBTITLE) or "")
        count_width = 0
        sub_font = QFont(option.font)
        sub_font.setPointSize(9)
        if count_text:
            count_width = QFontMetrics(sub_font).horizontalAdvance(count_text) + 8
        title_font = QFont(option.font)
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(pal.text))
        title_text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        elided = QFontMetrics(title_font).elidedText(
            title_text, Qt.TextElideMode.ElideRight,
            max(40, rect.right() - count_width - text_left - 6),
        )
        painter.drawText(
            QRect(text_left, rect.top(), max(40, rect.right() - count_width - text_left - 6), rect.height()),
            Qt.AlignmentFlag.AlignVCenter, elided,
        )
        if count_text:
            painter.setFont(sub_font)
            painter.setPen(QColor(pal.text_muted))
            painter.drawText(
                QRect(rect.right() - count_width - 6, rect.top(), count_width, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, count_text,
            )

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        pal = tokens.palette()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = option.rect.adjusted(4, 2, -4, -2)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        is_mixed = bool(index.data(ROLE_MIXED))
        is_active = bool(index.data(ROLE_ACTIVE))

        if str(index.data(ROLE_KIND) or "") == "folder":
            self._paint_folder_row(painter, option, index, rect, is_hover)
            painter.restore()
            return

        if is_selected:
            painter.setBrush(QColor(pal.bg_selected))
            painter.setPen(QPen(QColor(pal.accent_border), 1))
            painter.drawRoundedRect(rect, 8, 8)
        elif is_hover:
            painter.setBrush(QColor(pal.bg_hover))
            painter.setPen(QPen(QColor(pal.border), 1))
            painter.drawRoundedRect(rect, 8, 8)

        depth = int(index.data(ROLE_DEPTH) or 0)
        cb_rect = self._checkbox_rect(rect, depth)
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

        # Internal drag & drop insertion line for the row being dragged over.
        list_widget = self.parent()
        if (
            list_widget is not None
            and list_widget.property("dropTargetId") == str(index.data(ROLE_ID) or "")
            and str(index.data(ROLE_ID) or "")
        ):
            line_y = rect.bottom() if list_widget.property("dropAfter") == "true" else rect.top()
            painter.setPen(QPen(QColor(pal.accent), 2))
            painter.drawLine(rect.left() + 8, line_y, rect.right() - 8, line_y)

        painter.restore()


class ThemeLibraryList(QListWidget):
    """Library list with one explicit checkbox hit-area and drag-drop import.

    Rows are packs grouped into collapsible folders (see
    :mod:`cursor_shuffle.core.folder_tree`): folder heading rows are not
    selectable, dragging a pack/folder row reorders/regroups it (reported
    via :signal:`nodeDropRequested`), and dropping OS files still imports.
    """

    filesDropped = Signal(list)  # list[Path]
    folderToggleRequested = Signal(str)
    # (dragged id, target id, after target, into target folder)
    nodeDropRequested = Signal(str, str, bool, bool)
    folderContextRequested = Signal(str, object)
    packContextRequested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("libraryList")
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        # Folder headings are shorter than pack rows.
        self.setUniformItemSizes(False)
        self.setMouseTracking(True)
        self.setSpacing(2)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._drop_active = False
        self._press_pending: dict | None = None
        self._update_drop_property()
        self._clear_drop_indicator()

    # --- row kind helpers ---------------------------------------------------

    @staticmethod
    def _row_kind(item: QListWidgetItem | None) -> str:
        if item is None:
            return ""
        return str(item.data(ROLE_KIND) or "pack")

    @staticmethod
    def _row_node_id(item: QListWidgetItem | None) -> str:
        if item is None:
            return ""
        if str(item.data(ROLE_KIND) or "") == "folder":
            return str(item.data(ROLE_FOLDER_ID) or "")
        return str(item.data(ROLE_ID) or "")

    def _checkbox_item_at(self, pos: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(pos)
        if item is None or item.data(ROLE_MIXED) or self._row_kind(item) == "folder":
            return None
        row_rect = self.visualItemRect(item).adjusted(4, 2, -4, -2)
        depth = int(item.data(ROLE_DEPTH) or 0)
        cb_rect = ThemeItemDelegate._checkbox_rect(
            self.itemDelegate(), row_rect, depth
        ).adjusted(-4, -4, 4, 4)
        return item if cb_rect.contains(pos) else None

    # --- mouse: checkbox, folder click, internal drag -------------------------

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            item = self._checkbox_item_at(pos)
            if item is not None:
                # Keep the row stationary while the checkbox is pressed.  If
                # selection scrolls a partially visible row into view here,
                # the release event no longer lands on the same checkbox.
                event.accept()
                return
            row = self.itemAt(pos)
            if row is not None and self._row_node_id(row):
                global_pos = (
                    event.globalPosition().toPoint()
                    if hasattr(event, "globalPosition")
                    else self.mapToGlobal(pos)
                )
                self._press_pending = {
                    "kind": self._row_kind(row),
                    "id": self._row_node_id(row),
                    "pos": global_pos,
                    "item": row,
                }
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pending = self._press_pending
        if pending is not None and event.buttons() & Qt.MouseButton.LeftButton:
            global_pos = (
                event.globalPosition().toPoint()
                if hasattr(event, "globalPosition")
                else pending["pos"]
            )
            if (global_pos - pending["pos"]).manhattanLength() > QApplication.startDragDistance():
                self._start_row_drag(pending)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def _start_row_drag(self, pending: dict) -> None:
        mime = QMimeData()
        mime.setData(
            PACK_DRAG_MIME,
            json.dumps({"kind": pending["kind"], "id": pending["id"]}).encode("utf-8"),
        )
        mime.setText(pending["id"])
        drag = QDrag(self.viewport())
        drag.setMimeData(mime)
        item = pending.get("item")
        icon = item.icon() if item is not None else QIcon()
        if icon is not None and not icon.isNull():
            pixmap = icon.pixmap(QSize(36, 36))
            if not pixmap.isNull():
                drag.setPixmap(pixmap)
        self._press_pending = None
        drag.exec(Qt.DropAction.MoveAction)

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
                self.setCurrentItem(item)
                event.accept()
                self._press_pending = None
                return
            pending, self._press_pending = self._press_pending, None
            if pending is not None and pending["kind"] == "folder":
                row = self.itemAt(event.position().toPoint())
                if row is not None and self._row_node_id(row) == pending["id"]:
                    self.folderToggleRequested.emit(pending["id"])
                    event.accept()
                    return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        row = self.itemAt(event.pos())
        node_id = self._row_node_id(row)
        if node_id:
            global_pos = event.globalPos()
            if self._row_kind(row) == "folder":
                self.folderContextRequested.emit(node_id, global_pos)
            else:
                self.packContextRequested.emit(node_id, global_pos)
            event.accept()
            return
        super().contextMenuEvent(event)

    # --- Drag & drop import ---------------------------------------------
    @staticmethod
    def _urls_to_paths(mime: QMimeData) -> list[Path]:
        if not mime.hasUrls():
            return []
        paths: list[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    paths.append(Path(local))
        return paths

    @staticmethod
    def _parse_pack_mime(mime: QMimeData) -> tuple[str, str] | None:
        if mime is None or not mime.hasFormat(PACK_DRAG_MIME):
            return None
        try:
            payload = json.loads(bytes(mime.data(PACK_DRAG_MIME)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        kind, node_id = str(payload.get("kind") or ""), str(payload.get("id") or "")
        return (kind, node_id) if kind in ("pack", "folder") and node_id else None

    def _drop_target(self, pos: QPoint) -> tuple[str, bool, bool]:
        """``(target id, after target, into folder)`` for a drop at ``pos``."""
        item = self.itemAt(pos)
        if item is None:
            return ("", False, False)
        if self._row_kind(item) == "folder":
            return (self._row_node_id(item), False, True)
        rect = self.visualItemRect(item)
        return (self._row_node_id(item), pos.y() > rect.center().y(), False)

    def _set_drop_indicator(self, target_id: str, after: bool, into: bool) -> None:
        self.setProperty("dropTargetId", target_id)
        self.setProperty("dropAfter", "true" if after else "false")
        self.setProperty("dropInto", "true" if into else "false")
        self.viewport().update()

    def _clear_drop_indicator(self) -> None:
        self._set_drop_indicator("", False, False)

    def dragEnterEvent(self, event) -> None:
        if self._parse_pack_mime(event.mimeData()) is not None:
            event.acceptProposedAction()
            return
        if event.mimeData().hasUrls() and self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            self._drop_active = True
            self._update_drop_property()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._parse_pack_mime(event.mimeData()) is not None:
            position = event.position().toPoint() if hasattr(event, "position") else QPoint()
            self._set_drop_indicator(*self._drop_target(position))
            event.acceptProposedAction()
            return
        if event.mimeData().hasUrls() and self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_active = False
        self._clear_drop_indicator()
        self._update_drop_property()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        parsed = self._parse_pack_mime(event.mimeData())
        if parsed is not None:
            self._drop_active = False
            self._update_drop_property()
            position = event.position().toPoint() if hasattr(event, "position") else QPoint()
            target_id, after, into = self._drop_target(position)
            self._clear_drop_indicator()
            event.acceptProposedAction()
            if target_id:
                self.nodeDropRequested.emit(parsed[1], target_id, after, into)
            return
        self._drop_active = False
        self._update_drop_property()
        paths = self._urls_to_paths(event.mimeData())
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
