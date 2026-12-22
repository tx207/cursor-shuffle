"""Encode and inspect the standard Xcursor image chunks."""
import struct
from collections import defaultdict

from .effects import apply_effects
from .models import AnimFrame, ConvertOptions, CursorBitmap, CursorFormatError, DecodedCursor

_TYPE = 0xfffd0002


def encode_xcursor(cursor: DecodedCursor, options: ConvertOptions | None = None) -> bytes:
    options = options or ConvertOptions()
    items = []
    for frame in cursor.frames:
        for bitmap in frame.images:
            im = apply_effects(bitmap, options)
            if not (1 <= im.width <= 0x7fff and 1 <= im.height <= 0x7fff and 0 <= im.xhot < im.width and 0 <= im.yhot < im.height and frame.delay_ms >= 0 and len(im.rgba) == im.width * im.height * 4):
                raise CursorFormatError('Invalid output cursor image')
            pixels = bytearray()
            for i in range(0, len(im.rgba), 4):
                r, g, b, a = im.rgba[i:i+4]
                pixels.extend(((b*a+127)//255, (g*a+127)//255, (r*a+127)//255, a))
            delay = frame.delay_ms if len(cursor.frames) > 1 else 0
            chunk = struct.pack('<9I', 36, _TYPE, im.nominal, 1, im.width, im.height, im.xhot, im.yhot, delay) + pixels
            items.append((im.nominal, chunk))
    if not items:
        raise CursorFormatError('Cursor has no images')
    items.sort(key=lambda item: item[0])
    offset = 16 + len(items) * 12
    toc, chunks = bytearray(), bytearray()
    for nominal, chunk in items:
        toc.extend(struct.pack('<III', _TYPE, nominal, offset))
        chunks.extend(chunk)
        offset += len(chunk)
    return struct.pack('<4sIII', b'Xcur', 16, 0x10000, len(items)) + toc + chunks


def read_xcursor(data: bytes) -> DecodedCursor:
    if len(data) < 16:
        raise CursorFormatError('Truncated Xcursor header')
    magic, header, _, count = struct.unpack_from('<4sIII', data)
    if magic != b'Xcur' or header < 16 or count > 65536 or header + 12 * count > len(data):
        raise CursorFormatError('Invalid Xcursor header')
    groups = defaultdict(list)
    decoded_bytes = 0
    for i in range(count):
        kind, nominal, off = struct.unpack_from('<III', data, header + i*12)
        if kind != _TYPE:
            continue
        if off + 36 > len(data):
            raise CursorFormatError('Truncated Xcursor chunk')
        length, ctype, subtype, version, w, h, x, y, delay = struct.unpack_from('<9I', data, off)
        if length < 36 or ctype != kind or subtype != nominal or version != 1 or not (0 < w <= 2048 and 0 < h <= 2048 and x < w and y < h) or off + length + 4*w*h > len(data):
            raise CursorFormatError('Invalid Xcursor chunk')
        decoded_bytes += 4 * w * h
        if decoded_bytes > 128 * 1024 * 1024:
            raise CursorFormatError('Xcursor exceeds decoded size limit')
        rgba = bytearray()
        pixels = data[off+length:off+length+4*w*h]
        for p in range(0, len(pixels), 4):
            b, g, r, a = pixels[p:p+4]
            rgba.extend((min(255, (r*255+a//2)//a) if a else 0, min(255, (g*255+a//2)//a) if a else 0, min(255, (b*255+a//2)//a) if a else 0, a))
        groups[nominal].append((CursorBitmap(bytes(rgba), w, h, x, y, nominal), delay))
    if not groups:
        raise CursorFormatError('No Xcursor images')
    frames = []
    for step in range(max(len(group) for group in groups.values())):
        images, delay = [], 0
        for group in groups.values():
            if step < len(group):
                image, delay = group[step]
                images.append(image)
        frames.append(AnimFrame(images, delay))
    return DecodedCursor(frames)
