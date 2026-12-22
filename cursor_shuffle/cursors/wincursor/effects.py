"""Scale and shadow using a headless Pillow image backend."""
import math

from .models import ConvertOptions, CursorBitmap, CursorFormatError


def apply_effects(bitmap: CursorBitmap, options: ConvertOptions) -> CursorBitmap:
    if not math.isfinite(options.scale) or options.scale <= 0:
        raise ValueError('Scale must be positive and finite')
    w, h = max(1, round(bitmap.width * options.scale)), max(1, round(bitmap.height * options.scale))
    if max(w, h) > 512:
        raise CursorFormatError('Scaled cursor exceeds dimension limit')
    x, y = min(w-1, round(bitmap.xhot * options.scale)), min(h-1, round(bitmap.yhot * options.scale))
    nominal = max(1, round(bitmap.nominal * options.scale))
    if (w, h) == (bitmap.width, bitmap.height) and not options.shadow:
        # Every import in the app takes this path; it must not require Pillow.
        return CursorBitmap(bitmap.rgba, w, h, x, y, nominal)
    from PIL import Image, ImageFilter

    im = Image.frombytes('RGBA', (bitmap.width, bitmap.height), bitmap.rgba)
    if (w, h) != im.size:
        im = im.resize((w, h), Image.Resampling.LANCZOS)
    if options.shadow:
        radius = max(0.0, nominal * options.shadow_blur_ratio)
        dx = round(nominal * options.shadow_offset_ratio[0])
        dy = round(nominal * options.shadow_offset_ratio[1])
        if not math.isfinite(radius) or radius > 512 or abs(dx) > 512 or abs(dy) > 512:
            raise ValueError('Shadow parameters exceed limits')
        margin = math.ceil(radius * 4)
        left, top = margin + max(0, -dx), margin + max(0, -dy)
        right, bottom = margin + max(0, dx), margin + max(0, dy)
        size = (w + left + right, h + top + bottom)
        if max(size) > 2048:
            raise CursorFormatError('Shadow canvas exceeds limit')
        alpha = Image.new('L', size)
        alpha.paste(im.getchannel('A'), (left + dx, top + dy))
        alpha = alpha.filter(ImageFilter.GaussianBlur(radius))
        opacity = options.shadow_color[3]
        alpha = alpha.point(lambda a: (a * opacity + 127) // 255)
        shadow = Image.new('RGBA', size, (*options.shadow_color[:3], 0))
        shadow.putalpha(alpha)
        layer = Image.new('RGBA', size)
        layer.paste(im, (left, top))
        im = Image.alpha_composite(shadow, layer)
        x, y = x + left, y + top
    return CursorBitmap(im.tobytes(), im.width, im.height, x, y, nominal)
