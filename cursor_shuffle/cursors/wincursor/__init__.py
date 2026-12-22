"""Headless conversion of Windows cursor data to Linux Xcursor themes."""
from pathlib import Path

from .decode import decode, decode_ani, decode_cur
from .models import (AnimFrame, ConvertOptions, CursorBitmap, CursorFormatError,
                     DecodedCursor, ThemeImportError, UnsafeArchiveError)
from .xcursor import encode_xcursor, read_xcursor


def inspect_cursor(path, options=None):
    path = Path(path)
    if path.stat().st_size > 32 * 1024 * 1024:
        raise CursorFormatError('Cursor file is too large')
    parsed = decode(path.read_bytes(), options)
    parsed.source_name = path.name
    return parsed


def convert_cursor_file(source, destination, options=None):
    data = encode_xcursor(inspect_cursor(source, options), options)
    Path(destination).write_bytes(data)
    return Path(destination)


def convert_theme_dir(source, install_root, *, options=None, progress=None, theme_name=None):
    from ..windows_cursor import build_windows_theme
    return build_windows_theme(source, install_root, native=False, progress=progress,
                               theme_name=theme_name, options=options)


def convert_zip(source, install_root, **kwargs):
    return convert_theme_dir(source, install_root, **kwargs)


__all__ = ['AnimFrame', 'ConvertOptions', 'CursorBitmap', 'CursorFormatError', 'DecodedCursor',
           'ThemeImportError', 'UnsafeArchiveError', 'convert_cursor_file', 'convert_theme_dir',
           'convert_zip', 'decode', 'decode_cur', 'decode_ani', 'encode_xcursor', 'inspect_cursor',
           'read_xcursor']
