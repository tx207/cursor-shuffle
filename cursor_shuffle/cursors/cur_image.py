"""Small, bounded decoder for Windows CUR and ANI cursor images.

The decoder covers PNG-backed cursors and uncompressed DIB cursors (1/4/8/
16/24/32 bpp), including hotspots, AND transparency masks and ANI rate/sequence
chunks.  It is used for previews only; Windows itself consumes the original
files when a theme is applied.  Pictures come out as in ``wincursor``, which
converts the same files for Linux.
"""

from __future__ import annotations

import struct
import sys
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

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# AND-mask byte -> the alpha of the eight pixels it stands for (a set bit is transparent).
_MASK_ALPHA = tuple(
    bytes(0 if byte & (0x80 >> bit) else 255 for bit in range(8)) for byte in range(256)
)


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _i32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<i", data, offset)[0]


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
    if compression != 0:
        return _decode_rare_dib(payload, xhot, yhot) if cursor else None

    top_down = stored_height < 0
    colors_used = _u32(payload, 32) if header_size >= 40 else 0
    pixel_offset = header_size
    palette = b""  # BGRX quads
    if bpp <= 8:
        color_count = colors_used or (1 << bpp)
        if color_count <= 0 or color_count > 256:
            return None
        palette_end = pixel_offset + color_count * 4
        if palette_end > len(payload):
            return None
        palette = payload[pixel_offset:palette_end]
        pixel_offset = palette_end

    row_stride = ((width * bpp + 31) // 32) * 4
    pixels_end = pixel_offset + row_stride * height
    if pixel_offset < 0 or pixels_end > len(payload):
        return None
    mask_stride = ((width + 31) // 32) * 4
    has_mask = pixels_end + mask_stride * height <= len(payload)
    # 32 bpp rows have no padding, so every fourth byte is the alpha channel.
    # A file that leaves it all zero relies on the AND mask alone.
    has_alpha = bpp == 32 and bool(payload[pixel_offset + 3 : pixels_end : 4].strip(b"\x00"))

    pixels = bytearray()
    for y in range(height):
        source_y = y if top_down else height - 1 - y
        start = pixel_offset + source_y * row_stride
        line = _bgra_row(payload[start : start + row_stride], width, bpp, palette)
        if line is None:
            return None
        if not has_alpha:  # The mask only counts where the image has no alpha of its own.
            start = pixels_end + source_y * mask_stride
            mask = payload[start : start + mask_stride] if has_mask else bytes(mask_stride)
            line[3::4] = alpha = b"".join(map(_MASK_ALPHA.__getitem__, mask))[:width]
            for x in range(width if bpp < 32 else 0):
                pixel = line[x * 4 : x * 4 + 3]
                if not alpha[x] and any(pixel):
                    # This pixel inverts whatever is behind it, as in the
                    # classic text cursor.  Drawn opaque, or nothing would show.
                    line[x * 4 : x * 4 + 4] = bytes((255 - pixel[0], 255 - pixel[1], 255 - pixel[2], 255))
        pixels += line

    if sys.byteorder != "little":  # ARGB32 is B, G, R, A only on little-endian
        pixels[0::4], pixels[1::4], pixels[2::4], pixels[3::4] = (
            pixels[3::4], pixels[2::4], pixels[1::4], pixels[0::4],
        )
    image = QImage(bytes(pixels), width, height, width * 4, QImage.Format.Format_ARGB32).copy()
    return image, xhot, yhot, 0


def _decode_rare_dib(payload: bytes, xhot: int, yhot: int) -> CursorFrame | None:
    """A DIB with bit fields, which only the converter reads; anything else is refused."""
    from PySide6.QtGui import QImage

    from cursor_engines.wincursor.decode import decode_dib
    from cursor_engines.wincursor.models import ConvertOptions, CursorFormatError

    try:
        rgba, width, height = decode_dib(payload, ConvertOptions())
    except CursorFormatError:
        return None
    return QImage(rgba, width, height, width * 4, QImage.Format.Format_RGBA8888).copy(), xhot, yhot, 0


def _bgra_row(row: bytes, width: int, bpp: int, palette: bytes) -> bytearray | None:
    """One DIB row as B, G, R, A bytes; ``None`` for an out-of-range palette index."""
    if bpp == 32:
        return bytearray(row[: width * 4])
    line = bytearray(b"\xff") * (width * 4)
    if bpp == 24:
        for channel in range(3):
            line[channel::4] = row[channel : width * 3 : 3]
    elif bpp == 16:
        for x, value in enumerate(struct.unpack_from(f"<{width}H", row)):
            line[x * 4 : x * 4 + 3] = (
                (value & 0x1F) * 255 // 31,
                ((value >> 5) & 0x1F) * 255 // 31,
                ((value >> 10) & 0x1F) * 255 // 31,
            )
    else:
        if bpp == 8:
            indices = row[:width]
        elif bpp == 4:
            indices = bytes(n for byte in row for n in (byte >> 4, byte & 0x0F))[:width]
        else:
            indices = bytes((byte >> shift) & 1 for byte in row for shift in range(7, -1, -1))[:width]
        if max(indices) >= len(palette) // 4:
            return None
        for channel in range(3):
            line[channel::4] = indices.translate(palette[channel::4].ljust(256, b"\x00"))
    return line


def _decode_image(payload: bytes, xhot: int, yhot: int, *, cursor: bool) -> CursorFrame | None:
    if not payload.startswith(_PNG_MAGIC):
        return _decode_dib(payload, xhot, yhot, cursor=cursor)
    from PySide6.QtGui import QImage

    image = QImage.fromData(payload)
    if (
        image.isNull()
        or image.width() > MAX_PREVIEW_DIMENSION
        or image.height() > MAX_PREVIEW_DIMENSION
        or image.width() * image.height() > MAX_IMAGE_PIXELS
    ):
        return None
    return image, xhot, yhot, 0


def _image_rank(payload: bytes, preferred_size: int, *, cursor: bool) -> tuple[int, int, int]:
    """Sort key read from the image header: nearest size, then deepest colour."""
    width = height = bpp = 0
    if payload.startswith(_PNG_MAGIC) and len(payload) >= 24:
        width, height = struct.unpack_from(">II", payload, 16)
        bpp = 32
    elif len(payload) >= 16:
        width = _i32(payload, 4)
        height = abs(_i32(payload, 8)) // (2 if cursor else 1)
        bpp = _u16(payload, 14)
    return abs(width - preferred_size) + abs(height - preferred_size), -width, -bpp


def _best_frame(data: bytes, preferred_size: int) -> CursorFrame | None:
    """Decode the image of a CUR/ICO directory closest to ``preferred_size``.

    The entries are one cursor at several sizes and colour depths, so only one
    is needed; an unsupported one falls back to the next best.
    """
    if len(data) < 6:
        return None
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or not 0 < count <= 256:
        return None
    if 6 + count * 16 > len(data):
        return None
    images = []
    for index in range(count):
        xhot, yhot, size, image_offset = struct.unpack_from("<HHII", data, 6 + index * 16 + 4)
        if size == 0 or image_offset + size > len(data):
            continue
        payload = data[image_offset : image_offset + size]
        rank = _image_rank(payload, preferred_size, cursor=kind == 2)
        images.append((rank, index, xhot, yhot, payload))
    for _rank, _index, xhot, yhot, payload in sorted(images):
        frame = _decode_image(payload, xhot, yhot, cursor=kind == 2)
        if frame is not None:
            return frame
    return None


def _parse_ani_blob(data: bytes, preferred_size: int) -> list[CursorFrame]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"ACON":
        return []
    riff_end = min(len(data), 8 + _u32(data, 4))
    icons: list[bytes] = []
    rates: list[int] = []
    sequence: list[int] = []
    default_rate = 0

    # Recursive iterator keeps exact payload offsets for nested LIST frames.
    def walk_exact(start: int, end: int) -> None:
        nonlocal default_rate, rates, sequence
        position = start
        while position + 8 <= end:
            chunk_id = data[position:position + 4]
            payload_start = position + 8
            size = _chunk_size(data, position, end)
            payload_end = payload_start + size
            if payload_end > end:
                return
            payload = data[payload_start:payload_end]
            if chunk_id == b"LIST" and len(payload) >= 4 and payload[:4] == b"fram":
                walk_exact(payload_start + 4, payload_end)
            elif chunk_id == b"icon":
                icons.append(payload)
            elif chunk_id == b"anih" and len(payload) >= 36:
                default_rate = _u32(payload, 28)
            elif chunk_id == b"rate" and len(payload) >= 4:
                rates = list(struct.unpack_from(f"<{len(payload) // 4}I", payload, 0))
            elif chunk_id == b"seq " and len(payload) >= 4:
                sequence = list(struct.unpack_from(f"<{len(payload) // 4}I", payload, 0))
            position = payload_end + (size & 1)

    walk_exact(12, riff_end)
    if not icons:
        return []
    decoded = [_best_frame(icon, preferred_size) for icon in icons]
    if not any(frame is not None for frame in decoded):
        return []
    # As many steps as the converter takes: a small file can announce millions.
    order = (sequence or list(range(len(decoded))))[:1024]
    frames: list[CursorFrame] = []
    for index, icon_index in enumerate(order):
        if not 0 <= icon_index < len(decoded):
            continue
        frame = decoded[icon_index]
        if frame is None:
            continue
        image, xhot, yhot, _delay = frame
        rate = (rates[index] if index < len(rates) else default_rate) or 4
        delay = max(16, round(rate * 1000 / 60))
        frames.append((image, xhot, yhot, delay))
    return frames


def _chunk_size(data: bytes, position: int, end: int) -> int:
    """Size of the RIFF chunk at ``position``, which has to end before ``end``.

    Tools miscount the size of containers, so those are cut to what is there:
    the chunks inside are checked by themselves.
    """
    size = _u32(data, position + 4)
    return min(size, end - position - 8) if data[position:position + 4] == b"LIST" else size


def validate_windows_cursor_bytes(data: bytes) -> bool:
    """Validate container bounds before installing an imported CUR/ANI."""
    if len(data) > MAX_CURSOR_FILE_SIZE:
        return False
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"ACON":
        # Many tools write the size of the whole file here, 8 bytes too many.
        riff_end = min(8 + _u32(data, 4), len(data))
        if riff_end < 12:
            return False

        def valid_chunks(start: int, end: int) -> tuple[bool, int]:
            position = start
            icons = 0
            while position + 8 <= end:
                size = _chunk_size(data, position, end)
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
            return position in (end, end + 1), icons  # The last padding byte may be missing.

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
    # By content: a remapped cursor keeps its role's file name, so an animated
    # image can sit in a .cur file and a static one in a .ani file.
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"ACON":
        return _parse_ani_blob(data, preferred_size)
    frame = _best_frame(data, preferred_size)
    return [] if frame is None else [frame]
