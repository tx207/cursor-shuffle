"""Pack folders in the library: grouping, collapsing, search and ungrouping."""

from __future__ import annotations

from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from cursor_shuffle.ui.components.library_list import ROLE_FOLDER, ROLE_ID, ROLE_MIXED, ROLE_NODE_ID
from test_pool_and_mixed_ui import UI, _WindowTestCase


class PackFolderTests(_WindowTestCase):
    def _settings_tree(self) -> list[dict]:
        return self.window.settings["pack_folders"]["children"]

    def _folder_id(self, name: str) -> str:
        return next(node["id"] for node in self._settings_tree() if node.get("name") == name)

    def _create_folder(self, name: str) -> str:
        with patch(UI + "main_window.QInputDialog.getText", return_value=(name, True)):
            self.window._new_folder()
        return self._folder_id(name)

    def _rows(self) -> list:
        return [self.window.list.item(i) for i in range(self.window.list.count())]

    def _visible_pack_ids(self) -> list[str]:
        """Visible pack rows, without the pinned Mixed row."""
        return [
            str(item.data(ROLE_ID))
            for item in self._rows()
            if item.data(ROLE_ID) and not item.isHidden() and not item.data(ROLE_MIXED)
        ]

    def _node(self, node_id: str) -> dict:
        return next(node for node in self._settings_tree() if node.get("id") == node_id)

    def _folder_row(self, folder_id: str):
        return next(item for item in self._rows() if item.data(ROLE_FOLDER) and item.data(ROLE_NODE_ID) == folder_id)

    def test_a_new_folder_takes_a_pack_and_hides_it_when_collapsed(self) -> None:
        folder = self._create_folder("Favorites")
        self.window._on_pack_dropped("A", "into", folder)

        self.assertEqual(self._node(folder)["children"], [{"kind": "item", "id": "A"}])
        self.assertIn("A", self._visible_pack_ids())

        self.window._on_folder_toggled(folder)
        self.assertNotIn("A", self._visible_pack_ids())
        self.assertIn("B", self._visible_pack_ids())
        self.assertTrue(self._node(folder)["collapsed"])

        self.window._on_folder_toggled(folder)
        self.assertIn("A", self._visible_pack_ids())

    def test_search_finds_a_pack_inside_a_collapsed_folder(self) -> None:
        folder = self._create_folder("Hidden")
        self.window._on_pack_dropped("B", "into", folder)
        self.window._on_folder_toggled(folder)
        self.assertNotIn("B", self._visible_pack_ids())

        self.window.filter_themes("b")

        self.assertEqual(self._visible_pack_ids(), ["B"])
        self.assertFalse(self._folder_row(folder).isHidden())

    def test_a_folder_without_a_match_is_hidden_while_searching(self) -> None:
        folder = self._create_folder("Only A")
        self.window._on_pack_dropped("A", "into", folder)

        self.window.filter_themes("c")

        self.assertEqual(self._visible_pack_ids(), ["C"])
        self.assertTrue(self._folder_row(folder).isHidden())

    def test_ungrouping_keeps_the_packs_at_the_top_level(self) -> None:
        folder = self._create_folder("Temporary")
        self.window._on_pack_dropped("A", "into", folder)

        self.window._ungroup_folder(folder)

        ids = [node.get("id") for node in self._settings_tree()]
        self.assertNotIn(folder, ids)
        self.assertIn({"kind": "item", "id": "A"}, self._settings_tree())
        self.assertIn("A", self._visible_pack_ids())

    def test_dropping_before_a_pack_places_it_next_to_that_pack(self) -> None:
        self.window._on_pack_dropped("C", "before", "A")

        pack_order = [item.data(ROLE_ID) for item in self._rows() if item.data(ROLE_ID)]
        self.assertEqual(pack_order.index("C") + 1, pack_order.index("A"))

    def test_a_folder_header_never_becomes_the_selected_pack(self) -> None:
        folder = self._create_folder("Header")
        folder_item = self._folder_row(folder)

        pack_before = self.window.selected()["id"]

        self.window._on_library_selection_changed(folder_item, None)

        self.assertEqual(self.window.selected()["id"], pack_before)
        self.assertNotEqual(self.window.list.currentItem(), folder_item)

    def test_a_pack_cannot_be_dropped_into_itself(self) -> None:
        folder = self._create_folder("Loop")
        self.window._on_pack_dropped("A", "into", folder)
        before = self._settings_tree()

        self.window._on_pack_dropped(folder, "into", folder)

        self.assertEqual(self._settings_tree(), before)

    def test_ids_of_packs_that_no_longer_exist_are_pruned(self) -> None:
        self.window.settings["pack_folders"] = {
            "version": 1,
            "children": [{"kind": "item", "id": "GONE"}, {"kind": "item", "id": "A"}],
        }

        self.window._fill_library_rows()

        self.assertEqual(
            [node["id"] for node in self._settings_tree()], ["A", "B", "C", "S"]
        )
        self.assertTrue(all(item.data(ROLE_ID) != "GONE" for item in self._rows()))

    def test_an_ipc_caller_changes_folders_and_the_window_follows(self) -> None:
        from cursor_engines.service import handle_engine_request

        reply = handle_engine_request(
            {"id": 1, "action": "pack_folders.create", "params": {"name": "From IPC", "with_item": "A"}},
            self.window._engine_context(),
        )
        self.assertTrue(reply["ok"], reply)
        folder = reply["result"]["folder_id"]

        self.assertEqual(self._node(folder)["children"], [{"kind": "item", "id": "A"}])
        self.assertFalse(self._folder_row(folder).isHidden())
        self.assertIn("A", self._visible_pack_ids())  # new folders start open

    def test_the_default_folder_is_listed_and_opening_a_folder_reveals_its_header(self) -> None:
        from cursor_engines.folder_tree import DEFAULT_FOLDER_ID

        self.assertTrue(self._folder_row(DEFAULT_FOLDER_ID) is not None)
        self.window._on_folder_toggled(DEFAULT_FOLDER_ID)  # open -> closed
        with patch.object(self.window.list, "scrollToItem") as scroll:
            self.window._on_folder_toggled(DEFAULT_FOLDER_ID)  # closed -> open
        self.assertTrue(scroll.called)
        header = scroll.call_args.args[0]
        self.assertEqual(header.data(ROLE_NODE_ID), DEFAULT_FOLDER_ID)

    def test_expanding_or_searching_a_collapsed_folder_primes_thumbnails(self) -> None:
        folder = self._create_folder("Anime")
        self.window._on_pack_dropped("A", "into", folder)
        self.window._on_folder_toggled(folder)  # collapsed

        # Opening the folder must prime newly visible packs.
        with patch.object(self.window, "_prime_thumbnails_async") as prime:
            self.window._on_folder_toggled(folder)
        prime.assert_called_with(self.window.themes)

        # Collapse again, then reveal via search: thumbnails must prime too.
        self.window._on_folder_toggled(folder)
        with patch.object(self.window, "_prime_thumbnails_async") as prime:
            self.window.filter_themes("a")
        prime.assert_called_with(self.window.themes)

    def test_prime_thumbnails_loads_uncached_folder_packs_and_skips_cached_budget(self) -> None:
        folder = self._create_folder("Anime")
        self.window._on_pack_dropped("A", "into", folder)
        self.window.show()
        self.app.processEvents()

        theme_a = next(t for t in self.window.themes if t["id"] == "A")
        path_a = theme_a["path"]

        from PySide6.QtGui import QIcon, QPixmap

        pixmap = QPixmap(1, 1)
        pixmap.fill()
        cached_icon = QIcon(pixmap)

        def fake_cached(path, _size=24):
            # Only A is uncached; all other packs already have cached icons.
            return None if str(path) == str(path_a) else cached_icon

        started: list[str] = []
        with (
            patch("cursor_shuffle.ui.main_window.get_thumbnail_if_cached", side_effect=fake_cached),
            patch.object(self.window._thumb_pool, "start", side_effect=lambda task: started.append(str(task._theme_path))),
        ):
            self.window._thumb_theme_paths = ()
            self.window._thumb_active_keys = ()
            self.window._prime_thumbnails_async(self.window.themes)

        self.assertEqual(started, [str(path_a)])
