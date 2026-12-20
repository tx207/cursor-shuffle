"""First-run shuffle pool seeding, shared by the GUI and the headless CLI."""

from __future__ import annotations

import unittest

from cursor_shuffle.randomizer import (
    default_settings,
    ensure_pool_initialized,
    get_shuffle_pool,
)


def _theme(theme_id: str, *, user: bool = True, generated: bool = False) -> dict:
    record = {"id": theme_id, "name": theme_id, "user": user, "path": f"/tmp/{theme_id}"}
    if generated:
        record["generated"] = True
    return record


class PoolInitializationTests(unittest.TestCase):
    def test_first_run_seeds_user_themes(self) -> None:
        settings = default_settings()
        themes = [
            _theme("User1"),
            _theme("User2"),
            _theme("System", user=False),
        ]
        self.assertTrue(ensure_pool_initialized(settings, themes))
        self.assertEqual(settings["random_included"], ["User1", "User2"])
        self.assertTrue(settings["random_included_initialized"])
        self.assertEqual(
            [theme["id"] for theme in get_shuffle_pool(themes, settings)],
            ["User1", "User2"],
        )

    def test_first_run_without_user_themes_falls_back_to_all(self) -> None:
        settings = default_settings()
        themes = [_theme("System", user=False)]
        self.assertTrue(ensure_pool_initialized(settings, themes))
        self.assertEqual(settings["random_included"], ["System"])

    def test_generated_packs_are_never_seeded(self) -> None:
        settings = default_settings()
        themes = [_theme("User1"), _theme("CursorShuffleMixed-abc", generated=True)]
        ensure_pool_initialized(settings, themes)
        self.assertEqual(settings["random_included"], ["User1"])

    def test_initialized_pool_is_left_alone(self) -> None:
        settings = default_settings()
        settings.update(random_included_initialized=True, random_included=[])
        themes = [_theme("User1")]
        self.assertFalse(ensure_pool_initialized(settings, themes))
        self.assertEqual(settings["random_included"], [])
        # A deliberately cleared pool stays cleared.
        self.assertEqual(get_shuffle_pool(themes, settings), [])

    def test_seeding_is_idempotent(self) -> None:
        settings = default_settings()
        themes = [_theme("User1")]
        ensure_pool_initialized(settings, themes)
        settings["random_included"] = []
        self.assertFalse(ensure_pool_initialized(settings, themes))
        self.assertEqual(settings["random_included"], [])


if __name__ == "__main__":
    unittest.main()
