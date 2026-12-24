"""Per-app cursor picker dialog: one dialog with three pick ways.

All three ways fill the same manual field and are committed through a single
"Use this app" button, so the caller only ever sees one string:

1. **Pick active window** — count down 3s, then read the focused window
   through the platform backend (Win32 ``GetForegroundWindow`` chain /
   X11 ``WM_CLASS`` via libX11, or ``hyprctl`` on Hyprland).  Sessions that
   cannot report focus (Wayland without Hyprland, headless) and reports that
   name Cursor Shuffle's own window get a friendly hint pointing at the other
   two ways instead of an error.
2. **Installed apps** — loaded off-thread (``_BackgroundTask``) from the
   Windows Uninstall registry / Start Menu shortcuts or the ``.desktop``
   files under the XDG application directories.  Click an entry to fill the
   field; a search box filters by name/id/detail.
3. **Type manually / browse file** — any identifier the user types is
   validated (``validate_manual_app_id``).  On Windows the Browse button
   picks an executable directly and uses its basename as the rule.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.app_picker import (
    FOREGROUND_NO_WINDOW,
    FOREGROUND_SELF_WINDOW,
    FOREGROUND_UNAVAILABLE,
    FOREGROUND_WAYLAND_UNSUPPORTED,
    InstalledApp,
    app_id_from_exe_path,
    filter_installed_apps,
    is_self_app_id,
    load_installed_apps,
    validate_manual_app_id,
)
from ...core.i18n import EN_TRANSLATIONS, Translator, tr
from ..deps import dep
from ..workers import _BackgroundTask
from ..theme import tokens
from ..theme.icons import pixmap as svg_pixmap

# Status of a failed "Pick active window" -> the i18n key that explains it.
# ``no_window`` and unknown statuses fall through to ``app_picker_no_app``.
_PICK_STATUS_KEYS = {
    FOREGROUND_WAYLAND_UNSUPPORTED: "app_picker_wayland_hint",
    FOREGROUND_SELF_WINDOW: "app_picker_self_window",
    FOREGROUND_UNAVAILABLE: "app_picker_unavailable",
    FOREGROUND_NO_WINDOW: "app_picker_no_app",
}


class AppPickerDialog(QDialog):
    """Modal dialog that resolves the one identifier the per-app rule wants."""

    selected = Signal(str)

    def __init__(
        self,
        parent=None,
        i18n: Translator | None = None,
        *,
        backend=None,
        focus_reader=None,
        load_apps=None,
        is_windows: bool | None = None,
        count_seconds: int = 3,
        tick_ms: int = 1000,
    ):
        super().__init__(parent)
        self.i18n = i18n
        self.backend = backend
        self._focus_reader = focus_reader
        self._load_apps = load_apps or load_installed_apps
        self._is_windows = is_windows if is_windows is not None else dep("is_windows")()
        self._count_seconds = max(1, int(count_seconds))
        self._tick_ms = max(1, int(tick_ms))
        self._count_remaining = 0
        self._all_apps: list[InstalledApp] = []
        self._apps_loaded = False
        self._closed = False
        self._status_key: str | None = None
        self._status_kwargs: dict = {}
        self._empty_key: str = "app_picker_loading"
        self._empty_kwargs: dict = {}
        self._translation_bindings: list[tuple[QWidget, str, str]] = []

        self.setWindowTitle(self._tr("app_picker_title"))
        self.setModal(True)
        self.resize(540, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        # --- header ---------------------------------------------------------
        pal = tokens.palette()
        header = QHBoxLayout()
        header.setSpacing(12)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(36, 36)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setPixmap(svg_pixmap("cursor", pal.accent, 22))
        header.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
        title = QLabel(self._tr("app_picker_title"))
        title.setObjectName("dialogTitle")
        title.setProperty("dialogTitle", True)
        title.setStyleSheet("")
        title.setWordWrap(True)
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        header.addWidget(title, 1)
        self._track(title, "app_picker_title", "setText")
        layout.addLayout(header)

        intro = QLabel(self._tr("app_picker_intro"))
        intro.setObjectName("mutedText")
        intro.setWordWrap(True)
        self._track(intro, "app_picker_intro", "setText")
        layout.addWidget(intro)

        # --- 1 · pick active window -----------------------------------------
        pick_card = QFrame()
        pick_card.setObjectName("card")
        pick_layout = QVBoxLayout(pick_card)
        pick_layout.setContentsMargins(14, 12, 14, 12)
        pick_layout.setSpacing(6)
        pick_title = QLabel(self._tr("app_picker_pick_title"))
        pick_title.setObjectName("cardTitle")
        self._track(pick_title, "app_picker_pick_title", "setText")
        pick_layout.addWidget(pick_title)
        pick_hint = QLabel(self._tr("app_picker_pick_hint"))
        pick_hint.setObjectName("mutedText")
        pick_hint.setWordWrap(True)
        self._track(pick_hint, "app_picker_pick_hint", "setText")
        pick_layout.addWidget(pick_hint)
        pick_row = QHBoxLayout()
        pick_row.setSpacing(10)
        self.btn_pick = QPushButton(self._tr("btn_app_picker_pick_active"))
        self.btn_pick.setObjectName("accentGhostBtn")
        self._track(self.btn_pick, "btn_app_picker_pick_active", "setText")
        self.btn_pick.clicked.connect(self._on_pick_clicked)
        pick_row.addWidget(self.btn_pick)
        pick_row.addStretch()
        pick_layout.addLayout(pick_row)
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("mutedText")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setVisible(False)
        pick_layout.addWidget(self.status_lbl)
        layout.addWidget(pick_card)

        # --- 2 · installed apps ----------------------------------------------
        list_card = QFrame()
        list_card.setObjectName("card")
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(14, 12, 14, 12)
        list_layout.setSpacing(8)
        list_title = QLabel(self._tr("app_picker_list_title"))
        list_title.setObjectName("cardTitle")
        self._track(list_title, "app_picker_list_title", "setText")
        list_layout.addWidget(list_title)
        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("monoEdit")
        self.search_edit.setPlaceholderText(self._tr("app_picker_search_placeholder"))
        self._track(self.search_edit, "app_picker_search_placeholder", "setPlaceholderText")
        self.search_edit.textChanged.connect(self._on_search_changed)
        search_row.addWidget(self.search_edit, 1)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("infoPill")
        search_row.addWidget(self.count_lbl)
        list_layout.addLayout(search_row)
        self.apps_list = QListWidget()
        self.apps_list.setObjectName("libraryList")
        self.apps_list.setFixedHeight(148)
        self.apps_list.currentItemChanged.connect(self._on_list_selection_changed)
        list_layout.addWidget(self.apps_list)
        self.empty_lbl = QLabel(self._tr("app_picker_loading"))
        self.empty_lbl.setObjectName("mutedText")
        self.empty_lbl.setWordWrap(True)
        list_layout.addWidget(self.empty_lbl)
        layout.addWidget(list_card)

        # --- 3 · manual / browse ---------------------------------------------
        manual_card = QFrame()
        manual_card.setObjectName("card")
        manual_layout = QVBoxLayout(manual_card)
        manual_layout.setContentsMargins(14, 12, 14, 12)
        manual_layout.setSpacing(6)
        manual_title = QLabel(self._tr("app_picker_manual_title"))
        manual_title.setObjectName("cardTitle")
        self._track(manual_title, "app_picker_manual_title", "setText")
        manual_layout.addWidget(manual_title)
        hint_key = "app_picker_manual_hint_windows" if self._is_windows else "app_picker_manual_hint_linux"
        manual_hint = QLabel(self._tr(hint_key))
        manual_hint.setObjectName("mutedText")
        manual_hint.setWordWrap(True)
        self._track(manual_hint, hint_key, "setText")
        manual_layout.addWidget(manual_hint)
        manual_row = QHBoxLayout()
        manual_row.setSpacing(10)
        placeholder_key = "app_picker_manual_placeholder_windows" if self._is_windows else "app_picker_manual_placeholder_linux"
        self.manual_edit = QLineEdit()
        self.manual_edit.setObjectName("monoEdit")
        self.manual_edit.setPlaceholderText(self._tr(placeholder_key))
        self._track(self.manual_edit, placeholder_key, "setPlaceholderText")
        self.manual_edit.textChanged.connect(self._on_manual_text_changed)
        manual_row.addWidget(self.manual_edit, 1)
        self.browse_btn = QPushButton(self._tr("btn_app_picker_browse"))
        self.browse_btn.setObjectName("accentGhostBtn")
        self.browse_btn.setVisible(self._is_windows)
        self._track(self.browse_btn, "btn_app_picker_browse", "setText")
        self.browse_btn.clicked.connect(self._on_browse)
        manual_row.addWidget(self.browse_btn)
        manual_layout.addLayout(manual_row)
        self.invalid_lbl = QLabel(self._tr("app_picker_invalid_id"))
        self.invalid_lbl.setObjectName("warningPill")
        self.invalid_lbl.setWordWrap(True)
        self.invalid_lbl.setVisible(False)
        self._track(self.invalid_lbl, "app_picker_invalid_id", "setText")
        manual_layout.addWidget(self.invalid_lbl)
        layout.addWidget(manual_card)

        # --- footer ----------------------------------------------------------
        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch()
        self.cancel_btn = QPushButton(self._tr("btn_cancel"))
        self.cancel_btn.setObjectName("accentGhostBtn")
        self._track(self.cancel_btn, "btn_cancel", "setText")
        self.cancel_btn.clicked.connect(self.reject)
        self.use_btn = QPushButton(self._tr("btn_app_picker_use"))
        self.use_btn.setObjectName("primaryBtn")
        self._track(self.use_btn, "btn_app_picker_use", "setText")
        self.use_btn.clicked.connect(self._on_use_clicked)
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.use_btn)
        layout.addLayout(footer)

        # Countdown timer (per-second ticks from the button click).
        self._count_timer = QTimer(self)
        self._count_timer.setInterval(self._tick_ms)
        self._count_timer.timeout.connect(self._on_count_tick)

        # Load the installed list off the GUI thread.
        self._task = _BackgroundTask(self._collect, parent=self)
        self._task.succeeded.connect(self._on_apps_loaded)
        self._task.failed.connect(self._on_apps_failed)
        self._task.start()

        self.resize(540, self.sizeHint().height())

    # ------------------------------------------------------------------ i18n
    def _track(self, widget: QWidget, key: str, kind: str) -> QWidget:
        self._translation_bindings.append((widget, key, kind))
        return widget

    def _tr(self, key: str, **kwargs) -> str:
        """Translate ``key``, never raising and never leaking a raw key.

        ``i18n`` is optional (the dialog can be built standalone), so this
        falls back to the process-wide translator and finally to the bundled
        English table.
        """
        if self.i18n is not None:
            try:
                return self.i18n.tr(key, **kwargs)
            except Exception:
                pass
        text = ""
        try:
            text = tr(key, **kwargs)
        except Exception:
            text = ""
        if not text or text == key:
            template = EN_TRANSLATIONS.get(key)
            if template is None:
                return text or key
            try:
                return template.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return template
        return text

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._tr("app_picker_title"))
        for widget, key, kind in self._translation_bindings:
            try:
                getattr(widget, kind)(self._tr(key))
            except RuntimeError:
                continue
        if self._status_key is not None:
            self.status_lbl.setText(self._tr(self._status_key, **self._status_kwargs))
        if self._empty_key is not None:
            self.empty_lbl.setText(self._tr(self._empty_key, **self._empty_kwargs))
        self.count_lbl.setText(
            self._tr("app_picker_apps_count", count=len(filter_installed_apps(self._all_apps, self.search_edit.text())))
        )

    # ------------------------------------------------------------- helpers
    def _read_foreground_status(self):
        try:
            if self._focus_reader is not None:
                return self._focus_reader()
            if self.backend is not None:
                status = getattr(self.backend, "foreground_app_id_status", None)
                if callable(status):
                    return status()
                app_id = self.backend.foreground_app_id()
                return (app_id, "ok") if app_id else (None, FOREGROUND_NO_WINDOW)
            from ...platforms.factory import get_backend

            backend = get_backend()
            status = getattr(backend, "foreground_app_id_status", None)
            if callable(status):
                return status()
            app_id = backend.foreground_app_id()
            return (app_id, "ok") if app_id else (None, FOREGROUND_NO_WINDOW)
        except Exception:
            return None, FOREGROUND_UNAVAILABLE

    def _set_status(self, key, **kwargs):
        self._status_key = key
        self._status_kwargs = kwargs
        self.status_lbl.setText(self._tr(key, **kwargs))
        self.status_lbl.setVisible(True)

    def _clear_status(self):
        self._status_key = None
        self._status_kwargs = {}
        self.status_lbl.setVisible(False)

    def _set_empty_note(self, key, **kwargs):
        self._empty_key = key
        self._empty_kwargs = kwargs
        self.empty_lbl.setText(self._tr(key, **kwargs))
        self.empty_lbl.setVisible(True)

    def _hide_empty_note(self):
        self._empty_key = None
        self._empty_kwargs = {}
        self.empty_lbl.setVisible(False)

    def _showing_count(self) -> int:
        return len(filter_installed_apps(self._all_apps, self.search_edit.text()))

    def _refresh_count_label(self):
        self.count_lbl.setText(self._tr("app_picker_apps_count", count=self._showing_count()))

    def _clear_invalid(self):
        self.invalid_lbl.setVisible(False)

    def _collect(self, _progress):
        try:
            apps = self._load_apps()
            return list(apps or [])
        except Exception:
            return []

    def _apply_selection(self, app_id: str, *, picked: bool = False) -> None:
        self._clear_invalid()
        self.manual_edit.setText(app_id)
        self._select_in_list(app_id)
        if picked:
            self._set_status("app_picker_picked", app=app_id)

    # ------------------------------------------------------------ pick 1
    def _on_pick_clicked(self):
        if self._count_remaining > 0:
            return
        self._clear_status()
        self._count_remaining = self._count_seconds
        self.btn_pick.setEnabled(False)
        self._count_timer.start()
        self._set_status("app_picker_countdown", seconds=self._count_remaining)

    def _on_count_tick(self):
        self._count_remaining -= 1
        if self._count_remaining <= 0:
            self._count_timer.stop()
            self.btn_pick.setEnabled(True)
            self._count_remaining = 0
            self._finish_pick()
            return
        self._set_status("app_picker_countdown", seconds=self._count_remaining)

    def _finish_pick(self):
        """Read the focused window once and report exactly why it failed."""
        app_id, status = self._read_foreground_status()
        if app_id and is_self_app_id(app_id):
            # Some shells report our own dialog class before the backend can
            # match its pid; never turn that into a rule for Cursor Shuffle.
            app_id, status = None, FOREGROUND_SELF_WINDOW
        if app_id:
            self._apply_selection(app_id, picked=True)
            return
        self._set_status(_PICK_STATUS_KEYS.get(status, "app_picker_no_app"))

    def _select_in_list(self, app_id: str):
        for row in range(self.apps_list.count()):
            item = self.apps_list.item(row)
            if item and item.data(Qt.ItemDataRole.UserRole) == app_id:
                self.apps_list.setCurrentRow(row)
                return
        self.apps_list.setCurrentRow(-1)

    # ------------------------------------------------------------ list 2
    def _on_apps_loaded(self, apps):
        if self._closed:
            return
        try:
            self._all_apps = list(apps or [])
        except Exception:
            self._all_apps = []
        self._apps_loaded = True
        self._populate_list()

    def _on_apps_failed(self, _message):
        if self._closed:
            return
        self._all_apps = []
        self._apps_loaded = True
        self._populate_list()

    def _on_search_changed(self, _text):
        self._populate_list()

    def _populate_list(self):
        apps = filter_installed_apps(self._all_apps, self.search_edit.text())
        self.apps_list.blockSignals(True)
        try:
            self.apps_list.clear()
            for app in apps:
                item = QListWidgetItem(app.display_name)
                item.setData(Qt.ItemDataRole.UserRole, app.app_id)
                if app.detail:
                    item.setToolTip(app.detail)
                self.apps_list.addItem(item)
        finally:
            self.apps_list.blockSignals(False)
        self._refresh_count_label()
        if not self._apps_loaded or not self._all_apps:
            self._set_empty_note("app_picker_loading" if not self._apps_loaded else "app_picker_no_apps")
        elif not apps:
            self._set_empty_note("app_picker_no_match")
        else:
            self._hide_empty_note()

    def _on_list_selection_changed(self, current, _previous):
        if current is None:
            return
        app_id = current.data(Qt.ItemDataRole.UserRole)
        if not app_id:
            return
        self._apply_selection(app_id, picked=False)
        self._set_status("app_picker_picked", app=str(app_id))

    # ------------------------------------------------------------ manual
    def _on_manual_text_changed(self, _text):
        self._clear_invalid()
        self._clear_status()

    def _on_browse(self):
        path, _filter = dep("QFileDialog").getOpenFileName(
            self,
            self._tr("app_picker_browse_title"),
            "",
            self._tr("app_picker_browse_filter"),
        )
        if not path:
            return
        app_id = app_id_from_exe_path(path)
        if not app_id:
            self.invalid_lbl.setVisible(True)
            return
        self._apply_selection(app_id, picked=True)

    def _on_use_clicked(self):
        normalized = validate_manual_app_id(self.manual_edit.text())
        if not normalized:
            self.invalid_lbl.setVisible(True)
            return
        self._clear_invalid()
        self.selected.emit(normalized)
        self.accept()

    # -------------------------------------------------------------- close
    def closeEvent(self, event):
        self._closed = True
        if self._count_remaining > 0:
            self._count_timer.stop()
            self._count_remaining = 0
        if self._task is not None:
            try:
                self._task.succeeded.disconnect(self._on_apps_loaded)
                self._task.failed.disconnect(self._on_apps_failed)
            except (RuntimeError, TypeError):
                pass
            try:
                self._task.request_cancel()
            except Exception:
                pass
            self._task = None
        super().closeEvent(event)
