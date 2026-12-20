"""Small, bounded decoder for Windows CUR and ANI cursor images.

The decoder covers PNG-backed cursors and uncompressed DIB cursors (1/4/8/
16/24/32 bpp), including hotspots, AND transparency masks and ANI rate/sequence
chunks.  It is used for previews only; Windows itself consumes the original
files when a theme is applied.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # Qt is imported lazily so byte-level validation stays headless.
    from PySide6.QtGui import QImage

CursorFrame = tuple["QImage", int, int, int]
MAX_CURSOR_FILE_SIZE = 64 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
# Cursor thumbnails are painted at <= 64 px; decoding a 4K frame pixel by pixel
# only stalls the preview pool.  Larger frames are rejected for previews (the
# original file is still what Windows applies).
MAX_PREVIEW_DIMENSION = 1024


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _i32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<i", data, offset)[0]


def _select_size(frames: list[CursorFrame], preferred_size: int) -> list[CursorFrame]:
    if preferred_size > 0:
        matching = [
            frame for frame in frames
            if frame[0].width() == preferred_size and frame[0].height() == preferred_size
        ]
        if matching:
            return matching
    return frames


def _closest_frame(frames: list[CursorFrame], preferred_size: int) -> CursorFrame | None:
    if not frames:
        return None
    selected = _select_size(frames, preferred_size)
    if len(selected) != len(frames) or not frames:
        return selected[0]
    return min(frames, key=lambda frame: abs(frame[0].width() - preferred_size) + abs(frame[0].height() - preferred_size))


def _decode_dib(payload: bytes, xhot: int, yhot: int, *, cursor: bool) -> CursorFrame | None:
    from PySide6.QtGui import QImage

    if len(payload) < 40:
        return None
    header_size = _u32(payload, 0)
    if header_size < 40 or header_size > len(payload):
        return None
    width = _i32(payload, 4)
    stored_height = _i32(payload, 8)
    bpp = _u16(payload, 14)
    compression = _u32(payload, 16)
    if width <= 0 or stored_height == 0 or bpp not in (1, 4, 8, 16, 24, 32):
        return None
    # CUR/ANI DIBs contain adjacent XOR and AND bitmaps.  ICO DIBs do not.
    height = abs(stored_height) // 2 if cursor else abs(stored_height)
    if height <= 0:
        height = abs(stored_height)
    if (
        width > MAX_PREVIEW_DIMENSION
        or height > MAX_PREVIEW_DIMENSION
        or width * height > MAX_IMAGE_PIXELS
    ):
        return None
    if compression != 0:  # Bitfields/RLE are deliberately rejected, not misdecoded.
        return None

    top_down = stored_height < 0
    colors_used = _u32(payload, 32) if header_size >= 40 else 0
    pixel_offset = header_size
    palette: list[tuple[int, int, int]] = []
    if bpp <= 8:
        color_count = colors_used or (1 << bpp)
        if color_count <= 0 or color_count > 256:
            return None
        palette_end = pixel_offset + color_count * 4
        if palette_end > len(payload):
            return None
        for index in range(color_count):
            offset = pixel_offset + index * 4
            blue, green, red, _reserved = payload[offset:offset + 4]
            palette.append((red, green, blue))
        pixel_offset = palette_end

    row_stride = ((width * bpp + 31) // 32) * 4
    pixels_end = pixel_offset + row_stride * height
    if pixel_offset < 0 or pixels_end > len(payload):
        return None
    mask_stride = ((width + 31) // 32) * 4
    mask_offset = pixels_end
    has_mask = mask_offset + mask_stride * height <= len(payload)
    has_alpha = False
    if bpp == 32:
        # 32 bpp rows have no padding, so every fourth byte is the alpha
        # channel.  A strided slice runs in C instead of a Python double loop.
        alpha_bytes = payload[pixel_offset + 3 : pixel_offset + row_stride * height : 4]
        has_alpha = bool(alpha_bytes.strip(b"\x00"))

    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    for y in range(height):
        source_y = y if top_down else height - 1 - y
        row_offset = pixel_offset + source_y * row_stride
        mask_row = mask_offset + source_y * mask_stride
        for x in range(width):
            alpha = 255
            if bpp == 32:
                offset = row_offset + x * 4
                blue, green, red, source_alpha = payload[offset:offset + 4]
                alpha = source_alpha if has_alpha else 255
            elif bpp == 24:
                offset = row_offset + x * 3
                blue, green, red = payload[offset:offset + 3]
            elif bpp == 16:
                value = _u16(payload, row_offset + x * 2)
                red = ((value >> 10) & 0x1F) * 255 // 31
                green = ((value >> 5) & 0x1F) * 255 // 31
                blue = (value & 0x1F) * 255 // 31
            else:
                if bpp == 8:
                    palette_index = payload[row_offset + x]
                elif bpp == 4:
                    value = payload[row_offset + x // 2]
                    palette_index = (value >> 4) if x % 2 == 0 else (value & 0x0F)
                else:
                    value = payload[row_offset + x // 8]
                    palette_index = (value >> (7 - x % 8)) & 1
                if palette_index >= len(palette):
                    return None
                red, green, blue = palette[palette_index]

            if has_mask:
                mask_byte = payload[mask_row + x // 8]
                transparent = bool(mask_byte & (1 << (7 - x % 8)))
                if transparent:
                    alpha = 0
                elif bpp != 32 or not has_alpha:
                    alpha = 255
            # setPixel() takes a QRgb int: no per-pixel QColor allocation.
            image.setPixel(x, y, (alpha << 24) | (red << 16) | (green << 8) | blue)
    return image, xhot, yhot, 0


def _parse_cur_blob(data: bytes) -> list[CursorFrame]:
    if len(data) < 6:
        return []
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or not 0 < count <= 256:
        return []
    if 6 + count * 16 > len(data):
        return []
    frames: list[CursorFrame] = []
    for index in range(count):
        offset = 6 + index * 16
        xhot, yhot, size, image_offset = struct.unpack_from("<HHII", data, offset + 4)
        if size == 0 or image_offset + size > len(data):
            continue
        payload = data[image_offset:image_offset + size]
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            from PySide6.QtGui import QImage

            image = QImage.fromData(payload)
            oversized = (
                image.width() > MAX_PREVIEW_DIMENSION
                or image.height() > MAX_PREVIEW_DIMENSION
                or image.width() * image.height() > MAX_IMAGE_PIXELS
            )
            frame = (image, xhot, yhot, 0) if not image.isNull() and not oversized else None
        else:
            frame = _decode_dib(payload, xhot, yhot, cursor=(kind == 2))
        if frame is not None:
            frames.append(frame)
    return frames


def _parse_ani_blob(data: bytes, preferred_size: int) -> list[CursorFrame]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"ACON":
        return []
    riff_end = min(len(data), 8 + _u32(data, 4))
    icons: list[bytes] = []
    rates: list[int] = []
    sequence: list[int] = []
    frame_count = 0
    default_rate = 6

    # Recursive iterator keeps exact payload offsets for nested LIST frames.
    def walk_exact(start: int, end: int) -> None:
        nonlocal frame_count, default_rate, rates, sequence
        position = start
        while position + 8 <= end:
            chunk_id = data[position:position + 4]
            size = _u32(data, position + 4)
            payload_start = position + 8
            payload_end = payload_start + size
            if payload_end > end:
                return
            payload = data[payload_start:payload_end]
            if chunk_id == b"LIST" and len(payload) >= 4 and payload[:4] == b"fram":
                walk_exact(payload_start + 4, payload_end)
            elif chunk_id == b"icon":
                icons.append(payload)
            elif chunk_id == b"anih" and len(payload) >= 36:
                fields = struct.unpack_from("<9I", payload, 0)
                frame_count = fields[1]
                default_rate = fields[7] or 6
            elif chunk_id == b"rate" and len(payload) >= 4:
                rates = list(struct.unpack_from(f"<{len(payload) // 4}I", payload, 0))
            elif chunk_id == b"seq " and len(payload) >= 4:
                sequence = list(struct.unpack_from(f"<{len(payload) // 4}I", payload, 0))
            position = payload_end + (size & 1)

    walk_exact(12, riff_end)
    if not icons:
        return []
    decoded: list[CursorFrame | None] = [
        _closest_frame(_parse_cur_blob(icon), preferred_size) for icon in icons
    ]
    if not any(frame is not None for frame in decoded):
        return []
    order = sequence or list(range(len(decoded)))
    if frame_count > 0:
        order = order[:frame_count]
    frames: list[CursorFrame] = []
    for index, icon_index in enumerate(order):
        if not 0 <= icon_index < len(decoded):
            continue
        frame = decoded[icon_index]
        if frame is None:
            continue
        image, xhot, yhot, _delay = frame
        rate = rates[index] if index < len(rates) else default_rate
        delay = max(1, round(rate * 1000 / 60))
        frames.append((image.copy(), xhot, yhot, delay))
    return frames


def validate_windows_cursor_bytes(data: bytes) -> bool:
    """Validate container bounds before installing an imported CUR/ANI."""
    if len(data) > MAX_CURSOR_FILE_SIZE:
        return False
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"ACON":
        riff_end = 8 + _u32(data, 4)
        if riff_end > len(data) or riff_end < 12:
            return False

        def valid_chunks(start: int, end: int) -> tuple[bool, int]:
            position = start
            icons = 0
            while position + 8 <= end:
                size = _u32(data, position + 4)
                payload_start = position + 8
                payload_end = payload_start + size
                if payload_end > end:
                    return False, icons
                chunk_id = data[position:position + 4]
                if chunk_id == b"icon":
                    icons += 1
                    if not _valid_cur_directory(data[payload_start:payload_end]):
                        return False, icons
                elif chunk_id == b"LIST" and size >= 4 and data[payload_start:payload_start + 4] == b"fram":
                    valid, nested = valid_chunks(payload_start + 4, payload_end)
                    if not valid:
                        return False, icons
                    icons += nested
                position = payload_end + (size & 1)
            return position == end, icons

        valid, icon_count = valid_chunks(12, riff_end)
        return valid and icon_count > 0
    return _valid_cur_directory(data)


def _valid_cur_directory(data: bytes) -> bool:
    if len(data) < 22:
        return False
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or not 0 < count <= 256 or 6 + count * 16 > len(data):
        return False
    for index in range(count):
        offset = 6 + index * 16
        size, image_offset = struct.unpack_from("<II", data, offset + 8)
        if size < 4 or image_offset < 6 + count * 16 or image_offset + size > len(data):
            return False
        payload = data[image_offset:image_offset + size]
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            if len(payload) < 40 or _u32(payload, 0) < 40 or _u32(payload, 0) > len(payload):
                return False
    return True


def parse_windows_cursor(filepath: Path, preferred_size: int = 24) -> list[CursorFrame]:
    """Decode a CUR/ANI file into Qt images with hotspot and frame delays."""
    filepath = Path(filepath)
    try:
        if filepath.stat().st_size > MAX_CURSOR_FILE_SIZE:
            return []
        data = filepath.read_bytes()
    except OSError:
        return []
    if filepath.suffix.lower() == ".ani" or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"ACON"):
        return _parse_ani_blob(data, preferred_size)
    return _select_size(_parse_cur_blob(data), preferred_size)
