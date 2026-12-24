"""Cursor Shuffle core tests."""
from __future__ import annotations

import io
import json
import os
import shutil
import struct
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

# The GUI tests need the full Qt stack (QtWidgets plus the X11/OpenGL system
# libraries).  A missing Qt *package* and a Qt package whose shared libraries
# cannot load both have to skip, not error, so the Qt-free logic suite still
# runs on minimal machines and in containers.
try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT))

from cursor_shuffle.cursors.cursor_customization import (
    generate_custom_cursor_theme,
    cleanup_stale_mixed_cursor_themes,
    generate_mixed_cursor_theme,
)
from cursor_shuffle.cursors.gnome_cursor_theme import ensure_scalable_cursor_theme
from cursor_shuffle.core.i18n import Translator
from cursor_shuffle.platforms.linux import LinuxBackend
from cursor_shuffle.core.randomizer import load_settings_file, plan_shuffle, save_settings_file
from cursor_shuffle.cursors.xcursor import (
    USER_THEMES,
    _resolve_xdg_data_home,
    _windows_theme_dir,
    get_system_theme_dirs,
    get_user_theme_dirs,
    load_theme_info,
    parse_xcursor,
    resolve_theme_inheritance_chain,
    scan_themes,
    validate_internal_symlinks,
)
from cursor_shuffle.core.archive_safe import extract_themes_safely, export_theme_zip


def make_synthetic_xcursor(path: Path, size: int = 16) -> None:
    # Header: magic(4), header_size(16), version(0x10000), ntoc(1)
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc_pos = 16 + 12
    toc = struct.pack("<III", 0xFFFD0002, size, toc_pos)
    chunk_hdr = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, size, 1, size, size, 2, 2, 50)
    pixels = b"\x00\x80\xff\xff" * (size * size)
    path.write_bytes(header + toc + chunk_hdr + pixels)


def _symlink(target, link) -> None:
    """Create a symlink or skip the test where the OS refuses to."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - Windows
        raise unittest.SkipTest(f"symlinks unavailable: {exc}")


class TestCursorShuffle(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_library_checkbox_toggles_with_custom_delegate(self) -> None:
        from PySide6.QtWidgets import QListWidgetItem

        from cursor_shuffle.ui import ThemeItemDelegate, ThemeLibraryList

        view = ThemeLibraryList()
        view.setItemDelegate(ThemeItemDelegate())
        view.resize(320, 120)
        view.show()
        self.app.processEvents()
        try:
            specs = [
                ("theme1", "Theme 1", Qt.CheckState.Checked),
                ("theme2", "Theme 2", Qt.CheckState.Unchecked),
            ]
            for tid, name, state in specs:
                item = QListWidgetItem(name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setData(Qt.ItemDataRole.UserRole, tid)
                item.setCheckState(state)
                view.addItem(item)

            def checked_ids() -> set[str]:
                return {
                    view.item(row).data(Qt.ItemDataRole.UserRole)
                    for row in range(view.count())
                    if view.item(row).checkState() == Qt.CheckState.Checked
                }

            self.assertEqual(checked_ids(), {"theme1"})

            # The delegate's checkbox hit-area toggles the pool membership.
            rect = view.visualItemRect(view.item(1))
            cb = ThemeItemDelegate._checkbox_rect(view.itemDelegate(), rect)
            checkbox_point = cb.center()
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=checkbox_point)
            self.app.processEvents()
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Checked)
            self.assertEqual(checked_ids(), {"theme1", "theme2"})

            # Clicking elsewhere in the row must not toggle anything.
            QTest.mouseClick(
                view.viewport(),
                Qt.MouseButton.LeftButton,
                pos=QPoint(rect.right() - 4, rect.center().y()),
            )
            self.app.processEvents()
            self.assertEqual(checked_ids(), {"theme1", "theme2"})

            # Direct state changes are the API every toggle path funnels through.
            view.item(0).setCheckState(Qt.CheckState.Unchecked)
            self.assertEqual(checked_ids(), {"theme2"})

            # Toggling the tick must not move the selection: an unmark of
            # another pack should not reload the preview.
            view.setCurrentItem(view.item(0))
            rect = view.visualItemRect(view.item(1))
            cb = ThemeItemDelegate._checkbox_rect(view.itemDelegate(), rect)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=cb.center())
            self.app.processEvents()
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Unchecked)
            self.assertIs(view.currentItem(), view.item(0))
        finally:
            view.close()
            view.deleteLater()

    def test_library_rows_fit_viewport_without_horizontal_scroll(self) -> None:
        """A long pack name must not widen every row past the panel width."""
        from PySide6.QtWidgets import QListWidgetItem, QStyleOptionViewItem

        from cursor_shuffle.ui import ThemeItemDelegate, ThemeLibraryList

        view = ThemeLibraryList()
        view.setItemDelegate(ThemeItemDelegate())
        view.resize(300, 200)
        view.show()
        self.app.processEvents()
        try:
            item = QListWidgetItem("a very long pack name that used to force a scrollbar")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(Qt.ItemDataRole.UserRole, "long")
            item.setCheckState(Qt.CheckState.Checked)
            view.addItem(item)
            self.app.processEvents()

            self.assertEqual(view.horizontalScrollBar().maximum(), 0)
            row = view.visualItemRect(item)
            self.assertLessEqual(row.right(), view.viewport().rect().right())
            # The delegate claims no width of its own: the list stretches rows.
            option = QStyleOptionViewItem()
            option.rect = row
            self.assertEqual(
                view.itemDelegate().sizeHint(option, view.model().index(0)).width(), 0
            )
        finally:
            view.close()
            view.deleteLater()

    def test_xcursor_binary_parse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "left_ptr"
            make_synthetic_xcursor(cfile, size=24)
            frames = parse_xcursor(cfile, preferred_size=24)
            self.assertEqual(len(frames), 1)
            pix, xhot, yhot, delay = frames[0]
            self.assertEqual((pix.width(), pix.height(), xhot, yhot, delay), (24, 24, 2, 2, 50))

    def test_cursor_preview_dedupes_aliases_and_scrolls(self) -> None:
        from cursor_shuffle.ui import CursorPreviewWidget

        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            for idx in range(30):
                make_synthetic_xcursor(cursors / f"cursor-{idx:02d}", size=16)
            _symlink("cursor-00", cursors / "arrow")
            _symlink("cursor-00", cursors / "left_ptr")

            # arrow/left_ptr symlink to cursor-00: aliased names share one
            # tile (the old behaviour flooded the grid with duplicate images).
            expected_roles = {path.name for path in cursors.iterdir()} - {"arrow", "cursor-00"}
            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            preview.resize(500, 400)
            try:
                preview.load_theme(theme, preferred_size=16, blocking=True)
                self.assertEqual(len(preview._tiles), len(expected_roles))
                self.assertEqual(set(preview._tile_cursor_names), expected_roles)
                grouped = next(g for g in preview._cursor_groups if g.role == "default")
                self.assertEqual(grouped.representative, "left_ptr")
                self.assertEqual(set(grouped.members), {"cursor-00", "arrow", "left_ptr"})
                self.assertTrue(all(canvas._pixmap is not None for canvas, _label in preview._tiles))
                # 6 tiles per row, wrapped in a scroll area.
                self.assertIsNotNone(preview._preview_scroll.widget())
                self.assertEqual(preview._preview_grid.count(), len(expected_roles))
                ordered = ["left_ptr"] + [f"cursor-{idx:02d}" for idx in range(1, 30)]
                for position, (canvas, _label) in enumerate(preview._tiles):
                    self.assertEqual(preview._tile_cursor_names[position], ordered[position])
                    placed = preview._preview_grid.itemAtPosition(position // 6, position % 6)
                    self.assertIsNotNone(placed, preview._tile_cursor_names[position])
                    self.assertIs(placed.widget().layout().itemAt(0).widget(), canvas)
            finally:
                preview.close()
                preview.deleteLater()

    def test_custom_cursor_theme_keeps_original_and_saves_default_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Demo"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            original_default = b"original default cursor"
            replacement = b"replacement cursor"
            (cursors / "default").write_bytes(original_default)
            (cursors / "pointer").write_bytes(replacement)
            _symlink("default", cursors / "left_ptr")

            custom_id, custom_path = generate_mixed_cursor_theme(
                "Demo",
                {"default": "Demo", "pointer": "Demo"},
                root / "icons",
            )

            self.assertTrue(custom_id.startswith("CursorShuffle-"))
            self.assertEqual((custom_path / "cursors" / "default").read_bytes(), original_default)
            self.assertEqual((custom_path / "cursors" / "left_ptr").read_bytes(), original_default)
            self.assertEqual((custom_path / "cursors" / "pointer").read_bytes(), replacement)
            self.assertEqual((cursors / "default").read_bytes(), original_default)

    def test_shuffle_bag_non_repeating(self) -> None:
        themes = [{"id": f"t{i}", "user": True} for i in range(4)]
        settings = {
            "random_pool_mode": "all",
            "active_theme": "",
            "shuffle_bag": [],
        }
        seen = []
        for _ in range(4):
            plan = plan_shuffle(themes, settings, trigger="manual")
            self.assertTrue(plan["triggered"])
            self.assertIsNotNone(plan["choice"])
            seen.append(plan["choice"]["id"])
            settings["active_theme"] = plan["choice"]["id"]
            settings["shuffle_bag"] = plan["shuffle_bag"]
        self.assertEqual(len(set(seen)), 4)

    def test_selected_random_pool_never_fallback_to_unchecked_pack(self) -> None:
        themes = [
            {"id": "checked", "user": True},
            {"id": "unchecked", "user": True},
        ]
        settings = {
            "random_pool_mode": "selected",
            "random_included": ["checked"],
            "active_theme": "",
            "shuffle_bag": [],
        }

        plan = plan_shuffle(themes, settings, trigger="manual")
        self.assertEqual(plan["choice"]["id"], "checked")

        settings["random_included"] = []
        plan = plan_shuffle(themes, settings, trigger="manual")
        self.assertIsNone(plan["choice"])

    def test_atomic_settings_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "settings.json"
            data = {"active_theme": "Miku-Cursor", "size": 32}
            save_settings_file(data, cfg_file)
            loaded = load_settings_file(cfg_file)
            self.assertEqual(loaded["active_theme"], "Miku-Cursor")
            self.assertEqual(loaded["size"], 32)

    def test_symlink_escape_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme_dir = Path(tmp) / "evil-theme"
            (theme_dir / "cursors").mkdir(parents=True)
            (theme_dir / "index.theme").write_text("[Icon Theme]\nName=Evil\n")
            _symlink("/etc/passwd", theme_dir / "cursors" / "left_ptr")
            with self.assertRaises(ValueError):
                validate_internal_symlinks(theme_dir)

    def test_theme_root_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            theme_dir = tmp_p / "theme"
            theme_dir.mkdir()
            theme_link = tmp_p / "theme-link"
            _symlink(theme_dir, theme_link)

            with self.assertRaises(ValueError):
                validate_internal_symlinks(theme_link)

    def test_flatpak_theme_dirs_only_include_host_icons(self) -> None:
        with patch("cursor_shuffle.cursors.xcursor.IS_FLATPAK", True):
            self.assertEqual(
                get_system_theme_dirs(),
                (Path("/run/host/share/icons"), Path("/run/host/user-share/icons")),
            )

    def test_flatpak_user_themes_use_shared_xdg_icons_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            icons_dir = Path(tmp) / "share" / "icons"
            theme = icons_dir / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            with (
                patch("cursor_shuffle.cursors.xcursor.IS_FLATPAK", True),
                patch("cursor_shuffle.cursors.xcursor.USER_THEMES", icons_dir),
                patch("cursor_shuffle.cursors.xcursor.LOCAL_SHARE_THEMES", icons_dir),
                patch("cursor_shuffle.cursors.xcursor.LEGACY_USER_THEMES", Path(tmp) / ".icons"),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=()),
            ):
                self.assertEqual(get_user_theme_dirs(), (icons_dir,))
                themes = scan_themes()

            self.assertEqual([theme["id"] for theme in themes], ["Demo"])
            self.assertEqual(themes[0]["path"], str(theme))
            self.assertIsInstance(themes[0]["path"], str)
            self.assertEqual(themes[0]["count"], 0)
            self.assertTrue(themes[0]["user"])

    def test_xdg_data_home_respects_absolute_override_and_defaults(self) -> None:
        # Use native absolute paths: a leading slash alone lacks a drive on Windows.
        home = Path.cwd() / "test-home"
        override = Path.cwd() / "test-data"
        self.assertEqual(
            _resolve_xdg_data_home(home, str(override), False),
            override,
        )
        self.assertEqual(
            _resolve_xdg_data_home(home, "relative/data", False),
            home / ".local" / "share",
        )
        self.assertEqual(
            _resolve_xdg_data_home(home, None, False),
            home / ".local" / "share",
        )
        self.assertEqual(
            _resolve_xdg_data_home(home, None, True),
            home / ".var" / "app" / "io.github.tx207.cursor-shuffle" / "data",
        )

    def test_windows_theme_root_uses_local_app_data(self) -> None:
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": "C:/Users/Alice/AppData/Local"}),
            patch("cursor_shuffle.cursors.xcursor.IS_FLATPAK", False),
            patch("cursor_shuffle.cursors.xcursor.sys.platform", "win32"),
        ):
            expected = Path("C:/Users/Alice/AppData/Local/cursor-shuffle/themes")
            self.assertEqual(_windows_theme_dir(), expected)
            self.assertEqual(get_user_theme_dirs(), (expected,))

    def test_user_theme_write_root_matches_first_discovery_root(self) -> None:
        self.assertEqual(USER_THEMES, get_user_theme_dirs()[0])

    def test_load_theme_info_skips_default_and_includes_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            default_dir = root / "default"
            (default_dir / "cursors").mkdir(parents=True)
            (default_dir / "index.theme").write_text("[Icon Theme]\nInherits=Demo\n")
            self.assertIsNone(load_theme_info(default_dir))

            demo = root / "Demo"
            (demo / "cursors").mkdir(parents=True)
            (demo / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            make_synthetic_xcursor(demo / "cursors" / "default", size=16)
            info = load_theme_info(demo)
            self.assertIsNotNone(info)
            self.assertEqual(info["path"], str(demo))
            self.assertEqual(info["count"], 1)

    def test_parse_xcursor_selects_closest_size_premultiplied_and_clamps_delay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "left_ptr"
            header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 2)
            pos1 = 16 + 24
            chunk1 = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, 16, 1, 16, 16, 1, 1, 0) + (
                b"\x00\x00\x80\x80" * (16 * 16)
            )
            pos2 = pos1 + len(chunk1)
            chunk2 = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, 32, 1, 32, 32, 2, 2, 10) + (
                b"\x00\x00\x80\x80" * (32 * 32)
            )
            toc = struct.pack("<III", 0xFFFD0002, 16, pos1) + struct.pack("<III", 0xFFFD0002, 32, pos2)
            cfile.write_bytes(header + toc + chunk1 + chunk2)

            frames = parse_xcursor(cfile, preferred_size=28)
            self.assertEqual(len(frames), 1)
            img, xhot, yhot, delay = frames[0]
            self.assertIsInstance(img, QImage)
            self.assertEqual(img.format(), QImage.Format.Format_ARGB32_Premultiplied)
            self.assertEqual((img.width(), img.height(), xhot, yhot, delay), (32, 32, 2, 2, 25))

    def test_images_are_chosen_by_the_size_they_are_made_for(self) -> None:
        # As in Vimix or WhiteSur: 32 pixels for size 24, room for a shadow included.
        images = [(24, 32), (24, 30), (32, 43), (48, 64)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            toc, chunks = b"", b""
            for nominal, width in images:
                toc += struct.pack("<III", 0xFFFD0002, nominal, 16 + 12 * len(images) + len(chunks))
                chunks += struct.pack("<IIIIIIIII", 36, 0xFFFD0002, nominal, 1, width, width, 4, 4, 50)
                chunks += bytes(4 * width * width)
            header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, len(images))
            (theme / "cursors" / "default").write_bytes(header + toc + chunks)

            for size, widths in ((24, [32, 30]), (32, [43]), (47, [64]), (64, [64]), (16, [32, 30])):
                frames = parse_xcursor(theme / "cursors" / "default", preferred_size=size)
                self.assertEqual([frame[0].width() for frame in frames], widths, size)

            # GNOME Shell draws an image at width * cursor size / nominal size.
            ok, message = ensure_scalable_cursor_theme(theme, "Demo", 24, root / "data")
            self.assertTrue(ok, message)
            metadata = root / "data" / "icons" / "Demo" / "cursors_scalable" / "default" / "metadata.json"
            self.assertEqual([frame["nominal_size"] for frame in json.loads(metadata.read_text())], [24, 24])

    def test_hidden_themes_are_listed_only_if_the_user_installed_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for place in ("user", "system"):
                theme = root / place / f"Hidden-{place}"
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text("[Icon Theme]\nName=H\nHidden=true\n")
            with (
                patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=(root / "user",)),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=(root / "system",)),
            ):
                self.assertEqual([theme["id"] for theme in scan_themes()], ["Hidden-user"])

    def test_themes_behind_links_are_listed_and_can_be_changed(self) -> None:
        # NixOS links every theme of a package, dotfile managers link those of the user.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for place in ("store/Vimix", "user/Own"):
                (root / place / "cursors").mkdir(parents=True)
                (root / place / "index.theme").write_text("[Icon Theme]\nName=T\nInherits=Vimix\n")
                (root / place / "cursors" / "default").write_bytes(place.encode())
            (root / "store" / "Vimix" / "cursors" / "pointer").write_bytes(b"hand")
            (root / "system").mkdir()
            _symlink(root / "store" / "Vimix", root / "system" / "Vimix")
            with (
                patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=(root / "user",)),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=(root / "system",)),
            ):
                self.assertEqual([theme["id"] for theme in scan_themes()], ["Own", "Vimix"])
                for theme in (root / "system" / "Vimix", root / "user" / "Own"):
                    _id, copy = generate_custom_cursor_theme(
                        theme, {"default": "pointer"}, root / "user", root / "backup",
                    )
                    self.assertEqual((copy / "cursors" / "default").read_bytes(), b"hand")

    def test_theme_that_programs_find_first_is_the_one_listed(self) -> None:
        # ~/.local/share/icons comes before ~/.icons, and both before the system's.
        with tempfile.TemporaryDirectory() as tmp:
            roots = [Path(tmp) / name for name in ("local", "legacy", "system")]
            for root in roots:
                (root / "Same" / "cursors").mkdir(parents=True)
                (root / "Same" / "index.theme").write_text(f"[Icon Theme]\nName={root.name}\n")
            with (
                patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=tuple(roots[:2])),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=(roots[2],)),
            ):
                self.assertEqual([theme["name"] for theme in scan_themes()], ["local"])

    def test_resolve_inheritance_chain_returns_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "Parent"
            (parent / "cursors").mkdir(parents=True)
            (parent / "index.theme").write_text("[Icon Theme]\nName=Parent\n")
            child = root / "Child"
            (child / "cursors").mkdir(parents=True)
            (child / "index.theme").write_text("[Icon Theme]\nName=Child\nInherits=Parent\n")
            with (
                patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=(root,)),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=()),
            ):
                chain = resolve_theme_inheritance_chain(child)
            self.assertEqual(chain, [child, parent])

    def test_scalable_cursor_compatibility_generates_cursors_scalable_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Demo"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            source = cursors / "default"
            make_synthetic_xcursor(source, size=16)
            _symlink("default", cursors / "left_ptr")
            original_bytes = source.read_bytes()

            ok, message = ensure_scalable_cursor_theme(theme, "Demo", 16, root / "data")
            self.assertTrue(ok, message)
            generated = root / "data" / "icons" / "Demo" / "cursors_scalable"
            default_meta = json.loads((generated / "default" / "metadata.json").read_text())
            left_ptr_meta = json.loads((generated / "left_ptr" / "metadata.json").read_text())
            self.assertEqual(default_meta, left_ptr_meta)
            self.assertEqual(default_meta[0]["nominal_size"], 16)
            self.assertEqual(default_meta[0]["hotspot_x"], 2)
            self.assertEqual(default_meta[0]["delay"], 50)
            svg_path = generated / "default" / default_meta[0]["filename"]
            self.assertTrue(svg_path.is_file())
            self.assertIn("<svg ", svg_path.read_text(encoding="utf-8"))
            self.assertEqual(source.read_bytes(), original_bytes)

            marker = (generated / ".cursor-shuffle-generated.json").read_text()
            ok_cached, _ = ensure_scalable_cursor_theme(theme, "Demo", 16, root / "data")
            self.assertTrue(ok_cached)
            self.assertEqual((generated / ".cursor-shuffle-generated.json").read_text(), marker)

    def test_linux_apply_theme_updates_default_xresources_gnome_and_hyprland(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_home = root / ".local" / "share"
            config_home = root / ".config"
            icons_dir = data_home / "icons"
            theme = icons_dir / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            make_synthetic_xcursor(theme / "cursors" / "default", size=16)
            (root / ".Xresources").write_text("Xcursor.theme=OldBroken\nXcursor.size=12\nXft.dpi: 96\n")

            backend = LinuxBackend()
            commands: list[list[str]] = []

            def fake_run(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
                commands.append(args)
                if args[:4] == ["gsettings", "set", "org.gnome.desktop.interface", "cursor-theme"]:
                    meta = icons_dir / "Demo" / "cursors_scalable" / "default" / "metadata.json"
                    self.assertTrue(meta.is_file())
                return True, ""

            with (
                patch("cursor_shuffle.platforms.linux.IS_FLATPAK", False),
                patch.object(backend, "HOME", root),
                patch.object(backend, "XDG_CONFIG_HOME", config_home),
                patch.object(backend, "XDG_DATA_HOME", data_home),
                patch.object(backend, "desktop_environment", return_value="gnome"),
                patch.object(backend, "run", side_effect=fake_run),
                patch("cursor_shuffle.platforms.linux.scan_themes", return_value=[{"id": "Demo", "path": str(theme)}]),
                patch("cursor_shuffle.platforms.linux.get_user_theme_dirs", return_value=(icons_dir,)),
                patch("cursor_shuffle.platforms.linux.shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in {"gsettings", "hyprctl", "xrdb"} else None),
                patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig", "DISPLAY": ":0"}),
            ):
                ok, errors = backend.apply_theme("Demo", 16)
                self.assertTrue(ok)
                self.assertEqual(errors, [])
                self.assertEqual(os.environ["XCURSOR_THEME"], "Demo")
                self.assertEqual(os.environ["XCURSOR_SIZE"], "16")

            self.assertIn(["hyprctl", "setcursor", "Demo", "16"], commands)
            self.assertIn(["xrdb", "-merge", str(root / ".Xresources")], commands)
            default_theme = (icons_dir / "default" / "index.theme").read_text(encoding="utf-8")
            self.assertIn("Inherits=Demo", default_theme)
            gtk3 = (config_home / "gtk-3.0" / "settings.ini").read_text(encoding="utf-8")
            self.assertIn("gtk-cursor-theme-name=Demo", gtk3)
            self.assertIn("gtk-cursor-theme-size=16", gtk3)
            xres = (root / ".Xresources").read_text(encoding="utf-8")
            self.assertIn("Xcursor.theme: Demo", xres)
            self.assertIn("Xcursor.size: 16", xres)
            self.assertNotIn("Xcursor.theme=", xres)
            self.assertIn("Xft.dpi: 96", xres)

    def test_generate_mixed_cursor_theme_accepts_display_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            (theme / "cursors" / "default").write_bytes(b"DATA")
            mixed_id, mixed_path = generate_mixed_cursor_theme(
                {"Demo": theme}, {"default": "Demo"}, root / "icons", display_label="Pinned",
            )
            self.assertTrue(mixed_id.startswith("CursorShuffleMixed-"))
            self.assertIn("Name=Cursor Shuffle - Pinned", (mixed_path / "index.theme").read_text(encoding="utf-8"))

    def test_mixed_theme_follows_a_pack_that_was_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Noir White"

            def install(content: bytes, seconds: int) -> None:
                shutil.rmtree(theme, ignore_errors=True)
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
                (theme / "cursors" / "default").write_bytes(content)
                os.utime(theme / "cursors", (seconds, seconds))

            def mix() -> Path:
                return generate_mixed_cursor_theme({theme.name: theme}, {"default": theme.name}, root / "icons")[1]

            install(b"old", 1000)
            old = mix()
            self.assertEqual(mix(), old)
            # Programs split the names of themes at spaces.
            self.assertNotIn(" ", old.name)
            install(b"new", 2000)
            self.assertEqual((mix() / "cursors" / "default").read_bytes(), b"new")

    def test_cleanup_stale_mixed_themes_preserves_active_pinned_and_user_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "icons"
            sources: dict[str, Path] = {}
            for name, data in (("PackA", b"A"), ("PackB", b"B")):
                theme = root / name
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text(
                    f"[Icon Theme]\nName={name}\n", encoding="utf-8"
                )
                (theme / "cursors" / "default").write_bytes(data)
                sources[name] = theme

            _old_id, old_path = generate_mixed_cursor_theme(
                sources, {"default": "PackA"}, output, display_label="Mixed"
            )
            _older_id, older_path = generate_mixed_cursor_theme(
                sources,
                {"default": "PackA", "wait": "PackB"},
                output,
                display_label="Mixed",
            )
            _pinned_id, pinned_path = generate_mixed_cursor_theme(
                sources,
                {"default": "PackA", "pointer": "PackB"},
                output,
                display_label="Pinned",
            )
            _current_id, current_path = generate_mixed_cursor_theme(
                sources, {"default": "PackB"}, output, display_label="Mixed"
            )

            # A reserved-looking prefix alone must not make a user theme
            # eligible for automatic deletion.
            lookalike = output / "CursorShuffleMixed-user-theme"
            (lookalike / "cursors").mkdir(parents=True)
            (lookalike / "index.theme").write_text(
                "[Icon Theme]\nName=My Theme\nX-CursorShuffle-Customized=true\n",
                encoding="utf-8",
            )
            (lookalike / "cursors" / "default").write_bytes(b"user data")

            removed = cleanup_stale_mixed_cursor_themes(output, current_path)

            self.assertEqual(set(removed), {old_path.resolve(), older_path.resolve()})
            self.assertFalse(old_path.exists())
            self.assertFalse(older_path.exists())
            self.assertTrue(current_path.is_dir())
            self.assertTrue(pinned_path.is_dir())
            self.assertTrue(lookalike.is_dir())

    def test_gnome_shortcut_accepts_entry_script_and_cleans_list(self) -> None:
        from cursor_shuffle.platforms import linux as pb

        backend = LinuxBackend()
        calls: list[list[str]] = []

        def fake_run(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
            calls.append(args)
            if args[:3] == ["gsettings", "get", backend.GNOME_MEDIA_SCHEMA]:
                return True, f"['{backend.GNOME_CUSTOM_SLOT}']"
            return True, ""

        with (
            patch("cursor_shuffle.platforms.linux.IS_FLATPAK", False),
            patch("cursor_shuffle.platforms.linux.shutil.which", return_value="/usr/bin/gsettings"),
            patch.object(backend, "run", side_effect=fake_run),
            patch.object(pb, "_backend", return_value=backend),
        ):
            ok_set, _ = pb.register_gnome_custom_shortcut("<Primary><Alt>r", Path("main.py"))
            self.assertTrue(ok_set)
            ok_rm, _ = pb.unregister_gnome_custom_shortcut()
            self.assertTrue(ok_rm)

        self.assertIn(
            ["gsettings", "set", backend.GNOME_MEDIA_SCHEMA, "custom-keybindings", "@as []"],
            calls,
        )

    def test_archive_extraction_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            zpath = tmp_p / "pack.zip"
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr("DemoPack/index.theme", "[Icon Theme]\nName=Demo\n")
                z.writestr("DemoPack/cursors/left_ptr", b"dummy")
            found = extract_themes_safely(zpath, tmp_p / "stage")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].name, "DemoPack")

    def test_tar_links_rejected_without_safe_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            archive = tmp_p / "unsafe.tar"
            outside = tmp_p / "outside"
            with tarfile.open(archive, "w") as tar:
                link = tarfile.TarInfo("DemoPack/cursors")
                link.type = tarfile.SYMTYPE
                link.linkname = str(outside)
                tar.addfile(link)
                payload = b"should not be extracted"
                member = tarfile.TarInfo("DemoPack/cursors/payload")
                member.size = len(payload)
                tar.addfile(member, io.BytesIO(payload))

            with patch("cursor_shuffle.core.archive_safe.tarfile.data_filter", None, create=True):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, tmp_p / "stage")
            self.assertFalse(outside.exists())

    def test_export_rejects_symlink_to_external_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            theme = tmp_p / "DemoPack"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            secret = tmp_p / "secret"
            secret.write_text("private data")
            _symlink(secret, theme / "cursors" / "left_ptr")
            archive = tmp_p / "export.zip"

            with self.assertRaises(ValueError):
                export_theme_zip(theme, archive)
            self.assertFalse(archive.exists())


class MissingRoleTests(unittest.TestCase):
    def test_aliases_and_inherited_roles_are_not_marked_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "Parent"
            child = root / "Child"
            for theme in (parent, child):
                (theme / "cursors").mkdir(parents=True)
            (parent / "index.theme").write_text("[Icon Theme]\nName=Parent\n", encoding="utf-8")
            (child / "index.theme").write_text(
                "[Icon Theme]\nName=Child\nInherits=Parent\n", encoding="utf-8"
            )
            for name in ("left_ptr", "watch", "xterm"):
                (parent / "cursors" / name).write_bytes(b"cursor")
            with patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=(root,)):
                info = load_theme_info(child)
            self.assertIsNotNone(info)
            self.assertTrue(info["missing"])
            self.assertNotIn("default", info["missing_roles"])
            self.assertNotIn("wait", info["missing_roles"])
            self.assertNotIn("text", info["missing_roles"])
            self.assertIn("help", info["missing_roles"])


if __name__ == "__main__":
    unittest.main()
