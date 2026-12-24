"""Windows cursor registry and Win32 refresh tests.

These tests deliberately live outside the Qt integration module: the backend
can be exercised on a headless Linux build with mocks, while the real Win32
tests run on Windows without requiring a GUI.
"""

from __future__ import annotations

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cursor_shuffle.platforms.windows as windows_platform
from cursor_shuffle.platforms.windows import CANONICAL_TO_WIN, WindowsBackend


class _FakeRegistryKey:
    def __init__(self, access: int) -> None:
        self.access = access

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None


class _FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002

    def __init__(self, values: set[str]) -> None:
        self.values = values
        self.deleted: list[str] = []

    def OpenKey(self, _root, _path, _reserved=0, access=KEY_READ):
        return _FakeRegistryKey(access)

    def DeleteValue(self, key, name: str) -> None:
        # Windows refuses to delete through a handle without write access.
        if not key.access & self.KEY_SET_VALUE:
            raise PermissionError(5, "Access is denied")
        if name not in self.values:
            raise FileNotFoundError(name)
        self.values.remove(name)
        self.deleted.append(name)


class WindowsDefaultResetTests(unittest.TestCase):
    def test_reset_deletes_only_cursor_scheme_values_and_refreshes(self) -> None:
        fake = _FakeWinreg(
            set(CANONICAL_TO_WIN.values())
            | {"", "Scheme Source", "CursorBaseSize", "Unrelated"}
        )
        backend = WindowsBackend.__new__(WindowsBackend)
        with (
            patch.object(windows_platform, "winreg", fake),
            patch.object(WindowsBackend, "_refresh_cursors") as refresh,
        ):
            ok, errors = backend.reset_to_default()
        self.assertTrue(ok, errors)
        self.assertEqual(errors, [])
        self.assertEqual(fake.values, {"Unrelated", "CursorBaseSize"})
        self.assertNotIn("CursorBaseSize", fake.deleted)
        self.assertIn("Arrow", fake.deleted)
        self.assertIn("", fake.deleted)
        self.assertIn("Scheme Source", fake.deleted)
        for value_name in CANONICAL_TO_WIN.values():
            self.assertIn(value_name, fake.deleted)
        refresh.assert_called_once_with()


class _MemoryKey(_FakeRegistryKey):
    def __init__(self, path: str) -> None:
        super().__init__(0)
        self.path = path


class _MemoryWinreg:
    """The few ``winreg`` calls apply and reset make, over dictionaries."""

    HKEY_CURRENT_USER = object()
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, tuple[object, int]]] = {}

    def CreateKey(self, _root, path: str) -> _MemoryKey:
        self.keys.setdefault(path, {})
        return _MemoryKey(path)

    def OpenKey(self, _root, path: str, _reserved=0, _access=0) -> _MemoryKey:
        if path not in self.keys:
            raise FileNotFoundError(path)
        return _MemoryKey(path)

    def SetValueEx(self, key, name: str, _reserved, kind: int, value) -> None:
        self.keys[key.path][name] = (value, kind)

    def QueryValueEx(self, key, name: str) -> tuple[object, int]:
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        return self.keys[key.path][name]

    def DeleteValue(self, key, name: str) -> None:
        if self.keys[key.path].pop(name, None) is None:
            raise FileNotFoundError(name)


APPLY_TEST_KEY = r"Software\cursor-shuffle-apply-tests"


def _check_apply_then_reset(case: unittest.TestCase, registry) -> None:
    """Apply a theme through ``registry``, read it back, then reset it."""

    def read(path: str, name: str) -> tuple[object, int]:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, path) as key:
            return registry.QueryValueEx(key, name)

    with tempfile.TemporaryDirectory() as tmp:
        cursors = Path(tmp) / "Demo" / "cursors"
        cursors.mkdir(parents=True)
        for name in ("default.cur", "wait.ani", "pin.cur"):
            (cursors / name).write_bytes(b"cursor")
        backend = WindowsBackend.__new__(WindowsBackend)
        backend._theme_dir = Path(tmp)
        arrow = str((cursors / "default.cur").resolve())
        with (
            patch.object(windows_platform, "winreg", registry),
            patch.object(windows_platform, "CURSOR_REGISTRY_KEY", APPLY_TEST_KEY),
            patch.object(WindowsBackend, "_refresh_cursors") as refresh,
        ):
            case.assertEqual(backend.apply_theme("Demo", 32), (True, []))
            refresh.assert_called_once_with(32)

            expected = {name: arrow for name in CANONICAL_TO_WIN.values()}
            expected["Wait"] = str((cursors / "wait.ani").resolve())
            expected["Pin"] = str((cursors / "pin.cur").resolve())
            expected["Person"] = ""  # not in the theme: Windows keeps its own
            for name, value in expected.items():
                case.assertEqual(read(APPLY_TEST_KEY, name), (value, registry.REG_SZ), name)
            case.assertEqual(read(APPLY_TEST_KEY, ""), ("Cursor Shuffle", registry.REG_SZ))
            case.assertEqual(read(APPLY_TEST_KEY, "Scheme Source"), (1, registry.REG_DWORD))
            case.assertEqual(read(APPLY_TEST_KEY, "CursorBaseSize"), (32, registry.REG_DWORD))

            scheme, _kind = read(APPLY_TEST_KEY + "\\Schemes", "Cursor Shuffle")
            order = (
                "Arrow Help AppStarting Wait Crosshair IBeam NWPen No SizeNS SizeWE "
                "SizeNWSE SizeNESW SizeAll UpArrow Hand Pin Person"
            ).split()
            case.assertEqual(scheme.split(","), [expected[name] for name in order])

            case.assertEqual(backend.reset_to_default(), (True, []))
            refresh.assert_called_with()
            case.assertEqual(read(APPLY_TEST_KEY, "CursorBaseSize"), (32, registry.REG_DWORD))
            for path, name in (
                (APPLY_TEST_KEY, "Pin"),
                (APPLY_TEST_KEY + "\\Schemes", "Cursor Shuffle"),
            ):
                with case.assertRaises(FileNotFoundError):
                    read(path, name)


class WindowsApplyTests(unittest.TestCase):
    def test_apply_saves_a_scheme_with_every_pointer_and_reset_removes_it(self) -> None:
        _check_apply_then_reset(self, _MemoryWinreg())


class WindowsCursorRefreshTests(unittest.TestCase):
    def test_size_and_scheme_reload_are_separate_win32_calls(self) -> None:
        calls = []

        def system_parameters_info(action, param, value, flags):
            calls.append((action, param, value, flags))
            return 1

        user32 = SimpleNamespace(
            SystemParametersInfoW=Mock(side_effect=system_parameters_info)
        )
        backend = WindowsBackend.__new__(WindowsBackend)
        with patch.object(
            windows_platform.ctypes,
            "windll",
            SimpleNamespace(user32=user32),
            create=True,
        ):
            backend._refresh_cursors(48)

        self.assertEqual([call[0] for call in calls], [0x2029, 0x0057])
        self.assertEqual(calls[0][2].value, 48)
        self.assertIsNone(calls[1][2])
        self.assertTrue(all(call[3] == 3 for call in calls))

    def test_a_failed_win32_call_is_not_silently_ignored(self) -> None:
        user32 = SimpleNamespace(SystemParametersInfoW=Mock(return_value=0))
        backend = WindowsBackend.__new__(WindowsBackend)
        with (
            patch.object(
                windows_platform.ctypes,
                "windll",
                SimpleNamespace(user32=user32),
                create=True,
            ),
            patch.object(
                windows_platform.ctypes, "get_last_error", return_value=5, create=True
            ),
        ):
            with self.assertRaises(OSError):
                backend._refresh_cursors(32)


class WindowsIdleTimeTests(unittest.TestCase):
    def test_idle_time_reads_the_kernel_tick_and_survives_wraparound(self) -> None:
        def last_input(pointer) -> int:
            pointer._obj.dwTime = 0xFFFFFFFF - 999  # 1 s before the counter wrapped
            return 1

        windll = SimpleNamespace(
            user32=SimpleNamespace(GetLastInputInfo=Mock(side_effect=last_input)),
            kernel32=SimpleNamespace(GetTickCount=Mock(return_value=4000)),
        )
        with patch.object(windows_platform.ctypes, "windll", windll, create=True):
            seconds = WindowsBackend.__new__(WindowsBackend).idle_seconds()
        self.assertEqual(seconds, 5.0)


class WindowsGlobalClickListenerTests(unittest.TestCase):
    """Qt-free tests for the Win32 polling listener's event semantics."""

    def test_only_new_button_edges_emit_clicks(self) -> None:
        on_click = Mock()
        listener = windows_platform.GlobalMouseClickListener(on_click)

        class StopAfterFourWaits:
            def __init__(self) -> None:
                self.waits = 0

            def is_set(self) -> bool:
                return self.waits >= 4

            def wait(self, _timeout: float) -> bool:
                self.waits += 1
                return self.is_set()

        with (
            patch.object(listener, "_win32", return_value=(Mock(), Mock())),
            patch.object(listener, "_button_mask", side_effect=[0, 1, 1, 0, 1]),
            patch.object(listener, "_own_app_click", return_value=False),
        ):
            listener._run(StopAfterFourWaits())
        self.assertEqual(on_click.call_count, 2)

    def test_clicks_over_the_apps_own_windows_are_filtered(self) -> None:
        user32 = Mock()
        user32.GetCursorPos.return_value = 1
        user32.WindowFromPoint.return_value = 123

        def process_id(_hwnd, output) -> int:
            output._obj.value = 42
            return 1

        user32.GetWindowThreadProcessId.side_effect = process_id
        kernel32 = Mock()
        kernel32.GetCurrentProcessId.return_value = 42
        self.assertTrue(windows_platform.GlobalMouseClickListener._own_app_click(user32, kernel32))
        kernel32.GetCurrentProcessId.return_value = 43
        self.assertFalse(windows_platform.GlobalMouseClickListener._own_app_click(user32, kernel32))

    def test_windows_backend_reports_global_click_capability(self) -> None:
        backend = WindowsBackend.__new__(WindowsBackend)
        self.assertEqual(backend.can_listen_global_mouse_clicks(), (True, "windows"))


@unittest.skipUnless(sys.platform == "win32", "needs the real Win32 API")
class RealWindowsTests(unittest.TestCase):
    """The same calls against real Windows; registry tests use throwaway keys."""

    KEY = r"Software\cursor-shuffle-tests"

    def test_reset_preserves_cursor_base_size_and_unrelated_values(self) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            for name in ("Arrow", "", "Unrelated"):
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, "x")
            winreg.SetValueEx(key, "CursorBaseSize", 0, winreg.REG_DWORD, 48)
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        with (
            patch.object(windows_platform, "CURSOR_REGISTRY_KEY", self.KEY),
            patch.object(WindowsBackend, "_refresh_cursors"),
        ):
            ok, errors = WindowsBackend.__new__(WindowsBackend).reset_to_default()
        self.assertEqual(errors, [])
        self.assertTrue(ok)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            names = {
                winreg.EnumValue(key, i)[0]
                for i in range(winreg.QueryInfoKey(key)[1])
            }
            self.assertEqual(winreg.QueryValueEx(key, "CursorBaseSize")[0], 48)
        self.assertEqual(names, {"Unrelated", "CursorBaseSize"})

    def test_apply_and_reset_round_trip(self) -> None:
        import winreg

        def remove_keys() -> None:
            for path in (APPLY_TEST_KEY + "\\Schemes", APPLY_TEST_KEY):
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)

        self.addCleanup(remove_keys)
        _check_apply_then_reset(self, winreg)

    def test_autostart_can_be_enabled_and_disabled(self) -> None:
        import winreg

        winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY).Close()
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        backend = WindowsBackend.__new__(WindowsBackend)
        with patch.object(windows_platform, "USER_RUN_KEY", self.KEY):
            for enabled in (True, False, False):
                ok, message = backend.set_autostart_enabled(enabled)
                self.assertTrue(ok, message)
                self.assertEqual(backend.is_autostart_enabled(), enabled)

    def test_idle_time_is_available(self) -> None:
        seconds = WindowsBackend.__new__(WindowsBackend).idle_seconds()
        self.assertIsNotNone(seconds)
        self.assertGreaterEqual(seconds, 0.0)


if __name__ == "__main__":
    unittest.main()
