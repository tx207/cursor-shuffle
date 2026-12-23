"""Bounded Windows cursor decoding from the published binary formats."""
import io
import struct
from dataclasses import replace

from .models import AnimFrame, ConvertOptions, CursorBitmap, CursorFormatError, DecodedCursor

_MAX_DIM = 512
_MAX_FILE = 32 * 1024 * 1024
_MAX_FRAMES = 1024
_MAX_DECODED = 128 * 1024 * 1024
_PNG = b'\x89PNG\r\n\x1a\n'


def _dimensions(w, h):
    if not 0 < w <= _MAX_DIM or not 0 < h <= _MAX_DIM:
        raise CursorFormatError('Cursor dimensions exceed the supported limit')


def _channel(value, mask):
    if not mask:
        return 0
    shift = (mask & -mask).bit_length() - 1
    bits = mask >> shift
    return ((value & mask) >> shift) * 255 // bits


def decode_dib(data: bytes, options: ConvertOptions) -> tuple[bytes, int, int]:
    if len(data) < 40:
        raise CursorFormatError('Truncated DIB header')
    size, w, stored_h, planes, bpp, compression, _, _, _, used, _ = struct.unpack_from('<IiiHHIIiiII', data)
    if size < 40 or size > len(data) or planes != 1 or w <= 0 or not stored_h or abs(stored_h) % 2:
        raise CursorFormatError('Invalid DIB header')
    h = abs(stored_h) // 2
    _dimensions(w, h)
    if bpp not in (1, 4, 8, 16, 24, 32):
        raise CursorFormatError(f'Unsupported DIB depth: {bpp}')
    if compression not in (0, 3) or (compression == 3 and bpp not in (16, 24, 32)):
        raise CursorFormatError(f'Unsupported DIB compression: {compression}')
    pos = size
    masks = (0x7c00, 0x03e0, 0x001f, 0) if bpp == 16 else (0x00ff0000, 0x0000ff00, 0x000000ff, 0xff000000)
    if compression == 3:
        if size == 40:
            if len(data) < pos + 12:
                raise CursorFormatError('Truncated DIB masks')
            masks = (*struct.unpack_from('<III', data, pos), 0)
            pos += 12
        elif size >= 52:
            masks = (*struct.unpack_from('<III', data, 40), struct.unpack_from('<I', data, 52)[0] if size >= 56 else 0)
        else:
            raise CursorFormatError('Truncated DIB masks')
        combined = 0
        for mask in masks:
            if mask:
                shifted = mask >> ((mask & -mask).bit_length() - 1)
                if mask & combined or shifted & (shifted + 1) or mask >= (1 << bpp):
                    raise CursorFormatError('Invalid DIB masks')
                combined |= mask
        if not all(masks[:3]):
            raise CursorFormatError('Invalid DIB masks')
    palette = []
    if bpp <= 8:
        count = used or (1 << bpp)
        if count > (1 << bpp) or pos + 4 * count > len(data):
            raise CursorFormatError('Truncated or invalid DIB palette')
        palette = [(data[i+2], data[i+1], data[i]) for i in range(pos, pos + count * 4, 4)]
        pos += count * 4
    stride = ((w * bpp + 31) // 32) * 4
    mask_stride = ((w + 31) // 32) * 4
    mask_pos = pos + stride * h
    if mask_pos + mask_stride * h > len(data):
        raise CursorFormatError('Truncated DIB pixels or AND mask')
    pixels = []
    has_alpha = False
    for y in range(h):
        row = y if stored_h < 0 else h - 1 - y
        p = pos + row * stride
        m = mask_pos + row * mask_stride
        for x in range(w):
            bit = (data[m + x // 8] >> (7 - x % 8)) & 1
            if bpp <= 8:
                shift = 8 - bpp - ((x * bpp) % 8)
                index = (data[p + x * bpp // 8] >> shift) & ((1 << bpp) - 1)
                if index >= len(palette):
                    raise CursorFormatError('Invalid DIB palette index')
                r, g, b = palette[index]
                a = 0
            elif bpp == 24:
                pixel = data[p + x * 3:p + x * 3 + 3]
                if compression == 3:
                    value = int.from_bytes(pixel, 'little')
                    r, g, b = (_channel(value, mask) for mask in masks[:3])
                else:
                    b, g, r = pixel
                a = 0
            elif bpp == 16:
                value = struct.unpack_from('<H', data, p + x * 2)[0]
                r, g, b = (_channel(value, mask) for mask in masks[:3])
                a = 0
            else:
                value = struct.unpack_from('<I', data, p + x * 4)[0]
                r, g, b, a = (_channel(value, mask) for mask in masks)
                has_alpha |= bool(a)
            pixels.append((r, g, b, a, bit))
    result = bytearray()
    for r, g, b, a, bit in pixels:
        if bpp == 32:
            # The AND mask only counts where the image has no alpha of its own.
            a = a if has_alpha else (0 if bit else 255)
        elif not bit:
            a = 255
        elif not (r or g or b) or options.xor_policy == 'transparent':
            r = g = b = a = 0
        elif options.xor_policy == 'black':
            r = g = b = 0
            a = 255
        elif options.xor_policy == 'invert_opaque':
            r, g, b, a = 255-r, 255-g, 255-b, 255
        else:
            raise ValueError('Invalid XOR policy')
        result.extend((r, g, b, a))
    return bytes(result), w, h


def _decode_png(payload: bytes) -> tuple[bytes, int, int]:
    """Decode a PNG-backed cursor image to straight-alpha RGBA.

    The app only needs Qt to run, so importing must also work where Pillow is
    not installed (an older ``.venv``, a system Python): Qt decodes there.
    """
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        return _decode_png_with_qt(payload)
    try:
        with Image.open(io.BytesIO(payload)) as im:
            if im.format != 'PNG':
                raise CursorFormatError('Invalid PNG')
            w, h = im.size
            _dimensions(w, h)
            return im.convert('RGBA').tobytes(), w, h
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise CursorFormatError('Invalid PNG cursor image') from exc


def _decode_png_with_qt(payload: bytes) -> tuple[bytes, int, int]:
    from PySide6.QtGui import QImage

    # Qt decodes everything at once, so check the declared size before it does.
    if len(payload) < 24 or payload[12:16] != b'IHDR':
        raise CursorFormatError('Invalid PNG cursor image')
    _dimensions(*struct.unpack_from('>II', payload, 16))
    image = QImage.fromData(payload, 'PNG')
    if image.isNull():
        raise CursorFormatError('Invalid PNG cursor image')
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return bytes(image.constBits()), image.width(), image.height()


def decode_cur(data: bytes, options: ConvertOptions | None = None, *, allow_ico=False) -> DecodedCursor:
    options = options or ConvertOptions()
    if len(data) > _MAX_FILE or len(data) < 6:
        raise CursorFormatError('Invalid cursor file size')
    reserved, kind, count = struct.unpack_from('<HHH', data)
    if reserved or kind not in ((1, 2) if allow_ico else (2,)) or not 1 <= count <= 256 or len(data) < 6 + 16 * count:
        raise CursorFormatError('Invalid cursor directory')
    sizes = {}
    decoded_size = 0
    for i in range(count):
        dw, dh, _, _, h1, h2, length, offset = struct.unpack_from('<BBBBHHII', data, 6 + i * 16)
        if not length or offset < 6 + 16 * count or offset + length > len(data):
            raise CursorFormatError('Cursor image extends beyond input')
        payload = data[offset:offset + length]
        if payload.startswith(_PNG):
            rgba, w, h = _decode_png(payload)
            depth = 32
        else:
            rgba, w, h = decode_dib(payload, options)
            depth = struct.unpack_from('<H', payload, 14)[0]
        decoded_size += len(rgba)
        if decoded_size > _MAX_DECODED:
            raise CursorFormatError('Cursor exceeds decoded size limit')
        nominal = max(dw or 256, dh or 256, w, h)
        image = CursorBitmap(rgba, w, h, min(h1, w-1) if kind == 2 else 0, min(h2, h-1) if kind == 2 else 0, nominal)
        quality = (depth, w*h)
        if nominal not in sizes or quality > sizes[nominal][0]:
            sizes[nominal] = quality, image
    return DecodedCursor([AnimFrame([sizes[n][1] for n in sorted(sizes)])])


def _chunks(data, start, end):
    while start < end:
        if end - start < 8:
            raise CursorFormatError('Truncated RIFF chunk header')
        name, size = struct.unpack_from('<4sI', data, start)
        begin = start + 8
        # Tools miscount the size of containers.  What they hold is checked by itself.
        size = min(size, end - begin) if name == b'LIST' else size
        if begin + size > end:
            raise CursorFormatError('Truncated RIFF chunk')
        yield name, data[begin:begin+size]
        start = begin + size + (size & 1)


def decode_ani(data: bytes, options: ConvertOptions | None = None) -> DecodedCursor:
    options = options or ConvertOptions()
    if options.default_jiffy_rate <= 0 or options.min_delay_ms < 1:
        raise ValueError('Animation rates must be positive')
    if len(data) < 12 or len(data) > _MAX_FILE:
        raise CursorFormatError('Invalid animation file size')
    magic, size, form = struct.unpack_from('<4sI4s', data)
    if magic != b'RIFF' or form != b'ACON' or size < 4:
        raise CursorFormatError('Invalid RIFF ACON header')
    header = None
    raw, sequence, rates = [], [], []
    decoded_bytes = 0
    # Many tools write the size of the whole file here, 8 bytes too many.
    for name, payload in _chunks(data, 12, min(8 + size, len(data))):
        if name == b'anih':
            if len(payload) < 36:
                raise CursorFormatError('Truncated animation header')
            header = struct.unpack_from('<9I', payload)
            if header[0] < 36 or header[1] > _MAX_FRAMES or header[2] > _MAX_FRAMES:
                raise CursorFormatError('Invalid animation header')
        elif name in (b'seq ', b'rate'):
            if len(payload) % 4 or len(payload) // 4 > _MAX_FRAMES:
                raise CursorFormatError('Invalid animation sequence or rate')
            values = list(struct.unpack(f'<{len(payload)//4}I', payload))
            if name == b'seq ':
                sequence = values
            else:
                rates = values
        elif name == b'LIST' and payload[:4] == b'fram':
            for item, blob in _chunks(payload, 4, len(payload)):
                if item == b'icon':
                    frame = decode_cur(blob, options, allow_ico=True).frames[0]
                    decoded_bytes += sum(len(image.rgba) for image in frame.images)
                    if len(raw) >= _MAX_FRAMES or decoded_bytes > _MAX_DECODED:
                        raise CursorFormatError('Animation exceeds resource limit')
                    raw.append(frame)
    if header is None or not raw or not (header[8] & 1):
        raise CursorFormatError('Animation is missing icon frames or header')
    # The header may announce a sequence the file does not have: play the images in order.
    order = sequence or list(range(len(raw)))
    frames = []
    total = 0
    for step, index in enumerate(order):
        if index >= len(raw):
            raise CursorFormatError('Animation sequence index out of range')
        jiffy = (rates[step] if step < len(rates) else header[7]) or options.default_jiffy_rate
        delay = max(options.min_delay_ms, round(jiffy * 1000 / 60))
        images = [replace(image) for image in raw[index].images]
        total += sum(len(image.rgba) for image in images)
        if total > _MAX_DECODED:
            raise CursorFormatError('Animation exceeds decoded size limit')
        frames.append(AnimFrame(images, delay))
    return DecodedCursor(frames)


def decode(data: bytes, options: ConvertOptions | None = None) -> DecodedCursor:
    return decode_ani(data, options) if data.startswith(b'RIFF') else decode_cur(data, options)
