"""Theme library list widget and its custom item delegate."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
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


class ThemeItemDelegate(QStyledItemDelegate):
    """56 px two-line list-row renderer.

    Layout: [40x40 cursor thumbnail] [name / source·count + badges].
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

        rect = option.rect.adjusted(4, 2, -4, -2)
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
        cb_rect = self._checkbox_rect(rect)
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

        painter.restore()


class ThemeLibraryList(QListWidget):
    """Library list with one explicit checkbox hit-area and drag-drop import.

    Rows are packs in a flat order.  The checkbox is a separate hit-area
    (see :class:`ThemeItemDelegate`) so a row click selects while only the
    checkbox toggles pool membership.  Dropping OS files imports packs.
    """

    filesDropped = Signal(list)  # list[Path]
    packContextRequested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("libraryList")
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSpacing(2)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._drop_active = False
        self._update_drop_property()

    def _checkbox_item_at(self, pos: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(pos)
        if item is None or item.data(ROLE_MIXED):
            return None
        row_rect = self.visualItemRect(item).adjusted(4, 2, -4, -2)
        cb_rect = ThemeItemDelegate._checkbox_rect(
            self.itemDelegate(), row_rect
        ).adjusted(-4, -4, 4, 4)
        return item if cb_rect.contains(pos) else None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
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
        theme_id = str(row.data(ROLE_ID) or "") if row is not None else ""
        if theme_id:
            self.packContextRequested.emit(theme_id, event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    # --- Drag & drop import ---------------------------------------------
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
        if self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            self._drop_active = True
            self._update_drop_property()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._urls_to_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_active = False
        self._update_drop_property()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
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
