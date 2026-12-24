"""Linux foreground-window probe: X11/Wayland classification and self-window.

The "Pick active window" button reads the focused window through the platform
backend.  These tests pin the three things that broke it in the real app on
Linux: the ctypes signatures of libX11 (a truncated ``Display*``),
``WM_CLASS`` being read through a symbol ``libX11.so.6`` may not export, and
the Wayland-vs-XWayland classification of a failed probe.
"""

from __future__ import annotations

import ctypes
import os
import unittest
from unittest.mock import patch

import pytest

from cursor_shuffle.core.app_picker import (
    FOREGROUND_NO_WINDOW,
    FOREGROUND_OK,
    FOREGROUND_SELF_WINDOW,
    FOREGROUND_UNAVAILABLE,
    FOREGROUND_WAYLAND_UNSUPPORTED,
)
from cursor_shuffle.platforms import linux as pb


class _FakeX11:
    """Minimal stand-in for the libX11 handle the probe uses."""

    def __init__(self, *, focus: int = 0, props: dict[bytes, tuple[int, object]] | None = None):
        self.focus = focus
        self.props = props or {}
        self.atoms = {name: 100 + index for index, name in enumerate(self.props)}
        self.freed: list[int] = []
        self._buffers: list[object] = []

    def XGetInputFocus(self, _display, focus_ref, _revert_ref):
        focus_ref._obj.value = self.focus
        return 1

    def XInternAtom(self, _display, name, _only_if_exists):
        return self.atoms.get(name, 0)

    def XGetWindowProperty(
        self, _display, _window, atom, _offset, _length, _delete, _req_type,
        actual_type, actual_format, nitems, bytes_after, data_ref,
    ):
        name = next(name for name, value in self.atoms.items() if value == atom)
        fmt, payload = self.props[name]
        if fmt == 8:
            raw = bytes(payload)
            buffer: object = ctypes.create_string_buffer(raw, len(raw) + 1)
        else:
            values = list(payload)
            buffer = (ctypes.c_ulong * len(values))(*values)
        self._buffers.append(buffer)
        ctypes.cast(data_ref, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.cast(
            buffer, ctypes.c_void_p
        )
        actual_type._obj.value = 0
        actual_format._obj.value = fmt
        nitems._obj.value = len(payload)
        bytes_after._obj.value = 0
        return 0

    def XFree(self, pointer):
        self.freed.append(int(ctypes.cast(pointer, ctypes.c_void_p).value or 0))


class X11ProbeSignatureTests(unittest.TestCase):
    def test_display_pointer_is_not_truncated_to_int(self) -> None:
        """ctypes defaults to ``c_int`` returns: a 64-bit Display* loses bits."""
        x11 = pb._open_x11_library()
        if x11 is None:
            pytest.skip("libX11.so.6 is not installed")
        self.assertIs(x11.XOpenDisplay.restype, ctypes.c_void_p)
        self.assertIs(x11.XCloseDisplay.argtypes[0], ctypes.c_void_p)

    def test_probe_only_uses_symbols_every_libx11_exports(self) -> None:
        """``XGetWMClass`` is missing from some libX11 builds; WM_CLASS is a
        property read instead."""
        x11 = pb._open_x11_library()
        if x11 is None:
            pytest.skip("libX11.so.6 is not installed")
        self.assertFalse(hasattr(x11, "XGetWMClass"))
        self.assertTrue(callable(x11.XGetWindowProperty))

    def test_missing_display_returns_no_report_instead_of_raising(self) -> None:
        backend = pb.LinuxBackend.__new__(pb.LinuxBackend)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DISPLAY", None)
            self.assertEqual(backend._x11_foreground_report(), (None, None))


class X11WindowReadTests(unittest.TestCase):
    def test_pointer_root_and_none_mean_nothing_is_focused(self) -> None:
        for raw in (0, 1):
            self.assertEqual(pb._x11_focused_window(_FakeX11(focus=raw), 1), 0)
        self.assertEqual(pb._x11_focused_window(_FakeX11(focus=0x2A00007), 1), 0x2A00007)

    def test_wm_class_uses_the_class_half_of_the_property(self) -> None:
        x11 = _FakeX11(focus=0x2A00007, props={b"WM_CLASS": (8, b"Navigator\0Firefox\0")})
        self.assertEqual(pb._x11_window_class(x11, 1, 0x2A00007), "firefox")
        self.assertEqual(pb._x11_window_pid(x11, 1, 0x2A00007), None)

    def test_net_wm_pid_is_read_as_a_32_bit_property(self) -> None:
        x11 = _FakeX11(focus=0x2A00007, props={b"_NET_WM_PID": (32, [4321])})
        self.assertEqual(pb._x11_window_pid(x11, 1, 0x2A00007), 4321)

    def test_no_focused_window_reports_nothing(self) -> None:
        x11 = _FakeX11(focus=1, props={b"WM_CLASS": (8, b"Navigator\0Firefox\0")})
        self.assertEqual(pb._x11_foreground_window(x11, 1), (None, None))

    def test_foreground_window_returns_class_and_owner_pid(self) -> None:
        x11 = _FakeX11(
            focus=0x2A00007,
            props={b"WM_CLASS": (8, b"Navigator\0Firefox\0"), b"_NET_WM_PID": (32, [4321])},
        )
        self.assertEqual(pb._x11_foreground_window(x11, 1), ("firefox", 4321))


class LinuxForegroundStatusTests(unittest.TestCase):
    def _backend(self) -> pb.LinuxBackend:
        return pb.LinuxBackend.__new__(pb.LinuxBackend)

    def _status(self, report, *, env: dict[str, str], wayland: bool):
        backend = self._backend()
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=wayland),
            patch.object(pb.LinuxBackend, "_x11_foreground_report", return_value=report),
        ):
            return backend.foreground_app_id_status()

    def test_focused_x11_window_is_reported(self) -> None:
        self.assertEqual(
            self._status(("firefox", 4321), env={"DISPLAY": ":0"}, wayland=False),
            ("firefox", FOREGROUND_OK),
        )

    def test_own_window_is_rejected(self) -> None:
        # The picker dialog itself still had the focus: a rule for Cursor
        # Shuffle must never be created from that.
        self.assertEqual(
            self._status(("cursor-shuffle", os.getpid()), env={"DISPLAY": ":0"}, wayland=False),
            (None, FOREGROUND_SELF_WINDOW),
        )
        self.assertEqual(
            self._status(("python3", os.getpid()), env={"DISPLAY": ":0"}, wayland=False),
            (None, FOREGROUND_SELF_WINDOW),
        )

    def test_own_window_without_net_wm_pid_is_rejected_by_class(self) -> None:
        self.assertEqual(
            self._status(("cursor-shuffle", None), env={"DISPLAY": ":0"}, wayland=False),
            (None, FOREGROUND_SELF_WINDOW),
        )

    def test_xwayland_display_on_wayland_is_not_reported_as_no_window(self) -> None:
        # GNOME Wayland keeps DISPLAY set for XWayland, but native windows are
        # invisible to XGetInputFocus: the picker must show its Wayland hint.
        self.assertEqual(
            self._status((None, None), env={"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"}, wayland=True),
            (None, FOREGROUND_WAYLAND_UNSUPPORTED),
        )

    def test_plain_wayland_without_display_is_unsupported(self) -> None:
        self.assertEqual(
            self._status((None, None), env={"WAYLAND_DISPLAY": "wayland-0"}, wayland=True),
            (None, FOREGROUND_WAYLAND_UNSUPPORTED),
        )

    def test_x11_session_without_focus_reports_no_window(self) -> None:
        self.assertEqual(
            self._status((None, None), env={"DISPLAY": ":0"}, wayland=False),
            (None, FOREGROUND_NO_WINDOW),
        )

    def test_headless_session_is_unavailable(self) -> None:
        self.assertEqual(
            self._status((None, None), env={}, wayland=False),
            (None, FOREGROUND_UNAVAILABLE),
        )

    def test_foreground_app_id_hides_own_window(self) -> None:
        backend = self._backend()
        with (
            patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=False),
            patch.object(pb.LinuxBackend, "_x11_foreground_report", return_value=("code", os.getpid())),
        ):
            self.assertIsNone(backend.foreground_app_id())

    def test_hyprland_failure_falls_back_to_the_x11_probe(self) -> None:
        backend = self._backend()
        with (
            patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "abc", "DISPLAY": ":0"}, clear=True),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=True),
            patch.object(pb.LinuxBackend, "_hyprland_foreground_app_id", return_value=None),
            patch.object(pb.LinuxBackend, "_x11_foreground_report", return_value=("firefox", 4321)),
        ):
            self.assertEqual(backend.foreground_app_id_status(), ("firefox", FOREGROUND_OK))

    def test_hyprland_without_xwayland_reports_no_window(self) -> None:
        backend = self._backend()
        with (
            patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "abc"}, clear=True),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=True),
            patch.object(pb.LinuxBackend, "_hyprland_foreground_app_id", return_value=None),
        ):
            self.assertEqual(backend.foreground_app_id_status(), (None, FOREGROUND_NO_WINDOW))

    def test_hyprland_own_window_is_rejected(self) -> None:
        backend = self._backend()
        with (
            patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "abc"}, clear=True),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=True),
            patch.object(
                pb.LinuxBackend, "_hyprland_foreground_app_id", return_value="cursor-shuffle"
            ),
        ):
            self.assertEqual(backend.foreground_app_id_status(), (None, FOREGROUND_SELF_WINDOW))


if __name__ == "__main__":
    unittest.main()
