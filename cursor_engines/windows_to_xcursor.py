"""Windows ``.cur``/``.ani`` pack → Linux Xcursor conversion engine.

Thin, stable facade over the app's built-in converter
(:func:`cursor_shuffle.cursors.windows_cursor.build_windows_theme` with
``native=False`` and :mod:`cursor_shuffle.cursors.wincursor`).  It accepts
the same sources the app imports — a folder, a ZIP, an ``.inf`` file, or a
single ``.cur``/``.ani`` — maps the files to the 15 canonical roles (honouring
the pack's INF scheme when present), converts every image to standard
Xcursor, and installs the theme atomically as ``index.theme`` + ``cursors/``.

Import it from the repository root (or anywhere after installing the
project)::

    from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor

    result = convert_windows_pack_to_xcursor("pack.zip", "installed-themes")
    print(result.theme_path, result.roles_found, result.warnings)
"""

from __future__ import annotations

from pathlib import Path

from cursor_shuffle.cursors.wincursor import ConvertOptions, CursorFormatError, convert_cursor_file
from cursor_shuffle.cursors.windows_cursor import WindowsImportResult, build_windows_theme

__all__ = [
    "ConvertOptions",
    "CursorFormatError",
    "WindowsImportResult",
    "convert_windows_file_to_xcursor",
    "convert_windows_pack_to_xcursor",
    "convert_windows_zip_to_xcursor",
]


def convert_windows_pack_to_xcursor(
    source,
    install_root,
    *,
    theme_name: str | None = None,
    options: ConvertOptions | None = None,
    progress=None,
) -> WindowsImportResult:
    """Install a Windows pack (folder/ZIP/INF) as an Xcursor theme.

    ``progress`` is called as ``progress(percent, message)`` and may raise to
    cancel.  ``options`` tweaks conversion (shadow, scale, animation timing,
    inherited theme name) — see :class:`ConvertOptions`.
    """
    return build_windows_theme(
        Path(source), Path(install_root),
        native=False, progress=progress, theme_name=theme_name, options=options,
    )


def convert_windows_zip_to_xcursor(source_zip, install_root, **kwargs) -> WindowsImportResult:
    """Same as :func:`convert_windows_pack_to_xcursor`, for a ``.zip`` pack."""
    return convert_windows_pack_to_xcursor(source_zip, install_root, **kwargs)


def convert_windows_file_to_xcursor(source, destination, options: ConvertOptions | None = None) -> Path:
    """Convert one ``.cur``/``.ani`` file to one Xcursor file; returns the path."""
    return convert_cursor_file(Path(source), Path(destination), options)
