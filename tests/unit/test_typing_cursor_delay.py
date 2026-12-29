"""Settings behind hide-while-typing and shake-to-locate (Qt-free)."""

from __future__ import annotations

import math
import unittest

from cursor_shuffle.core.randomizer import (
    TYPING_CURSOR_DELAY_DEFAULT_MS,
    TYPING_CURSOR_DELAY_MAX_MS,
    TYPING_CURSOR_DELAY_MIN_MS,
    default_settings,
    sanitize_settings,
    sanitize_typing_cursor_delay_ms,
)


class TypingCursorDelayTests(unittest.TestCase):
    def test_defaults_turn_both_gestures_on(self) -> None:
        settings = default_settings()
        self.assertIs(settings["hide_cursor_while_typing"], True)
        self.assertIs(settings["shake_cursor_enlarge"], True)
        self.assertEqual(settings["typing_cursor_delay_ms"], TYPING_CURSOR_DELAY_DEFAULT_MS)

    def test_delay_is_clamped_to_the_supported_range(self) -> None:
        self.assertEqual(sanitize_typing_cursor_delay_ms(0), TYPING_CURSOR_DELAY_MIN_MS)
        self.assertEqual(sanitize_typing_cursor_delay_ms(100), TYPING_CURSOR_DELAY_MIN_MS)
        self.assertEqual(sanitize_typing_cursor_delay_ms(999_999), TYPING_CURSOR_DELAY_MAX_MS)
        self.assertEqual(sanitize_typing_cursor_delay_ms(2000), 2000)
        self.assertEqual(sanitize_typing_cursor_delay_ms(1500.6), 1501)

    def test_delay_falls_back_to_the_default_when_unusable(self) -> None:
        for value in (None, "soon", math.inf, math.nan, object()):
            with self.subTest(value=repr(value)):
                self.assertEqual(
                    sanitize_typing_cursor_delay_ms(value), TYPING_CURSOR_DELAY_DEFAULT_MS
                )

    def test_sanitize_settings_repairs_the_gesture_keys(self) -> None:
        settings = default_settings()
        settings.update(
            {
                "hide_cursor_while_typing": 0,
                "shake_cursor_enlarge": "yes",
                "typing_cursor_delay_ms": 10,
            }
        )
        sanitize_settings(settings)
        self.assertIs(settings["hide_cursor_while_typing"], False)
        # A non-boolean cannot be trusted, so the gesture returns to its default (on).
        self.assertIs(settings["shake_cursor_enlarge"], True)
        self.assertEqual(settings["typing_cursor_delay_ms"], TYPING_CURSOR_DELAY_MIN_MS)


if __name__ == "__main__":
    unittest.main()
