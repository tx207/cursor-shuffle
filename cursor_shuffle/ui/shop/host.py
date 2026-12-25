"""Glue between the Shop tab and the rest of Cursor Shuffle.

:class:`ShopHostAdapter` implements every hook :class:`~.bridge.ShopBridge`
calls, in terms of the existing :class:`~..main_window.MainWindow` API.  It is
deliberately thin and defensive: nothing it does can raise into JavaScript, and
it never changes the user's cursor on its own.

The post-import prompt lives here too.  After a pack has been downloaded,
verified and imported, the user is asked what to do with it — *Apply*, *Add to
Shuffle Bag* or *Not now* — and nothing is applied automatically.  That is a
deliberate product decision: installing a pack must never silently change the
cursor the user is currently using.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from ...core.i18n import tr as tr_key
from . import config, importer, security


class ShopHostAdapter(QObject):
    """Everything the bridge is allowed to ask the application to do."""

    #: A pack was installed from the shop: (packId, installedThemeId).
    packInstalled = Signal(str, str)
    #: The installed list changed, so Tab 1 must be told.
    installedChanged = Signal()

    def __init__(
        self,
        main_window: Any,
        shop_window: Any = None,
        *,
        confirm: Callable[[str, str], bool] | None = None,
    ) -> None:
        super().__init__()
        self._main = main_window
        self._shop = shop_window
        self._confirm = confirm

    def attach_shop_window(self, shop_window: Any) -> None:
        self._shop = shop_window

    # -- state ------------------------------------------------------------
    def app_state(self) -> dict[str, Any]:
        return {
            "theme": self.theme_name(),
            "build": "steam",
            "shopOrigin": config.shop_origin(),
        }

    def theme_name(self) -> str:
        window = self._main
        try:
            appearance = getattr(window, "appearance", None) or getattr(window, "current_appearance", None)
            if isinstance(appearance, str) and appearance:
                return appearance
            settings = getattr(window, "settings", None)
            if isinstance(settings, dict):
                value = settings.get("appearance")
                if isinstance(value, str) and value:
                    return value
        except Exception:  # pragma: no cover - defensive
            pass
        return "dark"

    def installed_pack_ids(self) -> list[str]:
        """Ids of the packs in the user's library, filtered to valid slugs."""
        window = self._main
        ids: list[str] = []
        try:
            themes = getattr(window, "themes", None) or []
            for theme in themes:
                theme_id = theme.get("id") if isinstance(theme, dict) else getattr(theme, "id", None)
                if security.is_valid_pack_id(theme_id):
                    ids.append(theme_id)
        except Exception:  # pragma: no cover - defensive
            return []
        return ids

    def active_pack_id(self) -> str | None:
        try:
            current = getattr(self._main, "current_id", "")
        except Exception:  # pragma: no cover - defensive
            return None
        return current if security.is_valid_pack_id(current) else None

    def downloads_snapshot(self) -> list[dict[str, Any]]:
        if self._shop is None:
            return []
        try:
            return list(self._shop.downloads_snapshot())
        except Exception:  # pragma: no cover - defensive
            return []

    def current_page_url(self) -> str:
        if self._shop is None:
            return ""
        try:
            return str(self._shop.current_page_url() or "")
        except Exception:  # pragma: no cover - defensive
            return ""

    def current_tab_role(self) -> str:
        """Role of the window's active tab (``"shop"`` / ``"download"``).

        The bridge uses this to refuse navigation/opening calls that are not
        attributed to the pinned shop tab.
        """
        if self._shop is None:
            return "shop"
        try:
            role = getattr(self._shop, "current_tab_role", None)
            return str(role() or "shop") if callable(role) else "shop"
        except Exception:  # pragma: no cover - defensive
            return "shop"

    # -- actions ----------------------------------------------------------
    def open_download_page(self, pack_id: str, url: str, title: str = "") -> bool:
        if self._shop is None:
            return False
        try:
            return bool(self._shop.open_download_page(pack_id, url, title))
        except Exception:  # pragma: no cover - defensive
            return False

    def open_external(self, url: str) -> bool:
        """Open ``url`` in a new in-app Shop tab (never the system browser)."""
        if self._shop is None:
            return False
        try:
            return bool(self._shop.open_external(url))
        except Exception:  # pragma: no cover - defensive
            return False

    def last_block_reason(self) -> str:
        """Why the most recent in-app open was refused (``""`` when unknown).

        Lets the bridge answer ``max_tabs`` instead of a generic failure when
        the 4-tab cap was hit.
        """
        if self._shop is None:
            return ""
        try:
            return str(getattr(self._shop, "_last_block_reason", "") or "")
        except Exception:  # pragma: no cover - defensive
            return ""

    def apply_pack(self, pack_id: str) -> bool:
        """Apply an installed pack.  Refuses anything that is not installed."""
        if not security.is_valid_pack_id(pack_id) or pack_id not in self.installed_pack_ids():
            return False
        apply_fn = getattr(self._main, "_apply_pack_by_id", None) or getattr(self._main, "_apply_by_id", None)
        if not callable(apply_fn):
            return False
        try:
            return bool(apply_fn(pack_id))
        except Exception:  # pragma: no cover - defensive
            return False

    def add_to_shuffle_bag(self, pack_id: str) -> bool:
        """Add an installed pack to the Shuffle Bag and persist it."""
        if not security.is_valid_pack_id(pack_id) or pack_id not in self.installed_pack_ids():
            return False
        window = self._main
        try:
            settings = getattr(window, "settings", None)
            if not isinstance(settings, dict):
                return False
            bag = list(settings.get("shuffle_bag") or [])
            if pack_id in bag:
                return True
            bag.append(pack_id)
            settings["shuffle_bag"] = bag
            # The pack also has to be part of the pool, or the bag is ignored.
            add_to_pool = getattr(window, "_add_to_pool", None)
            if callable(add_to_pool):
                add_to_pool([pack_id])
            save = getattr(window, "save_settings", None)
            if callable(save):
                save()
            return True
        except Exception:  # pragma: no cover - defensive
            return False

    def cancel_download(self, download_id: str) -> bool:
        if self._shop is None:
            return False
        try:
            return bool(self._shop.cancel_download(download_id))
        except Exception:  # pragma: no cover - defensive
            return False

    def open_download_folder(self) -> bool:
        """Open the app's download staging folder in the file manager."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        folder = config.download_staging_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        try:
            return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        except Exception:  # pragma: no cover - defensive
            return False

    def notify_user(self, message: str, *, kind: str = "info") -> None:
        toast = getattr(self._main, "show_toast", None)
        if callable(toast):
            try:
                toast(message, kind=kind)
            except Exception:  # pragma: no cover - defensive
                pass

    # -- importing --------------------------------------------------------
    def import_download(self, pack_id: str, archive_path: Path) -> str | None:
        """Verify, unpack and install a downloaded file into the library.

        Returns the installed theme id, or ``None`` when it was refused.  The
        archive has already passed :func:`importer.inspect_download`; this does
        the unpacking and the atomic install, then refreshes the library.
        """
        if not security.is_valid_pack_id(pack_id):
            return None
        library = self._library_dir()
        if library is None:
            return None
        staging = config.download_staging_dir() / f"unpack-{pack_id}"
        try:
            result = importer.unpack_safely(archive_path, staging)
            if not result.cursor_files:
                self.notify_user(tr_key("shop_import_no_cursors"), kind="error")
                return None
            theme_name = self._install_unpacked(staging, library, pack_id)
            if not theme_name:
                return None
        except importer.ImportRefused as exc:
            self.notify_user(tr_key("shop_import_refused", reason=str(exc)), kind="error")
            return None
        except OSError:
            self.notify_user(tr_key("shop_import_refused", reason="disk"), kind="error")
            return None
        finally:
            _rmtree_quietly(staging)

        self._refresh_library()
        self.installedChanged.emit()
        self.packInstalled.emit(pack_id, theme_name)
        return theme_name

    def _install_unpacked(self, staging: Path, library: Path, pack_id: str) -> str | None:
        """Install the unpacked pack, converting it when the platform needs it.

        A downloaded pack is usually a Windows ``.cur``/``.ani`` set, which is
        not something Linux can use directly.  The app already owns an adapter
        for exactly this — ``cursor_engines.windows_pack.build_windows_theme``,
        which keeps the native files on Windows and converts to Xcursor on
        Linux — so the shop reuses it instead of inventing a second converter.
        A pack that is already an Xcursor theme is installed as-is.

        Both paths build in a staging directory and rename into place, so the
        library never sees a half-installed pack.
        """
        if _looks_like_windows_pack(staging):
            try:
                from ..deps import dep

                result = dep("build_windows_theme")(staging, library, theme_name=pack_id)
                theme_id = getattr(result, "theme_id", "")
                if isinstance(theme_id, str) and theme_id:
                    return theme_id
            except Exception:
                self.notify_user(tr_key("shop_import_refused", reason="convert"), kind="error")
                return None
        return importer.install_atomically(staging, library, pack_id).name

    def _library_dir(self) -> Path | None:
        try:
            from ..deps import dep

            return Path(dep("USER_THEMES"))
        except Exception:  # pragma: no cover - defensive
            return None

    def _refresh_library(self) -> None:
        refresh = getattr(self._main, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # pragma: no cover - defensive
                pass

    def announce_installed(self, pack_id: str, theme_id: str) -> None:
        """Tell the user, and let Tab 1 refresh its buttons."""
        self.notify_user(tr_key("shop_import_done"), kind="success")
        self.installedChanged.emit()
        if self._shop is not None:
            try:
                self._shop.notify_installed_changed()
            except Exception:  # pragma: no cover - defensive
                pass
        del pack_id, theme_id

    def ask_after_import(self, pack_id: str, theme_id: str) -> str:
        """Ask *Apply* / *Add to Shuffle Bag* / *Not now*.

        Returns ``"apply"``, ``"bag"`` or ``"later"``.  Nothing is applied
        automatically, and dismissing the dialog means "later".
        """
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self._main if hasattr(self._main, "isWidgetType") else None)
        box.setWindowTitle(tr_key("shop_import_prompt_title"))
        box.setText(tr_key("shop_import_prompt_text"))
        apply_button = box.addButton(tr_key("shop_import_apply"), QMessageBox.ButtonRole.AcceptRole)
        bag_button = box.addButton(tr_key("shop_import_add_to_bag"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(tr_key("shop_import_later"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(apply_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is apply_button:
            return "apply"
        if clicked is bag_button:
            return "bag"
        del pack_id, theme_id
        return "later"


def _looks_like_windows_pack(root: Path) -> bool:
    """True when ``root`` holds Windows cursor files that need converting."""
    try:
        for path in Path(root).rglob("*"):
            if path.is_file() and path.suffix.lower() in (".cur", ".ani"):
                return True
    except OSError:  # pragma: no cover - defensive
        return False
    return False


def _rmtree_quietly(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def cspack_reader_available() -> bool:
    """Whether the installed csengine can read ``.cspack`` containers.

    The spec requires ``.cspack`` to go through csengine's checked reader and to
    report "unsupported" when the engine in use cannot read it.  Cursor Shuffle's
    engines live in the top-level ``cursor_engines`` package; if no ``.cspack``
    reader is exposed there, the honest answer is "not supported".
    """
    try:
        import cursor_engines

        reader = getattr(cursor_engines, "read_cspack", None)
        if callable(reader):
            return True
        from cursor_engines import archive as engine_archive

        return callable(getattr(engine_archive, "read_cspack", None))
    except Exception:  # pragma: no cover - defensive
        return False


__all__ = ["ShopHostAdapter", "cspack_reader_available"]
