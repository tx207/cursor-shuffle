"""Windows foreground probe: own-window rejection and status reporting.

The picker dialog is the foreground window until the user switches away, so
``GetForegroundWindow`` used to hand back Cursor Shuffle's own executable and
create a rule for the app itself.
"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cursor_shuffle.platforms.windows as wp
from cursor_shuffle.core.app_picker import (
    FOREGROUND_NO_WINDOW,
    FOREGROUND_OK,
    FOREGROUND_SELF_WINDOW,
)


class _FakeUser32:
    def __init__(self, hwnd: int, pid: int, class_name: str) -> None:
        self.hwnd = hwnd
        self.pid = pid
        self.class_name = class_name

    def GetForegroundWindow(self):
        return self.hwnd

    def GetWindowThreadProcessId(self, _hwnd, pid_ref):
        pid_ref._obj.value = self.pid
        return 1

    def GetClassNameW(self, _hwnd, buffer, _size):
        buffer.value = self.class_name
        return 1


class _FakeKernel32:
    def __init__(self, image_name: str | None = None) -> None:
        self.image_name = image_name

    def OpenProcess(self, _access, _inherit, _pid):
        return 1 if self.image_name else 0

    def QueryFullProcessImageNameW(self, _handle, _flags, buffer, size_ref):
        buffer.value = self.image_name or ""
        size_ref._obj.value = len(buffer.value)
        return 1

    def CloseHandle(self, _handle):
        return 1


class Win32ForegroundWindowTests(unittest.TestCase):
    def _probe(self, *, pid: int, class_name: str, image_name: str | None):
        windll = SimpleNamespace(
            user32=_FakeUser32(4242, pid, class_name),
            kernel32=_FakeKernel32(image_name),
        )
        with patch("ctypes.windll", windll, create=True):
            return wp._win32_foreground_window()

    def test_own_window_is_flagged_as_self(self) -> None:
        app_id, pid, is_self = self._probe(
            pid=os.getpid(), class_name="Cursor Shuffle", image_name="C:/Apps/cursor-shuffle.exe"
        )
        self.assertEqual(app_id, "cursor-shuffle")
        self.assertEqual(pid, os.getpid())
        self.assertTrue(is_self)

    def test_another_app_is_not_self(self) -> None:
        app_id, pid, is_self = self._probe(
            pid=4321, class_name="Chrome_WidgetWin_1", image_name="C:/Apps/Code.exe"
        )
        self.assertEqual(app_id, "code")
        self.assertEqual(pid, 4321)
        self.assertFalse(is_self)

    def test_window_class_is_the_fallback_identifier(self) -> None:
        app_id, _pid, is_self = self._probe(pid=4321, class_name="SunAwtFrame", image_name=None)
        self.assertEqual(app_id, "sunawtframe")
        self.assertFalse(is_self)

    def test_no_foreground_window_reports_nothing(self) -> None:
        windll = SimpleNamespace(
            user32=_FakeUser32(0, 0, ""), kernel32=_FakeKernel32(None)
        )
        with patch("ctypes.windll", windll, create=True):
            self.assertEqual(wp._win32_foreground_window(), (None, None, False))


class WindowsForegroundStatusTests(unittest.TestCase):
    def _status(self, report):
        with patch.object(wp, "_win32_foreground_window", return_value=report):
            return wp.WindowsBackend().foreground_app_id_status()

    def test_focused_app_is_reported(self) -> None:
        self.assertEqual(self._status(("code", 4321, False)), ("code", FOREGROUND_OK))

    def test_own_executable_is_rejected_by_pid(self) -> None:
        self.assertEqual(
            self._status(("python", os.getpid(), True)), (None, FOREGROUND_SELF_WINDOW)
        )

    def test_own_executable_is_rejected_by_name(self) -> None:
        self.assertEqual(
            self._status(("cursor-shuffle", None, False)), (None, FOREGROUND_SELF_WINDOW)
        )

    def test_nothing_focused_reports_no_window(self) -> None:
        self.assertEqual(self._status((None, None, False)), (None, FOREGROUND_NO_WINDOW))

    def test_foreground_app_id_hides_own_window(self) -> None:
        with patch.object(wp, "_win32_foreground_window", return_value=("code", os.getpid(), True)):
            self.assertIsNone(wp.WindowsBackend().foreground_app_id())
        with patch.object(wp, "_win32_foreground_window", return_value=("code", 4321, False)):
            self.assertEqual(wp.WindowsBackend().foreground_app_id(), "code")


if __name__ == "__main__":
    unittest.main()
