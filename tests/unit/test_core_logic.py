"""Core regression tests that do not require a Qt runtime."""

from __future__ import annotations

import io
import json
import os
import re
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from cursor_shuffle import APP_VERSION
from cursor_shuffle.app import run_headless_cli
from cursor_shuffle.core.archive_safe import export_theme_zip, extract_themes_safely
from cursor_shuffle.platforms.distro_info import detect_distro
from cursor_shuffle.services.backup import merge_restored_settings
from cursor_shuffle.core.i18n import Translator, tr
from cursor_shuffle.core.randomizer import (
    CANONICAL_ROLES,
    canonical_role_assignments,
    default_settings,
    get_shuffle_pool,
    load_settings_file,
    migrate_triggers,
    next_schedule_time,
    normalize_schedule_times,
    parse_schedule_times,
    plan_mixed_shuffle,
    plan_shuffle,
    save_settings_file,
    seconds_until_next_schedule,
)
from cursor_shuffle.cursors.cursor_customization import (
    create_preview_cursor_theme,
    remove_preview_cursor_themes,
)
from cursor_engines.windows_pack import parse_install_inf
from cursor_shuffle.cursors.xcursor import (
    PREVIEW_THEME_PREFIX,
    find_cursor_file,
    is_preview_theme_id,
    load_theme_info,
    resolve_theme_inheritance_chain,
)

ROOT = Path(__file__).resolve().parents[2]


def _symlink(target, link) -> None:
    """Create a symlink or skip the test where the OS refuses to."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - Windows
        raise unittest.SkipTest(f"symlinks unavailable: {exc}")


class HeadlessCliTests(unittest.TestCase):
    def test_quit_cli_waits_for_running_gui_to_stop(self) -> None:
        send = Mock(side_effect=[(True, "QUIT"), (True, "STATUS"), (False, "")])
        with (
            patch("cursor_shuffle.app.send_ipc_command", send),
            patch("cursor_shuffle.app.time.sleep"),
        ):
            self.assertEqual(run_headless_cli(["--quit"]), 0)
        self.assertEqual(
            [call.args[0] for call in send.call_args_list],
            ["QUIT", "STATUS", "STATUS"],
        )

    def test_quit_cli_is_noop_if_gui_is_not_running(self) -> None:
        send = Mock(return_value=(False, ""))
        with patch("cursor_shuffle.app.send_ipc_command", send):
            self.assertEqual(run_headless_cli(["--quit"]), 0)
        send.assert_called_once_with("QUIT")

    def test_list_triggers_does_not_construct_platform_backend(self) -> None:
        output = io.StringIO()
        with patch(
            "cursor_shuffle.app.get_backend",
            side_effect=AssertionError("backend should stay lazy"),
        ):
            with redirect_stdout(output):
                result = run_headless_cli(["--list-triggers"])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "timer,clicks,schedule,per_role,idle")

    def test_settings_only_commands_never_load_the_platform_backend(self) -> None:
        """--status / --set-triggers must work on a machine without Qt GUI libs."""
        send = Mock(return_value=(False, ""))
        settings = {
            "default_mode": False,
            "active_theme": "Pack",
            "size": 24,
            "shuffle_bag": [],
            "random_enabled": False,
            "shuffle_triggers": [],
        }
        with (
            patch("cursor_shuffle.app.send_ipc_command", send),
            patch("cursor_shuffle.app.load_settings_file", return_value=dict(settings)),
            patch(
                "cursor_shuffle.app.get_backend",
                side_effect=AssertionError("backend should stay lazy"),
            ),
        ):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(run_headless_cli(["--status"]), 0)


class ScheduleTests(unittest.TestCase):
    def test_typed_times_are_normalized(self) -> None:
        for typed, times, wrong in (
            ("18:00, 7:30,18:00", "07:30,18:00", []),
            ("8 12h30;1800 9h 730", "07:30,08:00,09:00,12:30,18:00", []),
            ("8:00, 25:00, noon, 7:5", "08:00", ["25:00", "noon", "7:5"]),
            (" , ", "", []),
        ):
            self.assertEqual(normalize_schedule_times(typed), (times, wrong), typed)

    def test_parser_and_next_day_rollover(self) -> None:
        self.assertEqual(parse_schedule_times("08:00, 18:30,25:99,foo,7:05"), [(7, 5), (8, 0), (18, 30)])
        now = datetime(2026, 1, 1, 23, 50).timestamp()
        self.assertEqual(next_schedule_time(now, "08:00,23:45"), (8, 0))
        seconds = seconds_until_next_schedule(now, "08:00,23:45")
        self.assertIsNotNone(seconds)
        candidate = datetime.fromtimestamp(now + seconds)  # type: ignore[operator]
        self.assertEqual((candidate.day, candidate.hour, candidate.minute), (2, 8, 0))
        self.assertIsNone(next_schedule_time(now, "not-a-time"))

    def test_schedule_accepts_settings_mapping(self) -> None:
        now = datetime(2026, 1, 1, 7, 0).timestamp()
        self.assertEqual(next_schedule_time(now, {"schedule_times": "08:00"}), (8, 0))


class SettingsAndShuffleTests(unittest.TestCase):
    def test_load_clamps_and_sanitizes_new_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({
                "startup_delay_seconds": 999,
                "interval_seconds": 5,
                "per_role_random_percent": 3,
                "auto_cooldown_seconds": -5,
                "idle_minutes": 0,
                "clicks_per_shuffle": 500,
                "pinned_roles": {"pointer": "Pack", "bad": "X"},
                "active_role_assignments": {"wait": "Pack", "bad": "X"},
                "role_bags": {"pointer": ["Pack", 3], "bad": ["X"]},
            }), encoding="utf-8")
            settings = load_settings_file(path)
            self.assertEqual(settings["interval_seconds"], 30)
            self.assertNotIn("startup_delay_seconds", settings)
            self.assertEqual(settings["per_role_random_percent"], 10)
            self.assertEqual(settings["auto_cooldown_seconds"], 0)
            self.assertEqual(settings["idle_minutes"], 1)
            self.assertEqual(settings["clicks_per_shuffle"], 100)
            self.assertEqual(settings["pinned_roles"], {"pointer": "Pack"})
            self.assertEqual(settings["active_role_assignments"], {"wait": "Pack"})
            self.assertEqual(settings["role_bags"], {"pointer": ["Pack"]})
            self.assertEqual(canonical_role_assignments(None), {})

    def test_values_of_a_wrong_type_become_usable(self) -> None:
        defaults = default_settings()
        for wrong in (None, "x", [], {"a": 1}, [None, {}], 10 ** 400, -7, 1.5, True, float("nan"), float("inf")):
            with self.subTest(wrong=wrong), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "settings.json"
                path.write_text(json.dumps(dict.fromkeys(defaults, wrong)), encoding="utf-8")
                settings = load_settings_file(path)
                for key, default in defaults.items():
                    if default is not None:
                        self.assertIsInstance(settings[key], type(default), key)
                self.assertIn(settings["size"], range(16, 65))
                self.assertGreaterEqual(settings["shuffle_click_counter"], 0)
                plan_shuffle([{"id": "A", "user": True}], settings, trigger="timer")
                if wrong is not True:
                    self.assertEqual(settings["shuffle_triggers"], [], "nothing changes the cursor by itself")
                restored = merge_restored_settings(default_settings(), dict.fromkeys(defaults, wrong))
                self.assertEqual(restored["size"], settings["size"])

    def test_a_damaged_file_is_kept_for_the_user(self) -> None:
        for content in (b'{"active_theme": "Mine", ', b"\xff\xfe\x00", b"[1, 2]"):
            with self.subTest(content), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "settings.json"
                path.write_bytes(content)
                settings = load_settings_file(path)
                self.assertEqual(settings, default_settings())
                save_settings_file(settings, path)
                self.assertEqual((Path(tmp) / "settings.damaged.json").read_bytes(), content)
                load_settings_file(path)
                self.assertEqual(len(list(Path(tmp).iterdir())), 2)

    def test_theme_names_that_are_not_utf8_survive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings_file({"active_theme": "caf\udce9"}, path)
            self.assertEqual(load_settings_file(path)["active_theme"], "caf\udce9")

    def test_first_run_defaults_enable_interval_and_per_role(self) -> None:
        """Fresh installs start with timer + per-role triggers already on."""
        defaults = default_settings()
        self.assertEqual(defaults["shuffle_triggers"], ["timer", "per_role"])
        self.assertTrue(defaults["random_enabled"])
        self.assertEqual(defaults["interval_seconds"], 1800)
        self.assertNotIn("interval_minutes", defaults)
        self.assertNotIn("startup_delay_seconds", defaults)
        self.assertEqual(defaults["per_role_random_percent"], 100)
        self.assertTrue(defaults["triggers_migrated"])
        # A missing settings file loads exactly those defaults…
        with tempfile.TemporaryDirectory() as tmp:
            loaded = load_settings_file(Path(tmp) / "settings.json")
            self.assertEqual(loaded["shuffle_triggers"], ["timer", "per_role"])
            self.assertTrue(loaded["random_enabled"])
        # …and trigger migration/normalization keeps them intact.
        cfg = dict(defaults)
        migrate_triggers(cfg)
        self.assertEqual(cfg["shuffle_triggers"], ["timer", "per_role"])
        self.assertTrue(cfg["random_enabled"])
        self.assertNotIn("random_on_start", cfg)

    def test_atomic_save_leaves_no_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings_file({"size": 32}, path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["size"], 32)
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_empty_initialized_pool_does_not_refill(self) -> None:
        themes = [{"id": "A", "user": True}]
        settings = default_settings()
        settings.update(random_included=[], random_included_initialized=True)
        self.assertEqual(get_shuffle_pool(themes, settings), [])
        plan = plan_shuffle(themes, settings, trigger="timer")
        self.assertEqual(plan["reason"], "empty_pool")

    def test_global_click_count_and_automatic_cooldown_are_distinct(self) -> None:
        themes = [{"id": "A", "user": True}, {"id": "B", "user": True}]
        settings = default_settings()
        settings.update(
            random_pool_mode="all", shuffle_triggers=["timer", "clicks"],
            clicks_per_shuffle=2, last_random_at=1000.0,
        )
        counted = plan_shuffle(themes, settings, trigger="click", now=1001.0)
        self.assertEqual(counted["reason"], "counted")
        automatic = plan_shuffle(themes, settings, trigger="timer", now=1001.0)
        self.assertEqual(automatic["reason"], "cooldown")
        forced = plan_shuffle(themes, settings, trigger="force", now=1001.0)
        self.assertTrue(forced["triggered"])

    def test_manual_and_cli_style_requests_never_increment_click_counter(self) -> None:
        themes = [{"id": "A", "user": True}, {"id": "B", "user": True}]
        for trigger in ("manual", "force"):
            settings = default_settings()
            settings.update(
                random_pool_mode="all", shuffle_triggers=["clicks"],
                clicks_per_shuffle=5, shuffle_click_counter=4,
            )
            plan = plan_shuffle(themes, settings, trigger=trigger)
            self.assertTrue(plan["triggered"], trigger)
            self.assertEqual(plan["click_counter"], 0, trigger)

    def test_a_clock_that_was_wrong_does_not_stop_automatic_shuffles(self) -> None:
        settings = default_settings()
        settings.update(random_pool_mode="all", shuffle_triggers=["timer"], last_random_at=9000.0)
        plan = plan_shuffle([{"id": "A", "user": True}], settings, trigger="timer", now=1000.0)
        self.assertTrue(plan["triggered"])

    def test_the_pack_in_use_is_not_drawn_again(self) -> None:
        themes = [{"id": "A", "user": True}, {"id": "B", "user": True}]
        for in_use in ({"active_theme": "A"}, {"active_theme": "CursorShuffle-1", "custom_cursor_base_id": "A"}):
            settings = default_settings()
            # What the last shuffle picked does not matter once another pack was applied.
            settings.update(in_use, random_pool_mode="all", shuffle_triggers=[], last_shuffle_theme_id="B")
            for _ in range(20):
                plan = plan_shuffle(themes, settings, trigger="manual")
                self.assertEqual(plan["choice"]["id"], "B", in_use)

    def test_per_role_low_percent_still_has_base_choice(self) -> None:
        themes = [{"id": letter, "user": True} for letter in "ABCD"]
        settings = default_settings()
        settings.update(
            random_pool_mode="all", shuffle_triggers=["per_role"],
            per_role_random_percent=10,
        )
        plan = plan_shuffle(themes, settings, trigger="timer", now=2000.0)
        self.assertTrue(plan["triggered"])
        self.assertIsNotNone(plan["choice"])
        self.assertEqual(set(plan["role_assignments"]), set(CANONICAL_ROLES))

    def test_mixed_random_ignores_automatic_trigger_rules(self) -> None:
        themes = [
            {"id": "A", "user": True},
            {"id": "B", "user": True},
            {
                "id": "CursorShuffleMixed-old",
                "name": "Cursor Shuffle - Mixed",
                "user": True,
                "customized": True,
            },
        ]
        settings = default_settings()
        settings.update(
            random_pool_mode="all",
            shuffle_triggers=["timer"],
            last_random_at=1000.0,
            auto_cooldown_seconds=600,
            pinned_roles={"pointer": "B"},
            per_role_avoid_last=False,
        )
        plan = plan_mixed_shuffle(themes, settings)
        self.assertTrue(plan["triggered"])
        self.assertEqual(plan["pool_size"], 2)
        self.assertEqual(set(plan["role_assignments"]), set(CANONICAL_ROLES))
        self.assertEqual(plan["role_assignments"]["pointer"], "B")
        self.assertTrue(set(plan["role_assignments"].values()) <= {"A", "B"})

    def test_mixed_random_reports_an_empty_selected_pool(self) -> None:
        settings = default_settings()
        settings.update(random_pool_mode="selected", random_included=[], random_included_initialized=True)
        plan = plan_mixed_shuffle([{"id": "A", "user": True}], settings)
        self.assertFalse(plan["triggered"])
        self.assertEqual(plan["reason"], "empty_pool")


class SystemLanguageTests(unittest.TestCase):
    def _language(self, **variables: str) -> str:
        with patch.dict(os.environ):
            for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
                os.environ.pop(name, None)
            os.environ.update(variables)
            return Translator("auto").lang

    def test_the_variables_count_as_in_other_programs(self) -> None:
        for variables, expected in (
            ({"LANG": "vi_VN.UTF-8"}, "vi"),
            ({"LANG": "vi_VN.UTF-8", "LC_ALL": "en_US.UTF-8"}, "en"),
            ({"LANG": "vi_VN.UTF-8", "LC_MESSAGES": "en_US.UTF-8"}, "en"),
            ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "vi_VN"}, "vi"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "vi:en"}, "vi"),
            ({"LANG": "vi_VN.UTF-8", "LANGUAGE": "en_US:vi"}, "en"),
            ({"LANG": "fr_FR.UTF-8", "LANGUAGE": "fr:vi:en"}, "vi"),
            ({"LANG": "C.UTF-8", "LANGUAGE": "vi"}, "en"),
            ({"LANG": "vie_VN"}, "en"),
        ):
            self.assertEqual(self._language(**variables), expected, variables)

    def test_windows_tells_its_display_language(self) -> None:
        for number, expected in ((0x042A, "vi"), (0x0409, "en"), (0x0411, "en")):
            windll = Mock()
            windll.kernel32.GetUserDefaultUILanguage.return_value = number
            with patch("sys.platform", "win32"), patch("ctypes.windll", windll, create=True):
                self.assertEqual(self._language(), expected)


class InfTests(unittest.TestCase):
    def test_simple_inf_uses_canonical_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "install.inf"
            path.write_text(
                "[Default]\nName=Test Scheme\n[Strings]\nArrow=arrow.cur\nWait=wait.ani\nHand=hand.cur\n",
                encoding="utf-8",
            )
            name, roles = parse_install_inf(path)
            self.assertEqual(name, "Test Scheme")
            self.assertEqual(roles, {"default": "arrow.cur", "wait": "wait.ani", "pointer": "hand.cur"})

    def test_utf16_registry_inf_with_strings_at_bottom(self) -> None:
        content = (
            '[Scheme]\n'
            'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","(Default)",0,"%S_NAME%"\n'
            'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Arrow",0,"%S_ARROW%"\n'
            '[Strings]\nS_NAME="Bottom Theme"\nS_ARROW="Arrow.cur"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "install.inf"
            path.write_bytes(content.encode("utf-16"))
            name, roles = parse_install_inf(path)
            self.assertEqual(name, "Bottom Theme")
            self.assertEqual(roles, {"default": "Arrow.cur"})


class ArchiveTests(unittest.TestCase):
    def test_archive_without_a_theme_is_reported(self) -> None:
        # Returning an empty list left the window with nothing to show.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "docs.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("Pack/index.theme", "[Icon Theme]\n")  # no cursors/
            with self.assertRaises(ValueError) as ctx:
                extract_themes_safely(archive, root / "stage")
            self.assertEqual(str(ctx.exception), tr("err_no_xcursor_theme"))

    def test_archives_within_an_archive_are_pointed_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "collection.zip"
            with zipfile.ZipFile(archive, "w") as output:
                for name in ("themes/Borg.tar.gz", "themes/AMD.TAR.XZ", "themes/readme.txt"):
                    output.writestr(name, b"x")
            with self.assertRaises(ValueError) as ctx:
                extract_themes_safely(archive, root / "stage")
            message = str(ctx.exception)
            self.assertEqual(message, tr("err_nested_archives", count=2, names="AMD.TAR.XZ, Borg.tar.gz"))

    def test_theme_without_index_is_a_theme(self) -> None:
        # Cursor loaders only look for the folder, and some packs have a "cursor.theme" instead.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "pack.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("Transparent/cursors/default", b"Xcur1234")
                output.writestr("Transparent/cursor.theme", b"[Icon Theme]\n")
                output.writestr("website/cursors/arrow.png", b"png")
            found = extract_themes_safely(archive, root / "stage")
            self.assertEqual([theme.name for theme in found], ["Transparent"])
            info = load_theme_info(found[0])
            self.assertEqual((info["name"], info["count"]), ("Transparent", 1))
            (found[0] / "cursors" / "default").unlink()
            self.assertIsNone(load_theme_info(found[0]))

    def test_index_theme_is_read_as_other_programs_do(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, content in (
                ("Child", "\ufeff[Icon Theme]\nName=\nInherits=Missing Parent\n[Desktop Entry]\nName=Wrong\nInherits=X\n"),
                ("Parent", "Name=No section\nInherits=Grand Parent;Missing\n"),
                ("Grand Parent", "[icon theme]\nName=Small letters\n"),
            ):
                (root / name / "cursors").mkdir(parents=True)
                (root / name / "index.theme").write_text(content, encoding="utf-8")
            (root / "Grand Parent" / "cursors" / "help").write_bytes(b"x")
            with (
                patch("cursor_shuffle.cursors.xcursor.get_user_theme_dirs", return_value=(root,)),
                patch("cursor_shuffle.cursors.xcursor.get_system_theme_dirs", return_value=()),
            ):
                names = [load_theme_info(root / name)["name"] for name in ("Child", "Parent", "Grand Parent")]
                self.assertEqual(names, ["Child", "No section", "Small letters"])
                chain = resolve_theme_inheritance_chain(root / "Child")
                self.assertEqual([theme.name for theme in chain], ["Child", "Parent", "Grand Parent"])
                self.assertEqual(find_cursor_file(root / "Child", "help"), root / "Grand Parent" / "cursors" / "help")

    def test_zip_traversal_is_rejected_before_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "evil.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("../escape", b"x")
            with self.assertRaises(ValueError):
                extract_themes_safely(archive, root / "stage")
            self.assertFalse((root / "escape").exists())

    def test_tar_absolute_link_is_rejected_without_data_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "evil.tar"
            with tarfile.open(archive, "w") as output:
                link = tarfile.TarInfo("Demo/cursors/link")
                link.type = tarfile.SYMTYPE
                link.linkname = "/etc/passwd"
                output.addfile(link)
            with patch("cursor_shuffle.core.archive_safe.tarfile.data_filter", None, create=True):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, root / "stage")

    def test_export_rejects_external_link_without_partial_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            secret = root / "secret"
            secret.write_text("private", encoding="utf-8")
            _symlink(secret, theme / "cursors" / "default")
            output = root / "export.zip"
            with self.assertRaises(ValueError):
                export_theme_zip(theme, output)
            self.assertFalse(output.exists())


class MetadataTests(unittest.TestCase):
    def test_version_is_synchronized(self) -> None:
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(APP_VERSION, match.group(1))
        metainfo = ElementTree.parse(ROOT / "data" / "io.github.tx207.cursor-shuffle.metainfo.xml")
        release = metainfo.find("./releases/release")
        self.assertIsNotNone(release)
        self.assertEqual(release.attrib["version"], APP_VERSION)  # type: ignore[union-attr]
        flatpak = (ROOT / "packaging" / "flatpak" / "io.github.tx207.cursor-shuffle.yml").read_text(encoding="utf-8")
        self.assertIn(f"tag: v{APP_VERSION}", flatpak)
        windows_build = (ROOT / "packaging" / "windows" / "build-windows.ps1").read_text(encoding="utf-8")
        # The build script must not carry its own copy of the version: it reads
        # _FALLBACK_VERSION from the package so the installer and the runtime
        # version cannot drift apart.
        self.assertIn("_FALLBACK_VERSION", windows_build)
        self.assertNotIn(APP_VERSION, windows_build)
        installer = (ROOT / "packaging" / "windows" / "installer.nsi").read_text(encoding="utf-8")
        self.assertIn('!error "VERSION is not defined', installer)
        self.assertIn('!error "VI_VERSION is not defined', installer)
        self.assertNotIn(APP_VERSION, installer)
        appimage_build = (ROOT / "packaging" / "linux" / "build-appimage.sh").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b\d+\.\d+\.\d+\b", appimage_build))
        windows_release = (ROOT / ".github" / "workflows" / "release-windows.yml").read_text(encoding="utf-8")
        self.assertIn(f"default: '{APP_VERSION}'", windows_release)
        # Updating a portable copy must stop before anything is registered.
        self.assertLess(
            installer.index('${If} $PortableUpdate == "1"\n        Return'),
            installer.index("WriteRegStr HKCU"),
        )
        self.assertIn('Delete "$INSTDIR\\cursor-shuffle.exe.previous"', installer)
        self.assertIn('RMDir /r "$INSTDIR\\_internal.previous"', installer)
        # An app that is still running keeps its files: no new ones come between
        # them, and a cancelled installation does not remove them.
        move, replace = installer.index("Rename \"$INSTDIR\\_internal\""), installer.index('File /r "${SOURCEDIR}')
        self.assertIn("/SD IDCANCEL IDRETRY MovePayload\n            Abort", installer[move:replace])
        failed = installer.split("Function .onInstFailed", 1)[1].split("FunctionEnd", 1)[0]
        self.assertLess(failed.index('$PayloadMoved != "1"\n        Return'), failed.index("Delete"))
        self.assertIn('Function un.onInit', installer)
        self.assertTrue(installer.startswith("\ufeff"))
        self.assertIn('!include "StrFunc.nsh"', installer)
        self.assertIn('${UnStrStr} $2 $1', installer)
        self.assertIn('settings.json', installer)
        # Uninstall restores the Windows Default cursor automatically: the
        # app's --default reset first, then the same HKCU scheme values
        # deleted directly so a missing/corrupt exe cannot strand the user
        # on a custom cursor pointing at removed files.
        self.assertIn('Restore the Windows default cursor before uninstalling', installer)
        self.assertIn('Khôi phục con trỏ mặc định của Windows', installer)
        self.assertIn('Đã giữ con trỏ tùy chỉnh hiện tại', installer)
        self.assertIn('No: Keep the current custom cursor', installer)
        self.assertNotIn('ms-settings:mouse', installer)
        self.assertIn('cursor-shuffle.exe" --default', installer)
        self.assertIn('--quit', installer)
        self.assertIn('Function un.onUninstSuccess', installer)
        self.assertIn('Your current custom cursor was kept', installer)
        self.assertIn('Windows Default from the Scheme list', installer)
        self.assertIn('/SD IDYES IDYES unInitDone IDNO unKeepCurrent', installer)
        self.assertIn('SystemParametersInfoW(i 0x0057, i 0, p 0, i 3)', installer)
        # Saved settings/themes are kept on uninstall (reinstall resumes them).
        self.assertNotIn('UninstallRemoveData', installer)
        from cursor_shuffle.platforms.windows import CANONICAL_TO_WIN

        for value_name in CANONICAL_TO_WIN.values():
            self.assertIn(
                f'DeleteRegValue HKCU "Control Panel\\Cursors" "{value_name}"',
                installer,
                f"uninstaller must delete cursor value {value_name}",
            )
        self.assertIn('DeleteRegValue HKCU "Control Panel\\Cursors" ""', installer)
        self.assertIn('DeleteRegValue HKCU "Control Panel\\Cursors" "Scheme Source"', installer)
        self.assertIn('DeleteRegValue HKCU "Control Panel\\Cursors\\Schemes" "${APP_NAME}"', installer)

        success_handler = installer.split("Function .onInstSuccess", 1)[1].split("FunctionEnd", 1)[0]
        self.assertIn('cursor-shuffle.exe.previous', success_handler)
        self.assertIn('_internal.previous', success_handler)
        workflow = (ROOT / ".github" / "workflows" / "release-windows.yml").read_text(encoding="utf-8")
        self.assertIn(f"default: '{APP_VERSION}'", workflow)

    def test_detect_distro_identifies_void(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "os-release"
            release.write_text("ID=void\nNAME=Void\n", encoding="utf-8")
            with patch("cursor_shuffle.platforms.distro_info._OS_RELEASE_PATHS", (release,)):
                self.assertEqual(detect_distro().package_manager, "xbps")


if __name__ == "__main__":
    unittest.main()


class DesktopPreviewThemeTests(unittest.TestCase):
    """The desktop preview theme is real enough for Xcursor and disposable."""

    def _make_source(self, root: Path) -> Path:
        source = root / "src" / "cursors" / "left_ptr"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"Xcur" + b"\x00" * 512)
        return source

    def test_every_role_points_at_the_previewed_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_source(root)
            output = root / "icons"

            theme_id, theme_path = create_preview_cursor_theme(
                source, output, inherits="Demo", display_label="left_ptr"
            )
            self.assertTrue(theme_id.startswith(PREVIEW_THEME_PREFIX))
            self.assertTrue(is_preview_theme_id(theme_id))
            self.assertEqual(theme_path, output / theme_id)

            cursors = {path.name for path in (theme_path / "cursors").iterdir()}
            for role in CANONICAL_ROLES:
                self.assertIn(role, cursors, f"missing preview role {role}")
            index = (theme_path / "index.theme").read_text(encoding="utf-8")
            self.assertIn("X-CursorShuffle-Preview=true", index)
            self.assertIn("Inherits=Demo", index)
            self.assertTrue(load_theme_info(theme_path, include_missing=False))
            # Same source cursor reuses the same directory instead of piling up.
            self.assertEqual(
                create_preview_cursor_theme(source, output, inherits="Demo")[0], theme_id
            )

            decoy = output / f"{PREVIEW_THEME_PREFIX}user-kept"
            (decoy / "cursors").mkdir(parents=True)
            (decoy / "index.theme").write_text("[Icon Theme]\nName=Kept\n", encoding="utf-8")

            removed = remove_preview_cursor_themes(output)
            self.assertEqual([path.name for path in removed], [theme_id])
            self.assertTrue(decoy.is_dir(), "only app-generated preview themes may be deleted")

    def test_missing_source_file_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                create_preview_cursor_theme(root / "nope", root / "icons")


class AppearanceTests(unittest.TestCase):
    """The dark/light/corporate/system appearance preference is validated."""

    def test_defaults_to_dark_and_sanitizes(self) -> None:
        from cursor_shuffle.core.randomizer import sanitize_appearance

        self.assertEqual(default_settings()["appearance"], "dark")
        self.assertEqual(sanitize_appearance("light"), "light")
        self.assertEqual(sanitize_appearance("corporate"), "corporate")
        self.assertEqual(sanitize_appearance("CORPORATE"), "corporate")
        self.assertEqual(sanitize_appearance("retro"), "retro")
        self.assertEqual(sanitize_appearance("RETRO"), "retro")
        self.assertEqual(sanitize_appearance("SYSTEM"), "system")
        self.assertEqual(sanitize_appearance("dark"), "dark")
        self.assertEqual(sanitize_appearance("neon"), "dark")
        self.assertEqual(sanitize_appearance(None), "dark")
        self.assertEqual(sanitize_appearance(123), "dark")

    def test_load_settings_sanitizes_stored_appearance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({"appearance": "light"}), encoding="utf-8")
            self.assertEqual(load_settings_file(path)["appearance"], "light")
            path.write_text(json.dumps({"appearance": "corporate"}), encoding="utf-8")
            self.assertEqual(load_settings_file(path)["appearance"], "corporate")
            path.write_text(json.dumps({"appearance": "bogus"}), encoding="utf-8")
            self.assertEqual(load_settings_file(path)["appearance"], "dark")

    def test_sidebar_layout_defaults_to_automatic_and_only_accepts_booleans(self) -> None:
        self.assertIsNone(default_settings()["sidebar_compact"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({"appearance": "light"}), encoding="utf-8")
            self.assertIsNone(load_settings_file(path)["sidebar_compact"])
            for value in (True, False, None):
                with self.subTest(value=value):
                    path.write_text(json.dumps({"sidebar_compact": value}), encoding="utf-8")
                    self.assertIs(load_settings_file(path)["sidebar_compact"], value)
            for value in ("false", 1, 0, [], {}):
                with self.subTest(value=value):
                    path.write_text(json.dumps({"sidebar_compact": value}), encoding="utf-8")
                    self.assertIsNone(load_settings_file(path)["sidebar_compact"])

    def test_appearance_is_a_portable_backup_key(self) -> None:
        from cursor_shuffle.services.backup import (
            PORTABLE_SETTINGS_KEYS,
            merge_restored_settings,
            sanitize_settings_for_backup,
        )

        self.assertIn("appearance", PORTABLE_SETTINGS_KEYS)
        portable = sanitize_settings_for_backup({"appearance": "light", "size": 32})
        self.assertEqual(portable["appearance"], "light")
        portable = sanitize_settings_for_backup({"appearance": "corporate", "size": 32})
        self.assertEqual(portable["appearance"], "corporate")
        merged = merge_restored_settings({"appearance": "dark"}, {"appearance": "light"})
        self.assertEqual(merged["appearance"], "light")
        merged = merge_restored_settings({"appearance": "dark"}, {"appearance": "corporate"})
        self.assertEqual(merged["appearance"], "corporate")
