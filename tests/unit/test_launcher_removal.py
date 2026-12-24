"""The AppImage uninstall flow removes launcher files, never the payload.

The desktop entry, its icon and the autostart entry are created by the
app (AppRun or the launcher toggle), so only those are deleted — plus
settings/cache when the user explicitly asks. The AppImage file and the
imported themes always stay. Flatpak manages its own launcher, so a
sandboxed build must report nothing to remove.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.core.i18n import tr
from cursor_shuffle.platforms.linux import (
    LinuxBackend,
    appimage_launcher_entry,
    remove_appimage_launcher,
)

APP_ID = "io.github.tx207.cursor-shuffle"


class LauncherRemovalTests(unittest.TestCase):
    def _tree(self, root: Path) -> dict[str, Path]:
        """Create the files a running AppImage install has on disk."""
        data_home = root / "share"
        config_home = root / "config"
        cache_home = root / "cache"
        entry = data_home / "applications" / f"{APP_ID}.desktop"
        icon = data_home / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
        autostart = config_home / "autostart" / f"{APP_ID}.desktop"
        config = config_home / "cursor-shuffle"
        cache = cache_home / "cursor-shuffle"
        for path, content in (
            (entry, "[Desktop Entry]\nType=Application\n"),
            (icon, "<svg/>"),
            (autostart, "[Desktop Entry]\n"),
            (config / "settings.json", "{}"),
            (cache / "thumbs.bin", "cache"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        # User data that must survive: an imported theme and the AppImage.
        theme = data_home / "icons" / "SomePack" / "cursors"
        theme.mkdir(parents=True)
        (theme / "default").write_bytes(b"Xcur")
        appimage = root / "Cursor_Shuffle-1.2.0.0-x86_64.AppImage"
        appimage.write_bytes(b"appimage")
        return {
            "root": root,
            "data_home": data_home,
            "config_home": config_home,
            "cache_home": cache_home,
            "entry": entry,
            "icon": icon,
            "autostart": autostart,
            "config": config,
            "cache": cache,
            "theme": data_home / "icons" / "SomePack",
            "appimage": appimage,
        }

    def _stack(self, stack: ExitStack, tree: dict[str, Path], flatpak: bool = False) -> None:
        stack.enter_context(patch("cursor_shuffle.platforms.linux.IS_FLATPAK", flatpak))
        stack.enter_context(patch.object(LinuxBackend, "USER_APP_DESKTOP", tree["entry"]))
        stack.enter_context(patch.object(LinuxBackend, "XDG_DATA_HOME", tree["data_home"]))
        stack.enter_context(patch.object(LinuxBackend, "AUTOSTART_FILE", tree["autostart"]))
        stack.enter_context(patch.object(LinuxBackend, "XDG_CONFIG_HOME", tree["config_home"]))
        stack.enter_context(patch.dict(os.environ, {"XDG_CACHE_HOME": str(tree["cache_home"])}))

    def test_entry_is_reported_only_when_it_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = self._tree(Path(tmp))
            with ExitStack() as stack:
                self._stack(stack, tree)
                self.assertEqual(appimage_launcher_entry(), tree["entry"])
                tree["entry"].unlink()
                self.assertIsNone(appimage_launcher_entry())

        with tempfile.TemporaryDirectory() as tmp:
            tree = self._tree(Path(tmp))
            with ExitStack() as stack:
                self._stack(stack, tree, flatpak=True)
                self.assertIsNone(appimage_launcher_entry())

    def test_removal_deletes_only_what_the_app_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = self._tree(Path(tmp))
            with ExitStack() as stack:
                self._stack(stack, tree)
                ok, message = remove_appimage_launcher(remove_data=True)

            self.assertTrue(ok)
            self.assertEqual(message, tr("uninstall_launcher_done"))
            for gone in ("entry", "icon", "autostart", "config", "cache"):
                self.assertFalse(tree[gone].exists(), f"{gone} should be removed")
            # Payload and library stay exactly where they were.
            self.assertTrue(tree["appimage"].is_file())
            self.assertTrue((tree["theme"] / "cursors" / "default").is_file())

    def test_removal_without_data_keeps_settings_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = self._tree(Path(tmp))
            with ExitStack() as stack:
                self._stack(stack, tree)
                ok, message = remove_appimage_launcher()

            self.assertTrue(ok)
            self.assertEqual(message, tr("uninstall_launcher_done"))
            self.assertFalse(tree["entry"].exists())
            self.assertFalse(tree["icon"].exists())
            self.assertFalse(tree["autostart"].exists())
            self.assertTrue((tree["config"] / "settings.json").is_file())
            self.assertTrue((tree["cache"] / "thumbs.bin").is_file())

    def test_removal_reports_when_there_is_nothing_to_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_home = root / "share"
            config_home = root / "config"
            tree = {
                "entry": data_home / "applications" / f"{APP_ID}.desktop",
                "icon": data_home / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg",
                "autostart": config_home / "autostart" / f"{APP_ID}.desktop",
                "config": config_home / "cursor-shuffle",
                "cache": root / "cache" / "cursor-shuffle",
                "data_home": data_home,
                "config_home": config_home,
                "cache_home": root / "cache",
            }
            with ExitStack() as stack:
                self._stack(stack, tree)
                ok, message = remove_appimage_launcher()
            self.assertFalse(ok)
            self.assertEqual(message, tr("uninstall_launcher_missing"))

    def test_flatpak_never_removes_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = self._tree(Path(tmp))
            with ExitStack() as stack:
                self._stack(stack, tree, flatpak=True)
                ok, message = remove_appimage_launcher(remove_data=True)
            self.assertFalse(ok)
            self.assertEqual(message, tr("launcher_flatpak_managed"))
            self.assertTrue(tree["entry"].is_file())
            self.assertTrue((tree["config"] / "settings.json").is_file())


if __name__ == "__main__":
    unittest.main()
