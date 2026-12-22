"""Dialogs: BLZ download guide and missing-cursor log."""

from __future__ import annotations


from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from ...core.i18n import Translator
from ..theme import tokens
from ..theme.icons import icon as svg_icon
from ..theme.icons import pixmap as svg_pixmap
from .widgets import ButtonFeedbackController

# Original channels and direct support. The VSThemes entry is explicitly a
# community/sample link, not a full-version download.
BLZ_KOFI_SHOP_URL = "https://ko-fi.com/blz_404/shop"
VS_THEMES_VIVIAN_URL = "https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html"
BLZ_DOWNLOAD_LINKS: tuple[tuple[str, str], ...] = (
    ("blz_link_x", "https://x.com/BLZ_pixel"),
    ("blz_link_pixiv", "https://www.pixiv.net/users/5180178"),
    ("blz_link_kofi_shop", BLZ_KOFI_SHOP_URL),
    ("blz_link_kofi", "https://ko-fi.com/blz_404"),
    ("blz_link_vsthemes", VS_THEMES_VIVIAN_URL),
)
BLZ_OFFICIAL_LINK_KEYS = frozenset({"blz_link_x", "blz_link_pixiv"})
BLZ_KOFI_LINK_KEYS = frozenset({"blz_link_kofi_shop", "blz_link_kofi"})
BLZ_VSTHEMES_LINK_KEYS = frozenset({"blz_link_vsthemes"})


def _dialog_header(title_text: str, *, icon_name: str, object_name: str) -> QHBoxLayout:
    """Icon tile + title row used at the top of the restyled dialogs."""
    pal = tokens.palette()
    row = QHBoxLayout()
    row.setSpacing(12)
    icon_lbl = QLabel()
    icon_lbl.setFixedSize(36, 36)
    icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon_lbl.setPixmap(svg_pixmap(icon_name, pal.accent, 22))
    row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
    title = QLabel(title_text)
    title.setObjectName(object_name)
    title.setProperty("dialogTitle", True)
    title.setStyleSheet("")  # all dialog titles share the base font
    title.setWordWrap(True)
    font = title.font()
    font.setBold(True)
    title.setFont(font)
    row.addWidget(title, 1)
    return row


class BlzGuideDialog(QDialog):
    """First-run guide: where to download BLZ cursor packs + how to import.

    Shown once on first launch (the owner persists ``blz_guide_seen`` when
    it closes) and re-openable any time from the library / tray.
    """

    def __init__(self, parent=None, i18n=None):
        super().__init__(parent)
        self.i18n = i18n
        self._translation_bindings: list[tuple[object, str]] = []
        self.setWindowTitle(self._tr("blz_guide_title"))
        self.setModal(False)
        self.resize(560, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)

        intro = self._track_translation(QLabel(self._tr("blz_guide_intro")), "blz_guide_intro")
        intro.setWordWrap(True)
        intro.setObjectName("mutedText")
        layout.addWidget(intro)

        ownership_note = self._track_translation(
            QLabel(self._tr("blz_guide_ownership_note")), "blz_guide_ownership_note"
        )
        ownership_note.setObjectName("mutedText")
        ownership_note.setWordWrap(True)
        layout.addWidget(ownership_note)

        def _section(key: str) -> None:
            lbl = self._track_translation(QLabel(self._tr(key)), key)
            lbl.setObjectName("sectionTitle")
            layout.addWidget(lbl)

        def _link_row(name_key: str, url: str) -> None:
            card = QFrame()
            card.setObjectName("card")
            card_lay = QHBoxLayout(card)
            card_lay.setContentsMargins(12, 10, 12, 10)
            card_lay.setSpacing(12)
            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            name_lbl = self._track_translation(QLabel(self._tr(name_key)), name_key)
            name_lbl.setObjectName("cardTitle")
            desc_key = f"{name_key}_desc"
            desc_lbl = self._track_translation(QLabel(self._tr(desc_key)), desc_key)
            desc_lbl.setObjectName("mutedText")
            desc_lbl.setWordWrap(True)
            text_col.addWidget(name_lbl)
            text_col.addWidget(desc_lbl)
            card_lay.addLayout(text_col, 1)
            button_key = "blz_guide_open"
            if name_key == "blz_link_vsthemes":
                button_key = "blz_link_vsthemes_button"
                btn_open = QPushButton(self._tr(button_key))
                btn_open.setObjectName("accentGhostBtn")
            elif name_key in BLZ_KOFI_LINK_KEYS:
                button_key = f"{name_key}_button"
                btn_open = QPushButton(self._tr(button_key))
                btn_open.setObjectName("primaryBtn" if name_key == "blz_link_kofi_shop" else "accentGhostBtn")
            else:
                btn_open = QPushButton(self._tr(button_key))
            btn_open.setProperty("btnSize", "sm")
            self._track_translation(btn_open, button_key)
            btn_open.setToolTip(url)
            btn_open.clicked.connect(lambda _checked=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            card_lay.addWidget(btn_open, 0, Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(card)

        for section, keys in (
            ("blz_section_kofi", BLZ_KOFI_LINK_KEYS),
            ("blz_section_third_party", BLZ_VSTHEMES_LINK_KEYS),
            ("blz_section_official", BLZ_OFFICIAL_LINK_KEYS),
        ):
            _section(section)
            for name_key, url in BLZ_DOWNLOAD_LINKS:
                if name_key in keys:
                    _link_row(name_key, url)

        howto = self._track_translation(QLabel(self._tr("blz_howto")), "blz_howto")
        howto.setObjectName("mutedText")
        howto.setWordWrap(True)
        layout.addWidget(howto)

        btn_close = self._track_translation(
            QPushButton(self._tr("blz_guide_close")), "blz_guide_close"
        )
        btn_close.setObjectName("accentGhostBtn")
        btn_close.clicked.connect(self.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        # Give word-wrapped descriptions enough initial height. With a zero
        # height, Qt can show the guide at minimumSizeHint and clip the text.
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        self.resize(560, self.sizeHint().height())

    def _track_translation(self, widget, key: str):
        self._translation_bindings.append((widget, key))
        return widget

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._tr("blz_guide_title"))
        for widget, key in self._translation_bindings:
            widget.setText(self._tr(key))

    def _tr(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs) if self.i18n is not None else key


class MissingCursorImportDialog(QDialog):
    """A polished missing-cursor warning with an optional technical log."""

    def __init__(
        self,
        parent=None,
        i18n: Translator | None = None,
        pack_name: str = "",
        warnings: list[str] | None = None,
    ):
        super().__init__(parent)
        self.i18n = i18n or Translator("en")
        self.setWindowTitle(self._tr("missing_import_title"))
        self.setModal(True)
        self.setMinimumWidth(560)
        self.resize(560, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(14)

        # One cohesive panel keeps the missing-cursor message as the focus.
        panel = QFrame()
        panel.setObjectName("statePanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 16, 18, 16)
        panel_layout.setSpacing(12)

        header = _dialog_header(
            self._tr("missing_import_title"),
            icon_name="alert",
            object_name="missingTitle",
        )
        panel_layout.addLayout(header)

        summary = QLabel(self._tr("missing_import_summary"))
        summary.setObjectName("stateBody")
        summary.setWordWrap(True)
        panel_layout.addWidget(summary)

        self.details_button = QPushButton(self._tr("missing_import_show_log"))
        self.details_button.setObjectName("linkBtn")
        self.details_button.setCheckable(True)
        self.details_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.details_button.toggled.connect(self._toggle_log)
        panel_layout.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setObjectName("monoEdit")
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(170)
        log_lines = [self._tr("missing_import_log_title"), ""]
        log_lines.extend(f"• {warning}" for warning in (warnings or []))
        self.log_edit.setPlainText("\n".join(log_lines))
        panel_layout.addWidget(self.log_edit)
        self.log_edit.hide()
        layout.addWidget(panel)

        # A single rounded label avoids nested-layout sizing artifacts while
        # keeping the sample-link disclaimer visually separate and explicit.
        badge = self._tr("missing_import_sample_badge")
        self.vivian_link = QLabel(
            f'<b style="color: {tokens.palette().accent_fg};">[{badge}]</b> '
            f'{self._tr("missing_import_trial_note")} '
            f'<a href="{VS_THEMES_VIVIAN_URL}" style="color: {tokens.palette().accent};">'
            f'{self._tr("missing_import_vivian_link")}</a>'
        )
        self.vivian_link.setTextFormat(Qt.TextFormat.RichText)
        self.vivian_link.setOpenExternalLinks(True)
        self.vivian_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.vivian_link.setWordWrap(True)
        self.vivian_link.setObjectName("missingSampleLink")
        self.vivian_link.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.vivian_link.setToolTip(VS_THEMES_VIVIAN_URL)
        layout.addWidget(self.vivian_link)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton(self._tr("blz_guide_close"))
        btn_close.setObjectName("accentGhostBtn")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)
        # Recalculate after hiding the log so the first shown dialog is not clipped.
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        layout.activate()
        self.adjustSize()
        self._fit_sample_link()
        self.adjustSize()

    def _fit_sample_link(self) -> None:
        """Use the wrapped label's actual width instead of its default size hint."""
        width = self.vivian_link.width()
        if width <= 0:
            return
        height = self.vivian_link.heightForWidth(width)
        if height > 0:
            self.vivian_link.setFixedHeight(max(44, height))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.layout().activate()
        self._fit_sample_link()
        self.adjustSize()

    def _tr(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs)

    def _toggle_log(self, visible: bool) -> None:
        self.log_edit.setVisible(visible)
        self.details_button.setText(
            self._tr("missing_import_hide_log" if visible else "missing_import_show_log")
        )
        self.adjustSize()
        self._fit_sample_link()
        self.adjustSize()


__all__ = [
    "BLZ_DOWNLOAD_LINKS",
    "BLZ_KOFI_LINK_KEYS",
    "BLZ_KOFI_SHOP_URL",
    "BLZ_OFFICIAL_LINK_KEYS",
    "BLZ_VSTHEMES_LINK_KEYS",
    "BlzGuideDialog",
    "MissingCursorImportDialog",
    "VS_THEMES_VIVIAN_URL",
    "svg_icon",
]
