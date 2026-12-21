"""Design tokens for the Cursor Shuffle interface.

Single source of truth for palettes, spacing, radii, typography and control
sizes.  Views must never hard-code colours; they read from :func:`tokens` for
the active appearance (dark is the default) so the whole interface can switch
between dark, light, corporate and retro without reloading widgets.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- Layout constants ---------------------------------------------------------

WINDOW_DEFAULT_SIZE = (1220, 820)
WINDOW_MIN_SIZE = (900, 620)
HEADER_HEIGHT = 56
STATUS_BAR_HEIGHT = 28
TOAST_WIDTH_MAX = 340
TOAST_MARGIN_RIGHT = 16
TOAST_MARGIN_ABOVE_STATUS = 12
TOAST_STACK_MAX = 3
SIDEBAR_MIN_WIDTH = 340
SIDEBAR_MAX_WIDTH = 420
SIDEBAR_DEFAULT_WIDTH = 372
LIST_ITEM_HEIGHT = 64
SIDEBAR_BOTTOM_BAR_HEIGHT = 50
ACTION_BAR_HEIGHT = 52
AUTO_VIEW_MAX_WIDTH = 820
ABOUT_VIEW_MAX_WIDTH = 760
THUMBNAIL_SIZE = 40
CONTROL_HEIGHT = 34
PRIMARY_HEIGHT = 38
COMPACT_BREAKPOINT = 1050
SIZE_SLIDER_DEBOUNCE_MS = 60

ACCENT_DARK = "#4F8CFF"
ACCENT_LIGHT = "#2563EB"
# Corporate Clean primary (spec: --color-corporate-blue).
ACCENT_CORPORATE = "#1e40af"
# Retro Vintage primary (spec: --color-sepia).
ACCENT_RETRO = "#8b4513"

# Concrete appearances a user can pick directly.  ``"system"`` is a setting
# value only; it always resolves to one of these.
CONCRETE_APPEARANCES: tuple[str, ...] = ("dark", "light", "corporate", "retro")


@dataclass(frozen=True)
class Palette:
    """Named colours for one appearance."""

    mode: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_border: str
    accent_fg: str

    bg_app: str
    bg_surface: str
    bg_surface_alt: str
    bg_elevated: str
    bg_hover: str
    bg_pressed: str
    bg_selected: str
    bg_input: str
    bg_well: str
    bg_statusbar: str

    border: str
    border_strong: str
    border_focus: str
    divider: str

    text: str
    text_secondary: str
    text_muted: str
    text_disabled: str
    text_on_accent: str

    success: str
    success_bg: str
    success_border: str
    danger: str
    danger_bg: str
    danger_border: str
    warning: str
    warning_bg: str
    warning_border: str
    info: str
    info_bg: str
    info_border: str
    purple: str
    purple_bg: str
    purple_border: str

    badge_active_bg: str
    badge_active_border: str
    badge_active_fg: str
    badge_pool_bg: str
    badge_pool_border: str
    badge_pool_fg: str
    badge_mixed_bg: str
    badge_mixed_border: str
    badge_mixed_fg: str
    badge_anim_bg: str
    badge_anim_border: str
    badge_anim_fg: str
    badge_missing_bg: str
    badge_missing_border: str
    badge_missing_fg: str
    badge_neutral_bg: str
    badge_neutral_border: str
    badge_neutral_fg: str
    badge_incomplete_bg: str
    badge_incomplete_border: str
    badge_incomplete_fg: str

    checker_a: str
    checker_b: str
    checker_border: str

    overlay_scrim: str
    toast_success_bg: str
    toast_success_border: str
    toast_success_fg: str
    toast_error_bg: str
    toast_error_border: str
    toast_error_fg: str
    toast_info_bg: str
    toast_info_border: str
    toast_info_fg: str
    scrollbar_thumb: str
    scrollbar_thumb_hover: str

    @property
    def is_light(self) -> bool:
        """True for the light-ground appearances (light, corporate, retro)."""
        return self.mode != "dark"


DARK = Palette(
    mode="dark",
    accent=ACCENT_DARK,
    accent_hover="#6B9FFF",
    accent_pressed="#3B78E8",
    accent_soft="#17243F",
    accent_border="#2E4F8F",
    accent_fg="#DCE7FF",
    bg_app="#0F1115",
    bg_surface="#15181E",
    bg_surface_alt="#1A1E26",
    bg_elevated="#1E232C",
    bg_hover="#222834",
    bg_pressed="#1B2029",
    bg_selected="#1B2942",
    bg_input="#12151A",
    bg_well="#111419",
    bg_statusbar="#0D0F13",
    border="#262B35",
    border_strong="#343B48",
    border_focus=ACCENT_DARK,
    divider="#222731",
    text="#E8EAEE",
    text_secondary="#A6AEBB",
    text_muted="#7A8391",
    text_disabled="#4E5561",
    text_on_accent="#FFFFFF",
    success="#4CB782",
    success_bg="#14261F",
    success_border="#255341",
    danger="#F0737F",
    danger_bg="#2B171B",
    danger_border="#6B2C36",
    warning="#E0AC55",
    warning_bg="#2A2112",
    warning_border="#5C4720",
    info="#6AA6F5",
    info_bg="#152238",
    info_border="#2A4A7A",
    purple="#A98BF0",
    purple_bg="#211A36",
    purple_border="#4A3B7A",
    badge_active_bg="#17243F",
    badge_active_border="#2E4F8F",
    badge_active_fg="#BCD2FF",
    badge_pool_bg="#1F232C",
    badge_pool_border="#343B48",
    badge_pool_fg="#A6AEBB",
    badge_mixed_bg="#211A36",
    badge_mixed_border="#4A3B7A",
    badge_mixed_fg="#D5C5FA",
    badge_anim_bg="#2A2112",
    badge_anim_border="#5C4720",
    badge_anim_fg="#F0CC85",
    badge_missing_bg="#2B171B",
    badge_missing_border="#6B2C36",
    badge_missing_fg="#FFC4CA",
    badge_neutral_bg="#1F232C",
    badge_neutral_border="#343B48",
    badge_neutral_fg="#A6AEBB",
    badge_incomplete_bg="#2A2112",
    badge_incomplete_border="#5C4720",
    badge_incomplete_fg="#F0CC85",
    checker_a="#191C22",
    checker_b="#20242C",
    checker_border="#2E3440",
    overlay_scrim="#0A0C10",
    toast_success_bg="#14261F",
    toast_success_border="#255341",
    toast_success_fg="#D6F3E6",
    toast_error_bg="#2B171B",
    toast_error_border="#6B2C36",
    toast_error_fg="#FBE0E3",
    toast_info_bg="#152238",
    toast_info_border="#2A4A7A",
    toast_info_fg="#DCE9FF",
    scrollbar_thumb="#2B303B",
    scrollbar_thumb_hover="#3A414F",
)

LIGHT = Palette(
    mode="light",
    accent=ACCENT_LIGHT,
    accent_hover="#1D4FD7",
    accent_pressed="#1A44BC",
    accent_soft="#E8EFFD",
    accent_border="#B7CBF8",
    accent_fg="#1A46B8",
    bg_app="#F4F5F7",
    bg_surface="#FFFFFF",
    bg_surface_alt="#FAFBFC",
    bg_elevated="#FFFFFF",
    bg_hover="#F1F3F6",
    bg_pressed="#E8EBF0",
    bg_selected="#E8EFFD",
    bg_input="#FFFFFF",
    bg_well="#F7F8FA",
    bg_statusbar="#EEF0F3",
    border="#E2E5EA",
    border_strong="#CFD4DC",
    border_focus=ACCENT_LIGHT,
    divider="#E9ECF0",
    text="#16191F",
    text_secondary="#4C5563",
    text_muted="#6B7381",
    text_disabled="#A7AEBA",
    text_on_accent="#FFFFFF",
    success="#1F8A5B",
    success_bg="#E8F6EF",
    success_border="#B4DEC9",
    danger="#C93545",
    danger_bg="#FCECEE",
    danger_border="#F0B8BF",
    warning="#9A6A12",
    warning_bg="#FCF4E3",
    warning_border="#EBD49D",
    info="#2563EB",
    info_bg="#EAF1FE",
    info_border="#BFD2FA",
    purple="#6A43C6",
    purple_bg="#F1EBFC",
    purple_border="#D3C2F2",
    badge_active_bg="#E8EFFD",
    badge_active_border="#B7CBF8",
    badge_active_fg="#1A46B8",
    badge_pool_bg="#F1F3F6",
    badge_pool_border="#D8DCE3",
    badge_pool_fg="#4C5563",
    badge_mixed_bg="#F1EBFC",
    badge_mixed_border="#D3C2F2",
    badge_mixed_fg="#5A34B5",
    badge_anim_bg="#FCF4E3",
    badge_anim_border="#EBD49D",
    badge_anim_fg="#7E560B",
    badge_missing_bg="#FCECEE",
    badge_missing_border="#F0B8BF",
    badge_missing_fg="#A32431",
    badge_neutral_bg="#F1F3F6",
    badge_neutral_border="#D8DCE3",
    badge_neutral_fg="#4C5563",
    badge_incomplete_bg="#FCF4E3",
    badge_incomplete_border="#EBD49D",
    badge_incomplete_fg="#7E560B",
    checker_a="#E5E7EB",
    checker_b="#D9DDE4",
    checker_border="#C2C8D2",
    overlay_scrim="#FFFFFF",
    toast_success_bg="#E8F6EF",
    toast_success_border="#B4DEC9",
    toast_success_fg="#124A32",
    toast_error_bg="#FCECEE",
    toast_error_border="#F0B8BF",
    toast_error_fg="#7E1F29",
    toast_info_bg="#EAF1FE",
    toast_info_border="#BFD2FA",
    toast_info_fg="#1A3E96",
    scrollbar_thumb="#CBD1DA",
    scrollbar_thumb_hover="#AEB6C2",
)

# Corporate Clean — restrained business blue on a pale slate ground.
# Spec anchors: primary #1e40af, canvas #f8fafc, focus/action #3b82f6,
# slate #64748b, confirm green #10b981, hint violet #c559f0, text #0f172a,
# card border #e5e7eb, input border #d1d5db.  Shades between those anchors
# (hover/pressed blue, pale badge grounds, slate-600 secondary text) are
# derived from the same blue/slate families so the page never carries two
# different primary blues; secondary text uses slate-600 (#475569) because
# the spec slate at 11-13 px UI sizes is reserved for muted copy.
CORPORATE = Palette(
    mode="corporate",
    accent=ACCENT_CORPORATE,
    accent_hover="#1e3a8a",
    accent_pressed="#172554",
    accent_soft="#eff6ff",
    accent_border="#bfdbfe",
    accent_fg="#1e40af",
    bg_app="#f8fafc",
    bg_surface="#ffffff",
    bg_surface_alt="#f1f5f9",
    bg_elevated="#ffffff",
    bg_hover="#f1f5f9",
    bg_pressed="#e2e8f0",
    bg_selected="#dbeafe",
    bg_input="#ffffff",
    bg_well="#f8fafc",
    bg_statusbar="#f1f5f9",
    border="#e5e7eb",
    border_strong="#d1d5db",
    border_focus="#3b82f6",
    divider="#e5e7eb",
    text="#0f172a",
    text_secondary="#475569",
    text_muted="#64748b",
    text_disabled="#94a3b8",
    text_on_accent="#ffffff",
    success="#10b981",
    success_bg="#ecfdf5",
    success_border="#a7f3d0",
    danger="#dc2626",
    danger_bg="#fef2f2",
    danger_border="#fecaca",
    warning="#b45309",
    warning_bg="#fffbeb",
    warning_border="#fde68a",
    info="#1e40af",
    info_bg="#eff6ff",
    info_border="#bfdbfe",
    purple="#c559f0",
    purple_bg="#fdf4ff",
    purple_border="#f5d0fe",
    badge_active_bg="#eff6ff",
    badge_active_border="#bfdbfe",
    badge_active_fg="#1e40af",
    badge_pool_bg="#f1f5f9",
    badge_pool_border="#e2e8f0",
    badge_pool_fg="#475569",
    badge_mixed_bg="#fdf4ff",
    badge_mixed_border="#f5d0fe",
    badge_mixed_fg="#a21caf",
    badge_anim_bg="#fffbeb",
    badge_anim_border="#fde68a",
    badge_anim_fg="#92400e",
    badge_missing_bg="#fef2f2",
    badge_missing_border="#fecaca",
    badge_missing_fg="#991b1b",
    badge_neutral_bg="#f1f5f9",
    badge_neutral_border="#e2e8f0",
    badge_neutral_fg="#475569",
    badge_incomplete_bg="#fffbeb",
    badge_incomplete_border="#fde68a",
    badge_incomplete_fg="#92400e",
    checker_a="#e5e7eb",
    checker_b="#f1f5f9",
    checker_border="#cbd5e1",
    overlay_scrim="#ffffff",
    toast_success_bg="#ecfdf5",
    toast_success_border="#a7f3d0",
    toast_success_fg="#065f46",
    toast_error_bg="#fef2f2",
    toast_error_border="#fecaca",
    toast_error_fg="#991b1b",
    toast_info_bg="#eff6ff",
    toast_info_border="#bfdbfe",
    toast_info_fg="#1e3a8a",
    scrollbar_thumb="#cbd5e1",
    scrollbar_thumb_hover="#94a3b8",
)

# Retro Vintage — sepia on cream paper, 1970s printing inks, flat and still.
# Spec anchors: sepia #8b4513 (text/primary/borders), cream #f5e6d3 (canvas),
# lifted cream #faf0e2 (cards), brick #c94c4c (alerts), forest #2e4a3f
# (secondary emphasis/success), sand #d4a373 (warm blocks/dividers),
# olive #816904 (labels).  Card/input borders are the spec's sepia at 25%/45%
# over the cream ground, pre-blended to hex because older QSS does not blend
# alpha borders reliably on every surface; hover/pressed/badge shades are
# derived from the same sepia/sand families.  Nothing here scales or lifts:
# elevation stays Corporate-only, so retro surfaces sit flat on the paper.
RETRO = Palette(
    mode="retro",
    accent=ACCENT_RETRO,
    accent_hover="#723910",
    accent_pressed="#5f2f0d",
    accent_soft="#edd5bb",
    accent_border="#dec5ae",
    accent_fg="#8b4513",
    bg_app="#f5e6d3",
    bg_surface="#faf0e2",
    bg_surface_alt="#f3e2ce",
    bg_elevated="#faf0e2",
    bg_hover="#f5e7d5",
    bg_pressed="#efdac3",
    bg_selected="#e9cdb0",
    bg_input="#fcf7ef",
    bg_well="#f2dfca",
    bg_statusbar="#f3e2ce",
    border="#dabea3",
    border_strong="#c59e7d",
    border_focus="#8b4513",
    divider="#e4c4a3",
    text="#8b4513",
    text_secondary="#985928",
    text_muted="#ac6f3e",
    text_disabled="#deb790",
    text_on_accent="#f5e6d3",
    success="#2e4a3f",
    success_bg="#e6dfd2",
    success_border="#b3b6a9",
    danger="#c94c4c",
    danger_bg="#f5e0d3",
    danger_border="#e9b7ae",
    warning="#816904",
    warning_bg="#ebe0c7",
    warning_border="#caba89",
    info="#8b4513",
    info_bg="#f1e2d1",
    info_border="#dec5ae",
    purple="#6d5a06",
    purple_bg="#ebe0c7",
    purple_border="#caba89",
    badge_active_bg="#edd5bb",
    badge_active_border="#c59e7d",
    badge_active_fg="#8b4513",
    badge_pool_bg="#f3e2ce",
    badge_pool_border="#dec5ae",
    badge_pool_fg="#985928",
    badge_mixed_bg="#ebe0c7",
    badge_mixed_border="#caba89",
    badge_mixed_fg="#6d5a06",
    badge_anim_bg="#f5e7d5",
    badge_anim_border="#c59e7d",
    badge_anim_fg="#816904",
    badge_missing_bg="#f5e0d3",
    badge_missing_border="#e9b7ae",
    badge_missing_fg="#913737",
    badge_neutral_bg="#f3e2ce",
    badge_neutral_border="#dec5ae",
    badge_neutral_fg="#985928",
    badge_incomplete_bg="#ebe0c7",
    badge_incomplete_border="#caba89",
    badge_incomplete_fg="#816904",
    checker_a="#f2e1cc",
    checker_b="#f7ead9",
    checker_border="#c59e7d",
    overlay_scrim="#f5e6d3",
    toast_success_bg="#e6dfd2",
    toast_success_border="#b3b6a9",
    toast_success_fg="#253b32",
    toast_error_bg="#f5e0d3",
    toast_error_border="#e9b7ae",
    toast_error_fg="#913737",
    toast_info_bg="#f1e2d1",
    toast_info_border="#dec5ae",
    toast_info_fg="#6f370f",
    scrollbar_thumb="#b37948",
    scrollbar_thumb_hover="#9c6a38",
)

PALETTES: dict[str, Palette] = {
    "dark": DARK,
    "light": LIGHT,
    "corporate": CORPORATE,
    "retro": RETRO,
}
_ACTIVE_MODE = "dark"


def normalize_mode(mode: object) -> str:
    """Return the concrete mode for an explicit request, else ``"dark"``."""
    value = str(mode or "").strip().lower()
    if value in CONCRETE_APPEARANCES:
        return value
    return "dark"


def set_active_mode(mode: object) -> str:
    """Select the process-wide appearance and return the normalized mode."""
    global _ACTIVE_MODE
    _ACTIVE_MODE = normalize_mode(mode)
    return _ACTIVE_MODE


def active_mode() -> str:
    return _ACTIVE_MODE


def palette(mode: object = None) -> Palette:
    return PALETTES[normalize_mode(_ACTIVE_MODE if mode is None else mode)]


def tokens(mode: object = None) -> Palette:
    """Return the palette for ``mode`` (or the active one)."""
    return palette(mode)


def resolve_appearance(mode: object) -> str:
    """Resolve ``system|dark|light|corporate|retro`` to a concrete appearance.

    Explicit concrete modes (including ``corporate``/``retro``) resolve to themselves.
    The system preference is read from Qt's colour scheme when available and
    falls back to dark, the app's primary design.
    """
    value = str(mode or "system").strip().lower()
    if value in CONCRETE_APPEARANCES:
        return value
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme() if hints is not None else Qt.ColorScheme.Unknown
        if scheme == Qt.ColorScheme.Light:
            return "light"
    except Exception:
        pass
    return "dark"
