"""Qt-free tests for Linux/X11 global mouse-click capability and edges."""

from __future__ import annotations

import os
import unittest
from unittest.mock import Mock, patch

from cursor_shuffle.platforms import linux as pb


class LinuxGlobalClickCapabilityTests(unittest.TestCase):
    def _backend(self) -> pb.LinuxBackend:
        return pb.LinuxBackend.__new__(pb.LinuxBackend)

    def _probe(self, *, display: str | None = ":99", wayland: bool = False,
               x11_display: int = 123, flatpak: bool = False):
        x11 = Mock()
        x11.XOpenDisplay.return_value = x11_display
        with (
            patch.dict(os.environ, {"DISPLAY": display or ""}, clear=False),
            patch.object(pb.LinuxBackend, "_is_wayland_session", return_value=wayland),
            patch.object(pb, "IS_FLATPAK", flatpak),
            patch("ctypes.CDLL", return_value=x11) as cdll,
        ):
            if display is None:
                os.environ.pop("DISPLAY", None)
            result = self._backend().can_listen_global_mouse_clicks()
        return result, x11, cdll

    def test_x11_display_is_probed_and_reported(self) -> None:
        result, x11, _ = self._probe()
        self.assertEqual(result, (True, "x11"))
        x11.XOpenDisplay.assert_called_once_with(None)
        x11.XCloseDisplay.assert_called_once_with(123)

    def test_wayland_is_not_mistaken_for_global_x11_input(self) -> None:
        # XWayland isolates X11 clients from native Wayland clients.  A valid
        # DISPLAY alone therefore must not enable the global-click trigger.
        result, _, cdll = self._probe(wayland=True)
        self.assertEqual(result, (False, "wayland"))
        cdll.assert_not_called()

    def test_native_wayland_without_x11_is_disabled(self) -> None:
        result, _, cdll = self._probe(display=None, wayland=True)
        self.assertEqual(result, (False, "wayland"))
        cdll.assert_not_called()

    def test_failed_display_connection_is_not_reported_as_supported(self) -> None:
        result, x11, _ = self._probe(x11_display=0)
        self.assertEqual(result, (False, "unavailable"))
        x11.XCloseDisplay.assert_not_called()

    def test_flatpak_can_use_an_accessible_x11_socket(self) -> None:
        result, _, _ = self._probe(flatpak=True)
        self.assertEqual(result, (True, "x11"))


class _StopAfterQueries:
    def __init__(self, count: int) -> None:
        self.count = count
        self.waits = 0

    def is_set(self) -> bool:
        return self.waits >= self.count

    def wait(self, _timeout: float) -> bool:
        self.waits += 1
        return self.is_set()


class LinuxGlobalClickEdgeTests(unittest.TestCase):
    def _run_masks(self, masks: list[int], on_click: Mock | None = None) -> Mock:
        x11 = Mock()
        x11.XOpenDisplay.return_value = 123
        x11.XDefaultRootWindow.return_value = 1

        def query_pointer(*args):
            # XQueryPointer's final argument is the button-mask pointer.
            args[-1]._obj.value = masks[query_pointer.index]
            query_pointer.index += 1
            return 1

        query_pointer.index = 0
        x11.XQueryPointer.side_effect = query_pointer
        on_click = on_click or Mock()
        listener = pb.GlobalMouseClickListener(on_click)
        with patch("ctypes.CDLL", return_value=x11):
            listener._run(_StopAfterQueries(len(masks)))
        x11.XCloseDisplay.assert_called_once_with(123)
        return on_click

    def test_only_a_fresh_button_edge_emits_a_click(self) -> None:
        on_click = self._run_masks([0, 0x100, 0x100, 0, 0x100, 0, 0x200])
        self.assertEqual(on_click.call_count, 3)

    def test_button_held_at_startup_is_ignored_until_released(self) -> None:
        on_click = self._run_masks([0x100, 0x100, 0, 0x100, 0])
        self.assertEqual(on_click.call_count, 1)

    def test_a_second_button_can_be_pressed_while_another_is_held(self) -> None:
        on_click = self._run_masks([0x100, 0x300, 0x300, 0])
        self.assertEqual(on_click.call_count, 1)

    def test_callback_exception_does_not_stop_the_listener(self) -> None:
        on_click = Mock(side_effect=[RuntimeError("UI gone"), None])
        self._run_masks([0, 0x100, 0, 0x200, 0], on_click)
        self.assertEqual(on_click.call_count, 2)


if __name__ == "__main__":
    unittest.main()
