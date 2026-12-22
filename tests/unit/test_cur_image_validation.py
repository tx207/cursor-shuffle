"""Byte-level CUR/ANI validation (headless: no Qt required)."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from cursor_shuffle.cursors import cur_image
from cursor_shuffle.cursors.cur_image import validate_windows_cursor_bytes
from cursor_shuffle.cursors.windows_cursor import validate_windows_cursor_bytes as reexported


def _dib(width: int = 4, height: int = 4, bpp: int = 24) -> bytes:
    """Uncompressed BITMAPINFOHEADER (plus a byte of pixel data)."""
    row = ((width * bpp + 31) // 32) * 4
    header = struct.pack(
        "<IiiHHIIiiII",
        40,          # biSize
        width,       # biWidth
        height * 2,  # biHeight (XOR + AND bitmaps for cursors)
        1,           # biPlanes
        bpp,         # biBitCount
        0,           # biCompression
        0,           # biSizeImage
        0, 0, 0, 0,
    )
    return header + b"\x00" * (row * height)


def _cur(payload: bytes | None = None, *, count: int = 1, kind: int = 2) -> bytes:
    payload = payload if payload is not None else _dib()
    header = struct.pack("<HHH", 0, kind, count)
    directory = b"".join(
        struct.pack("<BBBBHHII", 4, 4, 0, 0, 1, 1, len(payload), 6 + 16 * count)
        for _ in range(count)
    )
    return header + directory + payload


def _ani(icon_payload: bytes | None = None) -> bytes:
    icon = _cur(icon_payload) if icon_payload is not None else _cur()
    chunk = b"icon" + struct.pack("<I", len(icon)) + icon
    if len(icon) % 2:
        chunk += b"\x00"
    body = b"ACON" + chunk
    return b"RIFF" + struct.pack("<I", len(body)) + body


class WindowsCursorValidationTests(unittest.TestCase):
    def test_valid_cursor_is_accepted(self) -> None:
        self.assertTrue(validate_windows_cursor_bytes(_cur()))

    def test_valid_animated_cursor_is_accepted(self) -> None:
        self.assertTrue(validate_windows_cursor_bytes(_ani()))

    def test_truncated_cursor_is_rejected(self) -> None:
        data = _cur()
        for cut in (1, 6, 20, len(data) - 10):
            self.assertFalse(validate_windows_cursor_bytes(data[:cut]), f"cut={cut}")

    def test_directory_bounds_are_enforced(self) -> None:
        data = bytearray(_cur())
        # Point the single entry past the end of the file.
        struct.pack_into("<I", data, 6 + 12, len(data) + 100)
        self.assertFalse(validate_windows_cursor_bytes(bytes(data)))

    def test_zero_sized_entry_is_rejected(self) -> None:
        data = bytearray(_cur())
        struct.pack_into("<I", data, 6 + 8, 0)
        self.assertFalse(validate_windows_cursor_bytes(bytes(data)))

    def test_declared_image_larger_than_file_is_rejected(self) -> None:
        payload = _dib()
        data = bytearray(_cur(payload))
        struct.pack_into("<I", data, 6 + 8, len(payload) + 500)
        self.assertFalse(validate_windows_cursor_bytes(bytes(data)))

    def test_ani_with_broken_riff_size_is_rejected(self) -> None:
        data = bytearray(_ani())
        struct.pack_into("<I", data, 4, len(data) + 64)
        self.assertFalse(validate_windows_cursor_bytes(bytes(data)))

    def test_ani_with_invalid_icon_payload_is_rejected(self) -> None:
        self.assertFalse(validate_windows_cursor_bytes(_ani(b"not a cursor")))

    def test_oversized_file_is_rejected_before_parsing(self) -> None:
        data = b"\x00" * (cur_image.MAX_CURSOR_FILE_SIZE + 1)
        self.assertFalse(validate_windows_cursor_bytes(data))

    def test_windows_cursor_reexport_matches(self) -> None:
        data = _cur()
        self.assertEqual(reexported(data), validate_windows_cursor_bytes(data))

    def test_parse_rejects_oversized_files_without_touching_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "huge.cur"
            path.write_bytes(_cur())
            original = cur_image.MAX_CURSOR_FILE_SIZE
            try:
                cur_image.MAX_CURSOR_FILE_SIZE = 4
                self.assertEqual(cur_image.parse_windows_cursor(path), [])
            finally:
                cur_image.MAX_CURSOR_FILE_SIZE = original


if __name__ == "__main__":
    unittest.main()
