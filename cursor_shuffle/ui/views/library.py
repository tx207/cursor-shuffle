"""Library view: theme list sidebar + preview / size / sticky action bar."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..theme import tokens
from ..theme.icons import icon as svg_icon
from ..theme.icons import pixmap as svg_pixmap
from ..components.library_list import ThemeItemDelegate, ThemeLibraryList
from ..components.preview import CursorPreviewWidget
from ..state import LIBRARY_EMPTY, LIBRARY_NO_RESULTS
from ..theme.tokens import (
    ACTION_BAR_HEIGHT,
    SIDEBAR_BOTTOM_BAR_HEIGHT,
    SIDEBAR_COMPACT_WIDTH,
    SIDEBAR_DEFAULT_WIDTH,
    SIDEBAR_MAX_WIDTH,
    SIDEBAR_MIN_WIDTH,
    THUMBNAIL_SIZE,
)
from ..components.widgets import (
    ElidedLabel,
    ReflowRow,
    SettingsComboBox,
    make_card,
    make_icon_button,
    make_info_btn,
    make_pill,
    make_state_panel,
    refresh_button_icon,
    refresh_state_panel,
)


class LibraryView:
    """Builds and updates the Library page; delegates behaviour to the window."""

    def __init__(self, window, page: QWidget, layout: QHBoxLayout):
        self._window = window
        self.page = page
        self._layout = layout
        self._preview_collapsed = bool(window.settings.get("preview_collapsed", False))
        self._sidebar_compact = False
        self._build_sidebar()
        self._build_workspace()

    # --- Sidebar ----------------------------------------------------------
    def _build_sidebar(self) -> None:
        window = self._window
        sidebar = QFrame()
        sidebar.setObjectName("sidebarPanel")
        sidebar.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        sidebar.setMaximumWidth(SIDEBAR_MAX_WIDTH)
        sidebar.setFixedWidth(SIDEBAR_DEFAULT_WIDTH)
        self.sidebar = sidebar

        left = QVBoxLayout(sidebar)
        left.setContentsMargins(18, 18, 18, 14)
        left.setSpacing(12)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(6)
        self.heading_lbl = window._translated_section_title("theme_library")
        heading_row.addWidget(self.heading_lbl, 1)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("subtleText")
        heading_row.addWidget(self.count_lbl)
        # Group packs into folders, like a file manager (FolderTree engine).
        self.btn_new_folder = make_icon_button("folder", window.tr_key("folder_new"), size=28)
        window._bind_translation(self.btn_new_folder, "folder_new", setter="setToolTip")
        self.btn_new_folder.setObjectName("iconBtn")
        self.btn_new_folder.setFixedSize(28, 28)
        self.btn_new_folder.clicked.connect(window._prompt_new_pack_folder)
        heading_row.addWidget(self.btn_new_folder)
        left.addLayout(heading_row)

        # Search field with inline leading search glyph.
        search_wrap = QFrame()
        search_wrap.setObjectName("searchWrap")
        search_row = QHBoxLayout(search_wrap)
        search_row.setContentsMargins(8, 0, 4, 0)
        search_row.setSpacing(4)
        self._search_icon = QLabel()
        self._search_icon.setObjectName("searchIcon")
        self._search_icon.setFixedSize(18, 18)
        self._search_icon.setPixmap(svg_pixmap("search", tokens.palette().text_muted, 14))
        search_row.addWidget(self._search_icon)
        window.search = QLineEdit()
        window.search.setObjectName("searchInput")
        window.search.setPlaceholderText(window.tr_key("search_placeholder"))
        window._bind_translation(window.search, "search_placeholder", setter="setPlaceholderText")
        window.search.setClearButtonEnabled(True)
        window.search.setFrame(False)
        window.search.textChanged.connect(window.filter_themes)
        search_row.addWidget(window.search, 1)
        left.addWidget(search_wrap)

        window.source_filter = SettingsComboBox()
        window.source_filter.setObjectName("filterCombo")
        filter_keys = ("filter_all", "filter_user", "filter_system", "filter_pool")
        window.source_filter.addItems([window.tr_key(key) for key in filter_keys])
        for index, key in enumerate(filter_keys):
            window._bind_combo_item_translation(window.source_filter, index, key)
        window.source_filter.currentIndexChanged.connect(
            lambda _: window.filter_themes(window.search.text())
        )
        left.addWidget(window.source_filter)

        window.list = ThemeLibraryList()
        window.list.setItemDelegate(ThemeItemDelegate(window.list))
        window.list.setIconSize(QSize(THUMBNAIL_SIZE, THUMBNAIL_SIZE))
        window.list.setSpacing(2)
        window.list.currentItemChanged.connect(window._on_library_selection_changed)
        window.list.itemClicked.connect(window._sync_selected_shuffle_mode)
        window.list.itemChanged.connect(window._on_list_item_checked)
        window.list.itemDoubleClicked.connect(lambda _: window.apply_selected())
        window.list.filesDropped.connect(window._on_files_dropped)
        window.list.folderToggleRequested.connect(window._on_pack_folder_toggled)
        window.list.nodeDropRequested.connect(window._on_pack_node_dropped)
        window.list.folderContextRequested.connect(window._on_pack_folder_context)
        window.list.packContextRequested.connect(window._on_pack_context)
        left.addWidget(window.list, 1)

        # Empty / no-results state card overlaid on the list area.
        self.state = make_state_panel(
            "library",
            window.tr_key("library_empty_title"),
            window.tr_key("library_empty_body"),
        )
        self.state_panel, self._state_icon, self._state_title, self._state_body = self.state
        self.state_panel.setParent(sidebar)
        self.state_panel.hide()
        # The panel overlays the list, so it must follow the list's geometry
        # whenever the layout settles or the window is resized (the first
        # set_state_card call typically runs before the first layout pass).
        window.list.installEventFilter(window)

        # Sidebar bottom bar: Import (primary), Refresh, More menu.
        bottom = QWidget()
        bottom.setObjectName("sidebarBottomBar")
        bottom.setFixedHeight(SIDEBAR_BOTTOM_BAR_HEIGHT)
        bottom_row = QHBoxLayout(bottom)
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(6)

        self.btn_import = QPushButton(window.tr_key("btn_import").rstrip(" ▾").rstrip())
        self.btn_import.setObjectName("primaryBtn")
        self.btn_import.setIcon(svg_icon("plus", tokens.palette().text_on_accent, 15))
        window._bind_translation(
            self.btn_import, "btn_import", formatter=lambda text: text.rstrip(" ▾").rstrip()
        )
        import_menu = QMenu(self.btn_import)
        action = import_menu.addAction(
            window.tr_key("act_import_archive"), window.import_pack_archive
        )
        window._bind_translation(action, "act_import_archive")
        action = import_menu.addAction(
            window.tr_key("act_import_folder"), window.import_pack_folder
        )
        window._bind_translation(action, "act_import_folder")
        import_menu.addSeparator()
        act_blz = import_menu.addAction(
            window.tr_key("blz_guide_menu"), lambda: window.show_blz_guide()
        )
        window._bind_translation(act_blz, "blz_guide_menu")
        self.btn_import.setMenu(import_menu)
        bottom_row.addWidget(self.btn_import, 1)

        self.btn_refresh = make_icon_button("refresh", window.tr_key("btn_refresh"), size=34)
        window._bind_translation(self.btn_refresh, "btn_refresh", setter="setToolTip")
        self.btn_refresh.setObjectName("iconBtn")
        self.btn_refresh.setFixedSize(34, 34)
        self.btn_refresh.clicked.connect(window.refresh)
        bottom_row.addWidget(self.btn_refresh)

        self.btn_more = make_icon_button("more-vertical", window.tr_key("btn_more_actions"), size=34)
        window._bind_translation(self.btn_more, "btn_more_actions", setter="setToolTip")
        self.btn_more.setObjectName("iconBtn")
        self.btn_more.setFixedSize(34, 34)
        more_menu = QMenu(self.btn_more)
        self._pool_menu = QMenu(window.tr_key("btn_pool_menu"), more_menu)
        window._bind_translation(self._pool_menu, "btn_pool_menu", setter="setTitle")
        act_check_user = self._pool_menu.addAction(
            window.tr_key("btn_select_all_user"), window._select_all_user_in_pool
        )
        window._bind_translation(act_check_user, "btn_select_all_user")
        act_uncheck_all = self._pool_menu.addAction(
            window.tr_key("btn_uncheck_all"), window._clear_all_in_pool
        )
        window._bind_translation(act_uncheck_all, "btn_uncheck_all")
        more_menu.addMenu(self._pool_menu)
        more_menu.addSeparator()
        act_backup = more_menu.addAction(
            window.tr_key("act_backup_create"), window.create_backup_archive
        )
        window._bind_translation(act_backup, "act_backup_create")
        act_restore = more_menu.addAction(
            window.tr_key("act_backup_restore"), window.restore_backup_archive
        )
        window._bind_translation(act_restore, "act_backup_restore")
        self.btn_more.setMenu(more_menu)
        bottom_row.addWidget(self.btn_more)
        left.addWidget(bottom)

        self.menu_actions = {
            "pool_menu": self._pool_menu,
            "check_user": act_check_user,
            "uncheck_all": act_uncheck_all,
            "backup_create": act_backup,
            "backup_restore": act_restore,
            "blz": act_blz,
        }

        self._layout.addWidget(sidebar)

    # --- Workspace --------------------------------------------------------
    def _build_workspace(self) -> None:
        window = self._window

        right_scroll = QScrollArea()
        right_scroll.setObjectName("detailsScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        right_wrap = QWidget()
        right_wrap.setObjectName("pageRoot")
        right = QVBoxLayout(right_wrap)
        right.setContentsMargins(24, 18, 24, 18)
        right.setSpacing(10)
        self._details_layout = right

        header_block = QVBoxLayout()
        header_block.setSpacing(4)
        self._details_header_layout = header_block

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        window.title = window._bind_translation(
            ElidedLabel(window.tr_key("select_pack_title")), "select_pack_title"
        )
        window.title.setObjectName("stateTitle")
        window.btn_pack_info = make_info_btn(
            window.tr_key("pack_info_hint"), window._show_pack_details_dialog
        )
        window._bind_translation(window.btn_pack_info, "pack_info_hint", setter="setToolTip")
        window.btn_pack_info.setEnabled(False)
        # Random is the Mixed pack's only action, so it needs no row of its own.
        pal = tokens.palette()
        window.btn_mixed_random = window._translated_button("btn_mixed_random")
        window.btn_mixed_random.setObjectName("accentGhostBtn")
        window.btn_mixed_random.setProperty("btnSize", "sm")
        window.btn_mixed_random.setIcon(svg_icon("shuffle", pal.accent_fg, 14))
        window.btn_mixed_random.setToolTip(window.tr_key("mixed_pack_hint"))
        window._bind_translation(window.btn_mixed_random, "mixed_pack_hint", setter="setToolTip")
        window.btn_mixed_random.clicked.connect(window.randomize_mixed)
        window.btn_mixed_random.setVisible(False)
        title_row.addWidget(window.title, 1)
        title_row.addWidget(window.btn_mixed_random)
        title_row.addWidget(window.btn_pack_info)
        header_block.addLayout(title_row)

        window.info = window._translated_label("scan_hint")
        window.info.setObjectName("stateBody")
        window.info.setWordWrap(True)
        header_block.addWidget(window.info)

        # Pack actions: Folder / Rename / Export / Delete.
        pack_actions = QHBoxLayout()
        pack_actions.setSpacing(6)
        pack_actions.setContentsMargins(0, 2, 0, 0)
        self._pack_actions_layout = pack_actions
        window.btn_open_dir = window._translated_button("btn_open_dir")
        window.btn_open_dir.setProperty("btnSize", "sm")
        window.btn_open_dir.setIcon(svg_icon("folder", pal.text_secondary, 14))
        window.btn_open_dir.clicked.connect(window.open_selected_folder)

        window.btn_rename = window._translated_button("btn_rename")
        window.btn_rename.setProperty("btnSize", "sm")
        window.btn_rename.clicked.connect(window.rename_pack)

        window.btn_export = window._translated_button("btn_export")
        window.btn_export.setProperty("btnSize", "sm")
        window.btn_export.clicked.connect(window.export_pack)

        window.btn_delete = window._translated_button("btn_delete")
        window.btn_delete.setObjectName("dangerBtn")
        window.btn_delete.setProperty("btnSize", "sm")
        window.btn_delete.clicked.connect(window.delete_pack)

        for b in (
            window.btn_open_dir,
            window.btn_rename,
            window.btn_export,
            window.btn_delete,
        ):
            pack_actions.addWidget(b)
        pack_actions.addStretch()
        header_block.addLayout(pack_actions)
        right.addLayout(header_block)

        preview_folders = window.settings.get("preview_cursor_folders")
        window.preview = CursorPreviewWidget(
            window.i18n,
            inherit_enabled=bool(window.settings.get("preview_inherit_parent", True)),
            collapsed=bool(window.settings.get("preview_collapsed", False)),
            folder_layouts=preview_folders if isinstance(preview_folders, dict) else None,
        )
        window.preview.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        window.preview.setMinimumHeight(280)
        window.preview.inherit_toggle.toggled.connect(window._on_preview_inherit_saved)
        window.preview.previewCursorActivated.connect(window._on_preview_cursor_activated)
        window.preview.previewCursorReleased.connect(window._on_preview_cursor_released)
        window.preview.mappingChanged.connect(window._on_cursor_mapping_changed)
        window.preview.restoreRequested.connect(window._on_restore_cursor_mappings)
        window.preview.foldersChanged.connect(window._on_preview_folders_changed)
        window.preview.collapsedChanged.connect(window._on_preview_collapsed_changed)
        right.addWidget(window.preview, 1)
        self._preview_layout_index = right.count() - 1

        # Size card: slider and presets on one line, two in a narrow window.
        size_card = make_card()
        window.size_card = size_card
        size_layout = QVBoxLayout(size_card)
        size_layout.setContentsMargins(12, 6, 12, 6)

        window.size_title_lbl = window._translated_label("size_group")
        window.size_title_lbl.setObjectName("cardTitle")
        window.size = QSlider(Qt.Orientation.Horizontal)
        window.size.setRange(16, 64)
        window.size.setTickInterval(8)
        window.size.setMinimumWidth(120)
        window.size.setValue(int(window.settings.get("size", 24)))
        window.size.valueChanged.connect(window._on_size_changed)
        window.size.sliderReleased.connect(window._on_size_released)
        self.size_value_pill = make_pill(f"{window.size.value()} px", "infoPill")
        self.size_value_pill.setFixedWidth(58)
        slider_group = QHBoxLayout()
        slider_group.addWidget(window.size_title_lbl)
        slider_group.addSpacing(4)
        slider_group.addWidget(window.size, 1)
        slider_group.addSpacing(4)
        slider_group.addWidget(self.size_value_pill)
        slider_group.addSpacing(8)

        window.instant_size_chk = window._translated_checkbox("chk_instant_size")
        window.instant_size_chk.setChecked(bool(window.settings.get("instant_size_apply", True)))
        window.instant_size_chk.setToolTip(window.tr_key("chk_instant_size_hint"))
        window._bind_translation(window.instant_size_chk, "chk_instant_size_hint", setter="setToolTip")
        window.instant_size_chk.toggled.connect(window._on_instant_size_toggled)
        window.btn_apply_size = window._translated_button("btn_apply_size")
        window.btn_apply_size.setProperty("btnSize", "sm")
        window.btn_apply_size.clicked.connect(
            lambda _c=False: window._apply_current_size_now(notify=True)
        )
        preset_group = QHBoxLayout()
        window._preset_buttons = {}
        for px_val in (16, 24, 32, 48, 64):
            pbtn = QPushButton(str(px_val))
            pbtn.setObjectName("presetBtn")
            pbtn.setAccessibleName(f"{px_val} px")
            pbtn.setCheckable(True)
            pbtn.setChecked(window.size.value() == px_val)
            pbtn.clicked.connect(lambda _checked=False, v=px_val: window._select_preset_size(v))
            window._preset_buttons[px_val] = pbtn
            preset_group.addWidget(pbtn)
        window._preset_buttons[32].setToolTip(window.tr_key("size_default_preset", size=32))
        preset_group.addStretch()
        apply_group = QHBoxLayout()
        apply_group.addStretch()
        apply_group.addWidget(window.instant_size_chk)
        apply_group.addWidget(window.btn_apply_size)

        # Stacks to three lines (slider, presets, apply) in a narrow window.
        size_layout.addWidget(ReflowRow(slider_group, preset_group, apply_group))
        right.addWidget(size_card)

        # Sticky action bar: summary on the left, actions on the right.
        action_bar = QFrame()
        action_bar.setObjectName("actionBar")
        action_bar.setMinimumHeight(ACTION_BAR_HEIGHT)
        action_layout = QVBoxLayout(action_bar)
        action_layout.setContentsMargins(12, 6, 12, 6)
        window.library_summary_lbl = ElidedLabel()
        window.library_summary_lbl.setObjectName("mutedText")

        hotkey_str = window.settings.get("hotkey", "Ctrl+Alt+R")
        window.random_btn = QPushButton(f"{window.tr_key('btn_random_now')} ({hotkey_str})")
        window._bind_translation(
            window.random_btn,
            "btn_random_now",
            formatter=lambda text: f"{text} ({window.settings.get('hotkey', 'Ctrl+Alt+R')})",
        )
        window.random_btn.setProperty("btnSize", "sm")
        window.random_btn.setIcon(svg_icon("shuffle", pal.text_secondary, 14))
        window.random_btn.clicked.connect(window.randomize)

        window.default_cursor_btn = window._translated_button("btn_default_cursor")
        window.default_cursor_btn.setProperty("btnSize", "sm")
        window._bind_translation(
            window.default_cursor_btn, "default_cursor_hint", setter="setToolTip"
        )
        window.default_cursor_btn.setToolTip(window.tr_key("default_cursor_hint"))
        window.default_cursor_btn.clicked.connect(window.apply_default_cursor)

        window.apply_btn = window._translated_button("btn_apply_selected")
        window.apply_btn.setObjectName("primaryBtn")
        window.apply_btn.setProperty("btnSize", "sm")
        window.apply_btn.setMinimumWidth(104)
        window.apply_btn.clicked.connect(window.apply_selected)

        shuffle_group = QHBoxLayout()
        shuffle_group.addWidget(window.library_summary_lbl, 1)
        shuffle_group.addWidget(window.random_btn)
        apply_group = QHBoxLayout()
        apply_group.addWidget(window.default_cursor_btn)
        apply_group.addWidget(window.apply_btn)
        for button in (window.random_btn, window.default_cursor_btn, window.apply_btn):
            button.setMinimumHeight(30)
        action_layout.addWidget(ReflowRow(shuffle_group, apply_group))
        right.addWidget(action_bar)
        # Trailing stretch handle used by the virtual-Mixed visibility swap.
        right.addStretch(0)
        self._virtual_details_stretch_index = right.count() - 1
        self.action_bar = action_bar

        right_scroll.setWidget(right_wrap)
        self._layout.addWidget(right_scroll, 1)

    def set_compact_density(self, compact: bool) -> None:
        self._sidebar_compact = bool(compact)
        self._apply_sidebar_width()

    def set_preview_collapsed(self, collapsed: bool) -> None:
        """Give the pack sidebar its widest form while the preview is shrunk."""
        self._preview_collapsed = bool(collapsed)
        self._apply_sidebar_width()

    def _apply_sidebar_width(self) -> None:
        if self._preview_collapsed:
            width = SIDEBAR_MAX_WIDTH
        elif self._sidebar_compact:
            width = SIDEBAR_COMPACT_WIDTH
        else:
            width = SIDEBAR_DEFAULT_WIDTH
        if self.sidebar.width() != width:
            self.sidebar.setFixedWidth(width)

    # --- State updates ----------------------------------------------------
    def set_summary(self, text: str) -> None:
        window = self._window
        if window.library_summary_lbl.text() != text:
            window.library_summary_lbl.setText(text)

    def set_shuffle_enabled(self, enabled: bool, tooltip: str = "") -> None:
        window = self._window
        window.random_btn.setEnabled(bool(enabled))
        window.random_btn.setToolTip(tooltip)

    def set_theme_count(self, count: int) -> None:
        window = self._window
        label = f"{window.tr_key('filter_all')} ({count})"
        if window.source_filter.count() > 0 and window.source_filter.itemText(0) != label:
            window.source_filter.setItemText(0, label)
        self.count_lbl.setText(str(count) if count else "")

    def set_state_card(self, kind: str) -> None:
        """Show the empty-library or no-results card over the list area."""
        window = self._window
        if kind == LIBRARY_EMPTY:
            self._state_title.setText(window.tr_key("library_empty_title"))
            self._state_body.setText(window.tr_key("library_empty_body"))
            refresh_state_panel(self.state, "library")
        elif kind == LIBRARY_NO_RESULTS:
            self._state_title.setText(window.tr_key("library_no_results_title"))
            self._state_body.setText(window.tr_key("library_no_results_body"))
            refresh_state_panel(self.state, "search")
        visible = kind in (LIBRARY_EMPTY, LIBRARY_NO_RESULTS)
        if visible:
            self.sync_state_panel_geometry()
            self.state_panel.raise_()
        self.state_panel.setVisible(visible)

    def sync_state_panel_geometry(self) -> None:
        """Pin the empty-state panel onto the list area (same parent)."""
        geo = self._window.list.geometry()
        if geo.width() <= 12 or geo.height() <= 12:
            return
        self.state_panel.setGeometry(geo.adjusted(6, 6, -6, -6))

    def apply_applied_state(self, applied: bool, name: str = "") -> None:
        """Reflect \"Apply\" success with the ✓ Applied label until selection changes."""
        window = self._window
        if applied:
            text = f"\u2713 {window.tr_key('btn_applied')}"
        else:
            text = window.tr_key("btn_apply_selected")
        if window.apply_btn.text() != text:
            window.apply_btn.setText(text)

    def refresh_icons(self) -> None:
        pal = tokens.palette()
        self._search_icon.setPixmap(svg_pixmap("search", pal.text_muted, 14))
        self.btn_import.setIcon(svg_icon("plus", pal.text_on_accent, 15))
        self._window.btn_open_dir.setIcon(svg_icon("folder", pal.text_secondary, 14))
        self._window.btn_delete.setIcon(svg_icon("trash", pal.danger, 14))
        self._window.random_btn.setIcon(svg_icon("shuffle", pal.text_secondary, 14))
        self._window.btn_mixed_random.setIcon(svg_icon("shuffle", pal.accent_fg, 14))
        refresh_button_icon(self.btn_refresh)
        refresh_button_icon(self.btn_more)
        refresh_button_icon(self.btn_new_folder)


__all__ = ["LibraryView"]
