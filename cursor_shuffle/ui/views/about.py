"""About view: hero card with version, update status and diagnostics."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ... import APP_ID, APP_NAME, APP_VERSION
from ...platforms.distro_info import distro_label
from ...core.randomizer import CONFIG_FILE
from ..theme import tokens
from ..deps import dep
from ..theme.tokens import ABOUT_VIEW_MAX_WIDTH


def windows_uninstall_executable(executable: str | Path | None = None) -> Path | None:
    """Return the NSIS uninstaller sitting next to the frozen executable.

    The Windows installer lays out ``cursor-shuffle.exe`` and
    ``uninstall.exe`` side by side in the install directory; source runs
    (``python main.py``) have no such sibling and correctly get ``None``.
    """
    exe = Path(executable) if executable is not None else Path(sys.executable)
    candidate = exe.with_name("uninstall.exe")
    return candidate if candidate.is_file() else None


def launch_uninstaller(uninstaller: Path) -> bool:
    """Open the Windows uninstaller without waiting for it.

    The uninstaller itself closes the running app first (``--quit``), so
    there is nothing to synchronize here.
    """
    try:
        subprocess.Popen([str(uninstaller)])
    except OSError:
        return False
    return True


def confirm_launcher_removal(window) -> None:
    """Ask, then delete the launcher files this app created on Linux.

    Only the desktop entry, its icon and the autostart entry go; the
    AppImage file and the imported themes always stay. Deleting settings
    and cache is an explicit opt-in, and the app then quits so nothing
    rewrites them.
    """
    message_box = dep("QMessageBox")
    dialog = message_box(window)
    dialog.setIcon(message_box.Icon.Question)
    dialog.setWindowTitle(window.tr_key("uninstall_launcher_title"))
    dialog.setText(window.tr_key("uninstall_launcher_confirm"))
    remove_data = QCheckBox(window.tr_key("uninstall_remove_data"))
    dialog.setCheckBox(remove_data)
    dialog.setStandardButtons(
        message_box.StandardButton.Yes | message_box.StandardButton.No
    )
    dialog.setDefaultButton(message_box.StandardButton.No)
    if dialog.exec() != message_box.StandardButton.Yes:
        return
    ok, message = dep("remove_appimage_launcher")(remove_data=remove_data.isChecked())
    result = message_box(window)
    result.setIcon(message_box.Icon.Information if ok else message_box.Icon.Warning)
    result.setWindowTitle(window.tr_key("uninstall_launcher_title"))
    result.setText(message)
    result.exec()
    if not ok:
        return
    window.uninstall_btn.setVisible(False)
    if remove_data.isChecked():
        # The deleted settings must not be written back by the next flush.
        window._quit_application()


class AboutView:
    """Builds the About & diagnostics page."""

    def __init__(self, window):
        self._window = window
        self.page = QScrollArea()
        self.page.setObjectName("aboutScroll")
        self.page.setWidgetResizable(True)
        self.page.setFrameShape(QFrame.Shape.NoFrame)
        self.page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QWidget()
        outer.setObjectName("aboutPageRoot")
        outer_hbox = QHBoxLayout(outer)
        outer_hbox.setContentsMargins(28, 22, 28, 28)
        outer_hbox.addStretch(1)

        col_widget = QWidget()
        col_widget.setObjectName("aboutColumn")
        col_widget.setMaximumWidth(ABOUT_VIEW_MAX_WIDTH)
        col_widget.setMinimumWidth(480)
        col = QVBoxLayout(col_widget)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)

        outer_hbox.addWidget(col_widget, 10)
        outer_hbox.addStretch(1)
        self.page.setWidget(outer)
        self.column = col

        self._build_hero()
        self._build_diagnostics()
        # The uninstaller belongs with the page chrome, not with the version
        # hero: it stays at the bottom-right corner of About.
        self._build_footer()

    def _build_hero(self) -> None:
        window = self._window
        hero = QFrame()
        hero.setObjectName("card")
        hero_vbox = QVBoxLayout(hero)
        hero_vbox.setContentsMargins(20, 20, 20, 20)
        hero_vbox.setSpacing(8)
        hero_vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)

        pal = tokens.palette()
        self.brand_lbl = QLabel(APP_NAME)
        self.brand_lbl.setObjectName("stateTitle")
        self.brand_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(self.brand_lbl)

        self.version_pill = QLabel(f"v{APP_VERSION}  ·  {APP_ID}")
        self.version_pill.setObjectName("versionPill")
        self.version_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(self.version_pill, alignment=Qt.AlignmentFlag.AlignCenter)

        # GitHub release checks run on Windows and on Linux (AppImage/native);
        # a Flatpak build never offers them (Flathub ships the updates).
        updates = dep("update_checks_supported")()
        window.check_updates_btn = window._translated_button("check_for_updates")
        window.check_updates_btn.setObjectName("accentGhostBtn")
        window.check_updates_btn.setVisible(updates)
        window.check_updates_btn.clicked.connect(lambda: window.check_for_updates(manual=True))
        hero_vbox.addWidget(window.check_updates_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        window.update_status_lbl = QLabel("")
        window.update_status_lbl.setObjectName("mutedText")
        window.update_status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        window.update_status_lbl.setWordWrap(True)
        window.update_status_lbl.setVisible(updates)
        hero_vbox.addWidget(window.update_status_lbl)

        sub_about = window._translated_label("app_subtitle")
        sub_about.setObjectName("mutedText")
        sub_about.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(sub_about)

        self.hero = hero
        self.column.addWidget(hero)
        del pal

    def _build_footer(self) -> None:
        """Place the platform's uninstall action in the bottom-right corner.

        Windows: the NSIS uninstaller next to the executable (installed runs
        only). Linux: the launcher files this app created — the button shows
        only while such an entry exists, so source runs without a launcher
        and Flatpak builds (whose launcher Flatpak manages) stay hidden.
        The row sits after the page's stretch, so it stays at the bottom of
        the scrolling column.
        """
        window = self._window
        footer = QWidget()
        footer.setObjectName("aboutFooter")
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(8)
        footer_row.addStretch(1)

        hint_key = "btn_uninstall_app_hint"
        if dep("sys").platform == "win32":
            uninstall_path = windows_uninstall_executable()
        elif dep("IS_FLATPAK"):
            uninstall_path = None
        else:
            uninstall_path = dep("appimage_launcher_entry")()
            hint_key = "btn_uninstall_app_hint_linux"
        self._uninstall_path = uninstall_path
        window.uninstall_btn = window._translated_button("btn_uninstall_app")
        window.uninstall_btn.setObjectName("dangerBtn")
        window.uninstall_btn.setToolTip(window.tr_key(hint_key))
        window._bind_translation(window.uninstall_btn, hint_key, setter="setToolTip")
        if uninstall_path is not None:
            if dep("sys").platform == "win32":
                window.uninstall_btn.clicked.connect(
                    lambda _checked=False, path=uninstall_path: launch_uninstaller(path)
                )
            else:
                window.uninstall_btn.clicked.connect(
                    lambda _checked=False: confirm_launcher_removal(window)
                )
        window.uninstall_btn.setVisible(uninstall_path is not None)
        footer_row.addWidget(window.uninstall_btn, alignment=Qt.AlignmentFlag.AlignRight)

        self.footer = footer
        self.column.addWidget(footer)

    def _build_diagnostics(self) -> None:
        window = self._window
        self.diag_title = window._translated_section_title("about_diag_title")
        self.column.addWidget(self.diag_title)

        diag_box = QFrame()
        diag_box.setObjectName("card")
        df = QFormLayout(diag_box)
        df.setContentsMargins(16, 14, 16, 14)
        df.setHorizontalSpacing(14)
        df.setVerticalSpacing(10)
        df.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        df.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        self.distro_value_lbl = QLabel(distro_label())
        window._add_translated_form_row(df, "about_diag_distro", self.distro_value_lbl)

        self.desktop_value_lbl = QLabel(f"{window.de_name} ({window.display_proto})")
        window._add_translated_form_row(df, "about_diag_desktop", self.desktop_value_lbl)

        window._about_flatpak_value_key = (
            "about_flatpak_active" if dep("IS_FLATPAK") else "about_host_native"
        )
        window.about_flatpak_value_lbl = window._translated_label(window._about_flatpak_value_key)
        window._add_translated_form_row(df, "about_diag_flatpak", window.about_flatpak_value_lbl)

        window.about_tray_value_lbl = QLabel(window.tray_status_msg)
        window._add_translated_form_row(df, "about_diag_tray", window.about_tray_value_lbl)

        dirs_lbl = QLabel(", ".join(str(p) for p in dep("get_user_theme_dirs")()))
        dirs_lbl.setObjectName("monoText")
        window._add_translated_form_row(df, "about_diag_user_dirs", dirs_lbl)

        sys_lbl = QLabel(", ".join(str(p) for p in dep("get_system_theme_dirs")()))
        sys_lbl.setObjectName("monoText")
        window._add_translated_form_row(df, "about_diag_system_dirs", sys_lbl)

        cfg_lbl = QLabel(str(CONFIG_FILE))
        cfg_lbl.setObjectName("monoText")
        window._add_translated_form_row(df, "about_diag_config", cfg_lbl)

        self.diag_card = diag_box
        self.column.addWidget(diag_box)

        how_row = QHBoxLayout()
        btn_how = window._translated_button("how_it_works_btn")
        btn_how.clicked.connect(window._show_how_it_works_dialog)
        how_row.addStretch()
        how_row.addWidget(btn_how)
        how_row.addStretch()
        self.column.addLayout(how_row)
        self.column.addStretch()

__all__ = [
    "AboutView",
    "confirm_launcher_removal",
    "launch_uninstaller",
    "windows_uninstall_executable",
]
