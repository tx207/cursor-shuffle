"""Derived UI state: the single place that turns model data into view state.

Views do not compute labels or decide which empty/no-results/incomplete
affordance is visible; :func:`apply_window_state` does, from a pure
:class:`UiState` snapshot.  That keeps ``MainWindow`` handlers free of
presentation logic and avoids the same status string being built in several
places.
"""

from __future__ import annotations

from dataclasses import dataclass

LIBRARY_READY = "ready"
LIBRARY_EMPTY = "empty"
LIBRARY_NO_RESULTS = "no_results"

MIN_POOL_FOR_SHUFFLE = 2


@dataclass(frozen=True)
class UiState:
    default_mode: bool
    current_id: str
    size_px: int
    total_themes: int
    visible_rows: int
    pool_size: int
    filter_active: bool
    scanning: bool
    countdown: str
    shuffle_status: str
    platform_name: str
    display_proto: str
    autostart_enabled: bool
    hotkey: str
    selected_missing: bool
    selected_is_mixed: bool
    selected_is_virtual: bool

    @property
    def library_kind(self) -> str:
        if self.total_themes == 0:
            return LIBRARY_EMPTY
        if self.visible_rows == 0 and self.filter_active:
            return LIBRARY_NO_RESULTS
        return LIBRARY_READY

    @property
    def can_shuffle(self) -> bool:
        return not self.default_mode and self.total_themes > 0

    @property
    def pool_too_small(self) -> bool:
        return self.pool_size < MIN_POOL_FOR_SHUFFLE


def active_badge_text(tr, state: UiState) -> str:
    if state.default_mode:
        return tr("status_default")
    name = state.current_id or tr("active_unset")
    return f"{tr('active_prefix')}: {name} · {state.size_px}px"


def status_left_text(tr, state: UiState) -> str:
    if state.scanning:
        return tr("status_scanning")
    if state.default_mode:
        return f"● {tr('status_default')}   |   {tr('status_default_paused')}"
    name = state.current_id or tr("active_unset")
    return (
        f"● {tr('active_prefix')}: {name} ({state.size_px} px)   |   "
        f"{state.shuffle_status}   |   "
        f"{tr('status_next_rotation', time=state.countdown)}"
    )


def status_right_text(tr, state: UiState) -> str:
    autostart = tr(
        "status_autostart_enabled" if state.autostart_enabled else "status_autostart_disabled"
    )
    hotkey = tr("status_off") if state.default_mode else state.hotkey
    return "   |   ".join(
        (
            tr("status_platform", name=state.platform_name, protocol=state.display_proto),
            tr("status_autostart", state=autostart),
            tr("status_hotkey", hotkey=hotkey),
        )
    )


def library_summary_text(tr, state: UiState) -> str:
    return tr("library_summary", total=state.total_themes, in_pool=state.pool_size)


def shuffle_tooltip(tr, state: UiState) -> str:
    if state.default_mode:
        return tr("toast_default_mode_active")
    if state.total_themes == 0:
        return tr("shuffle_pool_empty")
    if state.pool_too_small:
        return tr("shuffle_pool_too_small", min=MIN_POOL_FOR_SHUFFLE)
    return ""


def apply_window_state(window, state: UiState) -> None:
    """Push a derived :class:`UiState` into the window's views."""
    tr = window.tr_key
    views = window.views

    # Shuffle stays clickable when the pool is empty: the click explains why
    # nothing rotated.  Only System Default pauses it.
    views.header.set_active_badge(active_badge_text(tr, state))
    views.header.set_shuffle_enabled(not state.default_mode, shuffle_tooltip(tr, state))
    views.library.set_summary(library_summary_text(tr, state))
    views.library.set_shuffle_enabled(not state.default_mode, shuffle_tooltip(tr, state))
    views.library.update_status_state(
        all_label_count=state.total_themes,
        scanning=state.scanning,
        selected_missing=state.selected_missing,
        selected_is_mixed=state.selected_is_mixed,
        selected_is_virtual=state.selected_is_virtual,
    )
    views.library.set_state_card(state.library_kind)
    views.auto.set_bag_status(state.shuffle_status)
    views.statusbar.set_status(
        status_left_text(tr, state), status_right_text(tr, state)
    )
