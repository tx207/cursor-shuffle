"""Synthetic format fixtures; no cursor artwork is distributed with tests."""
import io
import os
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from cursor_shuffle.cursors.wincursor import (
    ConvertOptions, CursorFormatError, UnsafeArchiveError, convert_cursor_file,
    convert_theme_dir, convert_zip, decode_ani, decode_cur, encode_xcursor,
    read_xcursor,
)
from cursor_shuffle.cursors.wincursor.effects import apply_effects
from cursor_shuffle.cursors.windows_cursor import parse_install_inf


def png(w=2, h=2, color=(200, 100, 50, 128)):
    out = io.BytesIO()
    Image.new('RGBA', (w, h), color).save(out, format='PNG')
    return out.getvalue()


def cur(payloads, kind=2):
    data = bytearray(struct.pack('<HHH', 0, kind, len(payloads)))
    offset = 6 + 16 * len(payloads)
    blobs = bytearray()
    for w, h, x, y, blob in payloads:
        data.extend(struct.pack('<BBBBHHII', w % 256, h % 256, 0, 0, x, y, len(blob), offset))
        offset += len(blob)
        blobs.extend(blob)
    return bytes(data + blobs)


def dib(bpp, width, height=1, *, alpha=255, and_bits=0, compression=0):
    stride = ((width*bpp+31)//32)*4
    mask_stride = ((width+31)//32)*4
    palette = b''
    if bpp <= 8:
        palette = b''.join(bytes((i, i, i, 0)) for i in range(1 << bpp))
    header = struct.pack('<IiiHHIIiiII', 40, width, height*2, 1, bpp, compression, 0, 0, 0, 0, 0)
    masks = struct.pack('<III', *((0xf800, 0x7e0, 0x1f) if bpp == 16 else (0xff0000, 0xff00, 0xff)))
    masks = masks if compression == 3 else b''
    row = bytearray(stride)
    for x in range(width):
        if bpp <= 8:
            row[x*bpp//8] |= 1 << (8-bpp - (x*bpp % 8))
        elif bpp == 24:
            row[x*3:x*3+3] = b'\x32\x64\xc8'
        elif bpp == 16:
            row[x*2:x*2+2] = struct.pack('<H', 25 << 11 | 6 if compression == 3 else 25 << 10 | 6)
        else:
            row[x*4:x*4+4] = bytes((50, 100, 200, alpha))
    mask = bytearray(mask_stride)
    if and_bits:
        mask[0] = 0x80
    return header + masks + palette + bytes(row)*height + bytes(mask)*height


def chunk(name, data):
    return name + struct.pack('<I', len(data)) + data + (b'\0' if len(data) % 2 else b'')


def ani(icons, *, sequence=(1, 0, 1), rates=(2, 3, 0), default=0):
    hdr = struct.pack('<9I', 36, len(icons), len(sequence), 0, 0, 0, 0, default, 3)
    body = (chunk(b'JUNK', b'x') + chunk(b'anih', hdr) +
            chunk(b'seq ', struct.pack(f'<{len(sequence)}I', *sequence)) +
            chunk(b'rate', struct.pack(f'<{len(rates)}I', *rates)) +
            chunk(b'LIST', b'fram' + b''.join(chunk(b'icon', f) for f in icons)))
    return b'RIFF' + struct.pack('<I', len(body)+4) + b'ACON' + body


def test_png_hotspot_roundtrip_and_premultiply(tmp_path):
    source = tmp_path/'Arrow.cur'
    source.write_bytes(cur([(2, 2, 1, 1, png())]))
    output = tmp_path/'cursor'
    convert_cursor_file(source, output)
    data = output.read_bytes()
    assert data[:4] == b'Xcur'
    offset = struct.unpack_from('<I', data, 24)[0]
    assert data[offset+36:offset+40] == bytes((25, 50, 100, 128))
    image = read_xcursor(data).frames[0].images[0]
    assert (image.width, image.height, image.xhot, image.yhot) == (2, 2, 1, 1)
    assert image.rgba[:4] == bytes((199, 100, 50, 128))


def test_dib_alpha_and_and_fallback():
    transparent = bytearray(dib(32, 2, alpha=128))
    transparent[44:48] = b'\xff\xff\xff\x00'
    encoded = encode_xcursor(decode_cur(cur([(2, 1, 0, 0, transparent)])))
    offset = struct.unpack_from('<I', encoded, 24)[0] + 36
    assert encoded[offset:offset+8] == bytes((25, 50, 100, 128, 0, 0, 0, 0))
    image = decode_cur(cur([(2, 1, 0, 0, dib(32, 2, alpha=0, and_bits=1))])).frames[0].images[0]
    assert image.rgba[3::4] == b'\x00\xff'


@pytest.mark.parametrize('bpp,width', [(1, 17), (4, 19), (8, 19), (24, 17)])
def test_dib_odd_stride_and_xor_policy(bpp, width):
    blob = cur([(width, 1, 0, 0, dib(bpp, width, and_bits=1))])
    for policy, expected in [('transparent', 0), ('black', 255), ('invert_opaque', 255)]:
        bitmap = decode_cur(blob, ConvertOptions(xor_policy=policy)).frames[0].images[0]
        assert bitmap.rgba[3] == expected
        assert bitmap.rgba[7] == 255
        if policy == 'black':
            assert bitmap.rgba[:3] == b'\0\0\0'


def test_bitfields_and_multi_size_and_256():
    blob = cur([(1, 1, 5, 5, dib(32, 1, alpha=0, compression=3)),
                (256, 256, 3, 4, png(256, 256))])
    images = decode_cur(blob).frames[0].images
    assert [i.nominal for i in images] == [1, 256]
    assert (images[0].xhot, images[0].yhot) == (0, 0)
    assert images[0].rgba[3] == 255
    assert (images[1].width, images[1].height) == (256, 256)


def test_invalid_offsets_and_truncated():
    blob = cur([(2, 2, 0, 0, png())])
    for broken in (blob[:5], blob[:-1], blob[:18]+b'\xff\xff\xff\xff'+blob[22:]):
        with pytest.raises(CursorFormatError):
            decode_cur(broken)


def test_animation_padding_sequence_rate_and_ico():
    one = cur([(2, 2, 1, 1, png(color=(1, 2, 3, 255)))])
    two = cur([(2, 2, 5, 6, png(color=(4, 5, 6, 255)))], kind=1)
    decoded = decode_ani(ani([one, two]))
    assert [f.delay_ms for f in decoded.frames] == [33, 50, 67]
    assert [f.images[0].rgba[0] for f in decoded.frames] == [4, 1, 4]
    assert decoded.frames[0].images[0].xhot == 0
    assert decoded.frames[0].images[0] is not decoded.frames[2].images[0]
    assert len(read_xcursor(encode_xcursor(decoded)).frames) == 3
    with pytest.raises(CursorFormatError):
        decode_ani(ani([one], sequence=(3,), rates=(1,)))


def test_sizes_that_tools_miscount_do_not_matter():
    from cursor_shuffle.cursors.cur_image import validate_windows_cursor_bytes

    one = cur([(2, 2, 1, 1, png())])
    whole = ani([one, one])
    list_size = whole.index(b'LIST') + 4
    for position, size in (
        (4, len(whole)),  # the whole file, header included: many old packs
        (4, 10 * len(whole)),
        (list_size, len(whole) - list_size + 4),
    ):
        data = bytearray(whole)
        struct.pack_into('<I', data, position, size)
        assert validate_windows_cursor_bytes(bytes(data))
        assert decode_ani(bytes(data)) == decode_ani(whole)
        # A download that broke off is still noticed.
        assert not validate_windows_cursor_bytes(bytes(data[:-20]))
        with pytest.raises(CursorFormatError):
            decode_ani(bytes(data[:-20]))


def test_images_play_in_order_when_the_announced_sequence_is_missing():
    first, second = (cur([(2, 2, 0, 0, png(color=(shade, 0, 0, 255)))]) for shade in (1, 2))
    empty = ani([first, second], sequence=(), rates=())
    absent = empty.replace(b'seq ' + bytes(4), b'')
    assert len(absent) == len(empty) - 8
    for data in (empty, absent):
        assert [frame.images[0].rgba[0] for frame in decode_ani(data).frames] == [1, 2]


def test_preview_shows_what_the_converter_makes():
    pytest.importorskip('PySide6.QtGui', exc_type=ImportError)
    from PySide6.QtGui import QImage

    from cursor_shuffle.cursors.cur_image import _best_frame, _parse_ani_blob

    def pixels(image):
        converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
        return bytes(converted.constBits())

    # In every picture the mask covers the first pixel, which is not black: one
    # with alpha ignores the mask, any other inverts what is behind that pixel.
    for bpp, options in ((1, {}), (4, {}), (8, {}), (16, {}), (16, {'compression': 3}), (24, {}),
                         (32, {'alpha': 200}), (32, {'alpha': 0}), (32, {'compression': 3})):
        data = cur([(8, 1, 1, 0, dib(bpp, 8, and_bits=1, **options))])
        expected = decode_cur(data).frames[0].images[0]
        image, xhot, yhot, _delay = _best_frame(data, 8)
        assert (pixels(image), xhot, yhot) == (expected.rgba, 1, 0), (bpp, options)
        assert expected.rgba[3] == (0 if options.get('alpha') == 0 or 'compression' in options and bpp == 32
                                    else options.get('alpha', 255)), (bpp, options)

    # More steps than images, and steps without a delay of their own.
    icons = [cur([(2, 2, 0, 0, png(color=(shade, 0, 0, 255)))]) for shade in (1, 2, 3)]
    data = ani(icons, sequence=(0, 1, 2, 1, 0), rates=(2, 3, 0))
    preview, converted = _parse_ani_blob(data, 2), decode_ani(data).frames
    assert [pixels(frame[0]) for frame in preview] == [frame.images[0].rgba for frame in converted]
    assert [frame[3] for frame in preview] == [frame.delay_ms for frame in converted]


def test_endless_sequences_are_cut_short():
    pytest.importorskip('PySide6.QtGui', exc_type=ImportError)
    from cursor_shuffle.cursors.cur_image import _parse_ani_blob

    data = ani([cur([(2, 2, 0, 0, png())])], sequence=(0,) * 100_000)
    assert len(_parse_ani_blob(data, 32)) == 1024
    with pytest.raises(CursorFormatError):
        decode_ani(data)


def test_effects_scale_and_shadow():
    image = decode_cur(cur([(4, 4, 2, 2, png(4, 4))])).frames[0].images[0]
    scaled = apply_effects(image, ConvertOptions(scale=1.5))
    assert (scaled.width, scaled.height, scaled.xhot, scaled.yhot) == (6, 6, 3, 3)
    shadow = apply_effects(image, ConvertOptions(scale=1.5, shadow=True))
    assert shadow.width > 6 and shadow.height > 6
    assert shadow.xhot > 3 and shadow.yhot > 3


def test_pack_import_does_not_require_pillow(tmp_path):
    # An older .venv or a system Python may lack Pillow; importing must still work.
    # A subprocess blocks it before the app is imported, like a missing install.
    pack = tmp_path/'pack'
    pack.mkdir()
    static = cur([(2, 2, 1, 1, dib(32, 2, 2, alpha=200))])
    (pack/'Arrow.cur').write_bytes(static)
    (pack/'Wait.ani').write_bytes(ani([static, static], sequence=(0, 1), rates=(2, 2)))
    script = ('import sys; sys.modules["PIL"] = None\n'
              'from pathlib import Path\n'
              'from cursor_shuffle.cursors.windows_cursor import build_windows_theme\n'
              'build_windows_theme(Path(sys.argv[1]), Path(sys.argv[2]), native=False)\n')
    out = tmp_path/'themes'
    subprocess.run([sys.executable, '-c', script, str(pack), str(out)],
                   cwd=Path(__file__).resolve().parents[2], check=True)

    cursors = next(out.iterdir())/'cursors'
    assert read_xcursor((cursors/'left_ptr').read_bytes()).frames[0].images[0].rgba[3] == 200
    assert len(read_xcursor((cursors/'watch').read_bytes()).frames) == 2


def test_png_cursors_decode_the_same_without_pillow(monkeypatch):
    pytest.importorskip('PySide6.QtGui', exc_type=ImportError)
    rgba = Image.new('RGBA', (3, 2), (200, 100, 50, 128))
    rgba.putpixel((0, 0), (1, 2, 3, 0))
    palette = Image.new('P', (3, 2), 1)
    palette.putpalette([0, 0, 0, 200, 100, 50])
    palette.putpixel((0, 0), 0)
    variants = [(rgba, {}), (rgba.convert('RGB'), {}), (rgba.convert('LA'), {}),
                (palette, {'transparency': 0})]
    cursors = []
    for image, save_options in variants:
        out = io.BytesIO()
        image.save(out, format='PNG', **save_options)
        cursors.append(cur([(3, 2, 1, 1, out.getvalue())]))
    expected = [decode_cur(data) for data in cursors]
    monkeypatch.setitem(sys.modules, 'PIL', None)

    assert [decode_cur(data) for data in cursors] == expected


def test_broken_png_is_rejected_without_pillow(monkeypatch):
    pytest.importorskip('PySide6.QtGui', exc_type=ImportError)
    oversized = bytearray(png())
    struct.pack_into('>I', oversized, 16, 100_000)  # IHDR width
    truncated = png()[:40]
    monkeypatch.setitem(sys.modules, 'PIL', None)

    for blob in (bytes(oversized), truncated):
        with pytest.raises(CursorFormatError):
            decode_cur(cur([(2, 2, 0, 0, blob)]))


def test_inf_utf16_and_case_insensitive(tmp_path):
    folder = tmp_path/'pack'
    folder.mkdir()
    (folder/'Arrow.CUR').write_bytes(cur([(2, 2, 0, 0, png())]))
    (folder/'Hand.cur').write_bytes(cur([(2, 2, 1, 0, png())]))
    slots = ['%CUR_DIR%\\%pointer%'] + ['']*16
    text = '[DefaultInstall]\r\nAddReg=One,Two\r\n[One]\r\n' + 'HKCU,"Control Panel\\Cursors\\Schemes","%name%",0,"' + ','.join(slots) + '"\r\n[Two]\r\nHKCU,"Control Panel\\Cursors\\Schemes","Hand",0,"Hand.cur"\r\n[Strings]\r\nname="My Theme"\r\npointer="%actual%"\r\nactual="arrow.cur"\r\n'
    (folder/'install.inf').write_bytes(b'\xff\xfe'+text.encode('utf-16-le'))
    name, roles = parse_install_inf(folder/'install.inf')
    assert name == 'My Theme' and roles['default'].endswith('arrow.cur') and roles['pointer'] == 'Hand.cur'
    result = convert_theme_dir(folder, tmp_path/'themes')
    assert result.converted_files == 2
    assert (result.theme_path/'index.theme').is_file()
    links = list((result.theme_path/'cursors').iterdir())
    assert all(not p.is_symlink() or (not os.path.isabs(os.readlink(p)) and p.exists()) for p in links)
    assert 'Inherits=Adwaita' in (result.theme_path/'index.theme').read_text()


def test_archive_safety_and_headless(tmp_path):
    payload = cur([(2, 2, 1, 1, png())])
    for index, name in enumerate(('../evil.cur', '/evil.cur', 'C:/evil.cur')):
        archive = tmp_path/f'bad{index}.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr(name, payload)
        with pytest.raises(UnsafeArchiveError):
            convert_zip(archive, tmp_path/'out')
    archive = tmp_path/'ok.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('pack/arrow.cur', payload)
    result = convert_zip(archive, tmp_path/'out')
    assert (result.theme_path/'cursors/default').read_bytes().startswith(b'Xcur')
    source, dest = tmp_path/'file.cur', tmp_path/'result'
    source.write_bytes(payload)
    env = os.environ.copy()
    env.pop('DISPLAY', None)
    subprocess.run([sys.executable, '-m', 'cursor_shuffle.cursors.wincursor', str(source), str(dest)], env=env, check=True)
    assert dest.read_bytes().startswith(b'Xcur')


def test_failed_conversion_does_not_install_partial_theme(tmp_path):
    pack = tmp_path/'pack'
    pack.mkdir()
    (pack/'arrow.cur').write_bytes(b'corrupt')
    out = tmp_path/'out'
    with pytest.raises(CursorFormatError):
        convert_theme_dir(pack, out)
    assert not out.exists() or not list(out.iterdir())


def test_zip_symlink_count_and_size_limits(tmp_path, monkeypatch):
    from cursor_shuffle.core import archive_safe

    monkeypatch.setattr(archive_safe, 'MAX_ARCHIVE_MEMBERS', 3)
    monkeypatch.setattr(archive_safe, 'MAX_ARCHIVE_ENTRY_BYTES', 1000)
    archive = tmp_path/'symlink.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        info = zipfile.ZipInfo('arrow.cur')
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        z.writestr(info, '../../outside')
    with pytest.raises(UnsafeArchiveError):
        convert_zip(archive, tmp_path/'out')
    archive = tmp_path/'many.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for i in range(4):
            z.writestr(f'{i}.cur', b'')
    with pytest.raises(UnsafeArchiveError):
        convert_zip(archive, tmp_path/'out')
    archive = tmp_path/'large.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('large.cur', bytes(1001))
    with pytest.raises(UnsafeArchiveError):
        convert_zip(archive, tmp_path/'out')
    # Files the import does not need are left out, so they are no reason to refuse a pack.
    archive = tmp_path/'videos.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('pack/arrow.cur', cur([(2, 2, 1, 1, png())]))
        for i in range(4):
            z.writestr(f'pack/demo{i}.mp4', bytes(1001))
    assert convert_zip(archive, tmp_path/'out').roles_found == ['default']


def test_native_import_preserves_originals_and_unique_names(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    pack.mkdir()
    original = cur([(2, 2, 1, 1, png())])
    (pack/'Arrow.cur').write_bytes(original)
    (pack/'install.inf').write_text('[Strings]\nS_NAME="Test Pack"\n')
    first = build_windows_theme(pack, tmp_path/'themes', native=True)
    second = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert first.converted_files == 0 and first.copied_files >= 1
    assert (first.theme_path/'cursors'/'default.cur').read_bytes() == original
    assert first.theme_id == 'Test-Pack' and second.theme_id == 'Test-Pack-2'
    linux = convert_theme_dir(pack/'install.inf', tmp_path/'themes')
    assert (linux.theme_path/'cursors'/'default').read_bytes().startswith(b'Xcur')


def test_unsafe_inf_path_is_rejected(tmp_path):
    pack = tmp_path/'pack'
    pack.mkdir()
    (pack/'Arrow.cur').write_bytes(cur([(2, 2, 0, 0, png())]))
    (pack/'install.inf').write_text('[Strings]\nArrow="../Arrow.cur"\n')
    with pytest.raises(ValueError, match='Unsafe'):
        convert_theme_dir(pack, tmp_path/'themes')


def test_missing_default_and_optional_roles(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    pack.mkdir()
    for filename in ('Hand.cur', 'Pin.cur', 'Person.cur'):
        (pack/filename).write_bytes(cur([(2, 2, 0, 0, png())]))
    for native in (True, False):
        result = build_windows_theme(pack, tmp_path/f'themes-{native}', native=native)
        assert {'pointer', 'pin', 'person'} <= set(result.roles_found)
        cursors = result.theme_path/'cursors'
        assert list(cursors.glob('default*'))
        assert list(cursors.glob('pin*')) and list(cursors.glob('person*'))
        assert not any('default' in warning.lower() for warning in result.warnings)


def test_inf_resolves_case_insensitive_nested_path(tmp_path):
    pack = tmp_path/'pack'
    nested = pack/'Assets'
    nested.mkdir(parents=True)
    (nested/'Cursor.cur').write_bytes(cur([(2, 2, 0, 0, png())]))
    (pack/'install.inf').write_text('[Strings]\nArrow="assets\\CURSOR.cur"\n')
    result = convert_theme_dir(pack, tmp_path/'themes')
    assert result.roles_found == ['default']
    assert (result.theme_path/'cursors'/'default').read_bytes().startswith(b'Xcur')


def test_extended_and_bitfield_headers():
    # BI_BITFIELDS with a V4 header stores the alpha mask inside the header.
    base = dib(32, 1, alpha=128)
    header = bytearray(base[:40])
    struct.pack_into('<I', header, 0, 108)
    struct.pack_into('<I', header, 16, 3)
    masks = struct.pack('<IIII', 0xff0000, 0xff00, 0xff, 0xff000000)
    payload = bytes(header) + masks + bytes(108-56) + base[40:]
    image = decode_cur(cur([(1, 1, 0, 0, payload)])).frames[0].images[0]
    assert image.rgba == bytes((200, 100, 50, 128))
    payload24 = dib(24, 1, compression=3)
    image24 = decode_cur(cur([(1, 1, 0, 0, payload24)])).frames[0].images[0]
    assert image24.rgba == bytes((200, 100, 50, 255))


def test_import_uses_standard_cursor_names_and_relative_aliases(tmp_path):
    """Every supplied role keeps its own file, including otherwise-conflicting aliases."""
    from cursor_shuffle.cursors.windows_cursor import SYMLINK_ALIASES, XCURSOR_ROLE_NAMES
    from cursor_shuffle.cursors.xcursor import find_cursor_file, load_theme_info

    # Explicit expected names come from the Windows slot -> Xcursor contract,
    # not from the converter's own alias table.
    expected = {
        'default': ('Arrow.cur', 'left_ptr', ['default', 'arrow', 'top_left_arrow']),
        'help': ('Help.cur', 'question_arrow', ['help', 'whats_this', 'left_ptr_help',
                  'd9ce0ab605698f320427677b458ad60b', '5c6cd98b3f3ebcb1f9c7f1c204630408']),
        'progress': ('AppStarting.ani', 'left_ptr_watch', ['progress', 'half-busy',
                      '08e8e1c95fe2fc01f976f1e063a24ccd', '3ecb610c1bf2410f44200f48c40d3599']),
        'wait': ('Wait.cur', 'watch', ['wait', 'busy']),
        'crosshair': ('Crosshair.cur', 'crosshair', ['cross', 'tcross', 'cross_reverse', 'diamond_cross']),
        'text': ('IBeam.cur', 'xterm', ['text', 'ibeam', 'vertical-text']),
        'pencil': ('NWPen.cur', 'pencil', ['draft']),
        'not-allowed': ('No.cur', 'crossed_circle', ['not-allowed', 'forbidden', 'no-drop',
                        'dnd-no-drop', 'circle', '03b6e0fcb3499374a867c041f52298f0']),
        'size_ver': ('SizeNS.cur', 'sb_v_double_arrow', ['ns-resize', 'row-resize', 'n-resize',
                     's-resize', 'size_ver', 'v_double_arrow', 'top_side', 'bottom_side',
                     '00008160000006810000408080010102']),
        'size_hor': ('SizeWE.cur', 'sb_h_double_arrow', ['ew-resize', 'col-resize', 'e-resize',
                     'w-resize', 'size_hor', 'h_double_arrow', 'left_side', 'right_side',
                     '028006030e0e7ebffc7f7070c0600140']),
        'size_fdiag': ('SizeNWSE.cur', 'size_fdiag', ['nwse-resize', 'nw-resize', 'se-resize',
                       'top_left_corner', 'bottom_right_corner', 'c7088f0f3e6c8088236ef8e1e3e70000',
                       'bd_double_arrow']),
        'size_bdiag': ('SizeNESW.cur', 'size_bdiag', ['nesw-resize', 'ne-resize', 'sw-resize',
                       'top_right_corner', 'bottom_left_corner', 'fcf1c3c7cd4491d801f1e1c78f100000',
                       'fd_double_arrow']),
        'fleur': ('SizeAll.cur', 'fleur', ['move', 'all-scroll', 'size_all', 'grabbing',
                  'closedhand', 'dnd-move', '4498f0e0c1937ffe01fd06f973665830']),
        'up-arrow': ('UpArrow.cur', 'center_ptr', ['up-arrow', 'up_arrow', 'sb_up_arrow', 'right_ptr']),
        'pointer': ('Hand.cur', 'hand2', ['pointer', 'pointing_hand', 'hand1', 'grab', 'openhand',
                    '9d800788f1b08800ae810202386a0822', 'e29285e634086352946a0e7090d73106']),
        'pin': ('Pin.cur', 'pin', []),
        'person': ('Person.cur', 'person', []),
    }
    pack = tmp_path/'windows-pack'
    pack.mkdir()
    for i, (role, (filename, _, _)) in enumerate(expected.items()):
        icon = cur([(2, 2, 1, 1, png(color=(10+i, 20+i, 30+i, 255)))])
        if role == 'progress':
            other = cur([(2, 2, 0, 1, png(color=(120, 130, 140, 255)))])
            icon = ani([icon, other])
        (pack/filename).write_bytes(icon)
    result = convert_theme_dir(pack, tmp_path/'themes')
    cursors = result.theme_path/'cursors'
    assert result.converted_files == 17
    assert set(result.roles_found) == set(expected)
    assert not result.warnings
    assert len(set(XCURSOR_ROLE_NAMES.values())) == len(expected)

    # Confirm each role's actual binary is distinct and not replaced by a
    # link/fallback, even if another role has an alias of a similar name.
    pixels = set()
    for role, (_, canonical, _) in expected.items():
        path = cursors/canonical
        assert XCURSOR_ROLE_NAMES[role] == canonical
        assert path.is_file() and not path.is_symlink()
        pixels.add(read_xcursor(path.read_bytes()).frames[0].images[0].rgba)
        if role not in ('pin', 'person'):
            assert find_cursor_file(result.theme_path, role).read_bytes() == path.read_bytes()
    assert len(pixels) == len(expected)
    assert len(read_xcursor((cursors/'left_ptr_watch').read_bytes()).frames) == 3
    info = load_theme_info(result.theme_path)
    assert info and info['format'] == 'xcursor' and not info['missing_roles']

    if not (cursors/'default').is_symlink():
        pytest.skip('Symlink creation is unavailable; regular-file mapping was checked')
    for role, (_, canonical, aliases) in expected.items():
        for alias in aliases:
            link = cursors/alias
            assert link.is_symlink(), (role, alias)
            assert os.readlink(link) == canonical
            assert link.resolve(strict=True) == (cursors/canonical).resolve()
    # The expanded app-wide compatibility table must also have no collisions.
    owners = {}
    for role, aliases in SYMLINK_ALIASES.items():
        for name in (role, *aliases):
            assert name not in owners or owners[name] == role
            owners[name] = role
            path = cursors/name
            assert path.exists()
            if name != XCURSOR_ROLE_NAMES[role]:
                assert path.is_symlink() and os.readlink(path) == XCURSOR_ROLE_NAMES[role]


def test_missing_roles_use_canonical_fallback_without_link_cycles(tmp_path):
    pack = tmp_path/'pack'
    pack.mkdir()
    (pack/'Hand.cur').write_bytes(cur([(2, 2, 0, 0, png())]))
    result = convert_theme_dir(pack, tmp_path/'themes')
    cursors = result.theme_path/'cursors'
    assert result.roles_found == ['pointer']
    assert (cursors/'hand2').is_file() and not (cursors/'hand2').is_symlink()
    assert (cursors/'left_ptr').read_bytes() == (cursors/'hand2').read_bytes()
    assert not any("default" in warning.lower() for warning in result.warnings)
    if (cursors/'left_ptr').is_symlink():
        assert os.readlink(cursors/'left_ptr') == 'hand2'
        assert os.readlink(cursors/'default') == 'left_ptr'
        assert os.readlink(cursors/'xterm') == 'hand2'
        assert os.readlink(cursors/'text') == 'xterm'
        assert all(path.exists() for path in cursors.iterdir())


def test_decorated_filenames_choose_specific_windows_roles():
    from cursor_shuffle.cursors.windows_cursor import map_windows_filename

    cases = {
        'Custom Arrow (Working).ani': 'progress',
        'Custom UpArrow.cur': 'up-arrow',
        'Custom Handwriting.cur': 'pencil',
        'Custom Precision.cur': 'crosshair',
        'Custom Horizontal.cur': 'size_hor',
        'Custom Vertical.cur': 'size_ver',
        'Custom Diag1.cur': 'size_fdiag',
        'Custom Diag2.cur': 'size_bdiag',
        'Custom Not-Allowed.cur': 'not-allowed',
        # The names Windows itself shows, behind the name of a pack.
        'Pack Normal Select.ani': 'default',
        '[Stat] [IR] Diagonal Resize 1 v3.2.cur': 'size_fdiag',
        '[Stat] [IR] Diagonal Resize 2 v3.1.cur': 'size_bdiag',
        'Pack Location Select.cur': 'pin',
        'Pack Person Select.cur': 'person',
        # Short names, also from Linux and CSS.
        'work.ani': 'progress',
        '9-NS.cur': 'size_ver',
        'Pack 10 EW White.cur': 'size_hor',
        'nwse-resize.cur': 'size_fdiag',
        'left_ptr.cur': 'default',
        'left_ptr_watch.ani': 'progress',
        'xterm.cur': 'text',
        'Buttons New.cur': None,
    }
    for filename, role in cases.items():
        assert map_windows_filename(filename) == role, filename


def test_optional_only_cursor_can_supply_fallback(tmp_path):
    pack = tmp_path/'pack'
    pack.mkdir()
    (pack/'Pin.cur').write_bytes(cur([(2, 2, 0, 0, png())]))
    result = convert_theme_dir(pack, tmp_path/'themes')
    cursors = result.theme_path/'cursors'
    assert result.roles_found == ['pin']
    assert (cursors/'pin').is_file() and not (cursors/'pin').is_symlink()
    assert (cursors/'left_ptr').read_bytes() == (cursors/'pin').read_bytes()
    if (cursors/'left_ptr').is_symlink():
        assert os.readlink(cursors/'left_ptr') == 'pin'
        assert os.readlink(cursors/'default') == 'left_ptr'


def _cursor_files(folder, *names):
    """One cursor per name, each with its own colour so copies can be traced."""
    folder.mkdir(parents=True, exist_ok=True)
    blobs = {}
    for shade, name in enumerate(names, 1):
        blobs[name] = cur([(2, 2, 0, 0, png(color=(shade * 10 % 256, shade, 0, 255)))])
        (folder/name).write_bytes(blobs[name])
    return blobs


def _scheme_inf(path, title, *names, more='', encoding='utf-8'):
    """An installer INF listing ``names`` in the order of a Windows scheme."""
    files = ','.join(f'%10%\\%CUR_DIR%\\{name}' for name in names)
    path.write_text(
        '[DefaultInstall]\nAddReg=Scheme.Reg\n[Scheme.Reg]\n'
        f'HKCU,"Control Panel\\Cursors\\Schemes","%NAME%",,"{files}"\n'
        f'{more}[Strings]\nCUR_DIR="Cursors\\{title}"\nNAME="{title}"\n',
        encoding=encoding,
    )


def test_inf_of_any_name_beats_file_name_guessing(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    blobs = _cursor_files(pack, 'Help.cur', 'Arrow.cur', 'Text Alt.cur', 'Text.cur')
    # The author's choice differs from what the names suggest.
    _scheme_inf(pack/'Installer.inf', 'Named', 'Arrow.cur', 'Help.cur', '', '', '', 'Text Alt.cur')
    result = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert result.display_name == 'Named' and result.other_schemes == 0
    for role, name in (('default', 'Arrow.cur'), ('help', 'Help.cur'), ('text', 'Text Alt.cur')):
        assert (result.theme_path/'cursors'/f'{role}.cur').read_bytes() == blobs[name], role


def test_folder_of_several_schemes_is_not_mixed(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    blobs = _cursor_files(pack, 'a-arrow.cur', 'a-wait.cur', 'b-arrow.cur', 'b-help.cur', 'Pin.cur')
    _scheme_inf(pack/'1 First.inf', 'First', 'a-arrow.cur', '', '', 'a-wait.cur')
    _scheme_inf(pack/'2 Second.inf', 'Second', 'b-arrow.cur', 'b-help.cur')

    first = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert (first.display_name, first.other_schemes) == ('First', 1)
    # Nothing is borrowed from the other scheme or from unlisted files.
    assert sorted(first.roles_found) == ['default', 'wait']
    assert (first.theme_path/'cursors'/'help.cur').read_bytes() == blobs['a-arrow.cur']

    second = build_windows_theme(pack/'2 Second.inf', tmp_path/'themes', native=True)
    assert (second.display_name, second.other_schemes) == ('Second', 0)
    assert sorted(second.roles_found) == ['default', 'help']
    assert (second.theme_path/'cursors'/'default.cur').read_bytes() == blobs['b-arrow.cur']


def test_unrelated_inf_files_are_ignored(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    _cursor_files(pack, 'Arrow.cur', 'Wait.cur')
    (pack/'autorun.inf').write_text('[autorun]\nicon=setup.ico\n')
    (pack/'driver.inf').write_bytes(b';' * (1024 * 1024 + 1))
    result = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert result.display_name == 'pack' and sorted(result.roles_found) == ['default', 'wait']


def test_inf_in_a_windows_code_page(tmp_path):
    """Packs are written in the code page of their author's PC, without saying which."""
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    for title, filename, encoding in (
        ('割绳子 - 大', '正常选择.cur', 'gbk'),
        ('初音ミク', 'リンク.cur', 'cp932'),
        ('Größe', 'Zeiger für Größe.cur', 'cp1252'),
    ):
        pack = tmp_path/encoding
        blobs = _cursor_files(pack, filename, 'Arrow.cur')
        _scheme_inf(pack/'install.inf', title, filename, encoding=encoding)
        result = build_windows_theme(pack, tmp_path/'themes', native=True)
        assert result.display_name == title
        assert (result.theme_path/'cursors'/'default.cur').read_bytes() == blobs[filename]


def test_inf_values_that_windows_uses_at_once_come_first(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    blobs = _cursor_files(pack, '1.cur', '2.cur', '3.cur')
    direct = ''.join(
        f'HKCU,"Control Panel\\Cursors",{role},0x00020000,"%10%\\%CUR_DIR%\\{name}"\n'
        for role, name in (('Arrow', '1.cur'), ('Pin', '2.cur'), ('Person', '3.cur'))
    )
    # The scheme only counts once it is picked again, so nobody noticed that it
    # has the last two the wrong way round.
    _scheme_inf(pack/'install.inf', 'Both', '1.cur', *['']*14, '3.cur', '2.cur', more=direct)
    installers = [(pack/'install.inf').read_text(encoding='utf-8'), (
        '[DefaultInstall]\nAddReg=Wreg\n[Wreg]\n'
        'HKCU,"Control Panel\\Cursors",,0x00020000,"%SCHEME%"\n' + direct + '[Strings]\nSCHEME="Both"\n'
    )]
    for number, text in enumerate(installers):
        (pack/'install.inf').write_text(text, encoding='utf-8')
        result = build_windows_theme(pack, tmp_path/f'themes{number}', native=True)
        assert (result.display_name, result.roles_found) == ('Both', ['default', 'pin', 'person'])
        for role, name in (('default', '1.cur'), ('pin', '2.cur'), ('person', '3.cur')):
            assert (result.theme_path/'cursors'/f'{role}.cur').read_bytes() == blobs[name], role


def test_names_in_the_strings_of_an_inf_are_not_roles(tmp_path):
    pack = tmp_path/'pack'
    _cursor_files(pack, 'one.cur', 'two.cur')
    _scheme_inf(pack/'install.inf', 'Strings', '%pointer%', *['']*13, '%link%')
    scheme, strings = (pack/'install.inf').read_text(encoding='utf-8').split('[Strings]')
    strings += 'pointer="one.cur"\nlink="two.cur"\n'
    (pack/'install.inf').write_text(f'[Strings]{strings}{scheme}', encoding='utf-8')
    name, roles = parse_install_inf(pack/'install.inf')
    assert name == 'Strings'
    assert {role: file.rpartition('\\')[2] for role, file in roles.items()} == {
        'default': 'one.cur', 'pointer': 'two.cur',
    }


def test_inf_takes_cursors_from_another_folder(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    # Several colours share the files in "base", named in a list of files to copy ...
    copied = tmp_path/'copied'
    blobs = _cursor_files(copied/'base', 'arrow.cur', 'link.cur')
    blobs.update(_cursor_files(copied/'red', 'busy.cur'))
    _scheme_inf(
        copied/'red'/'Install.inf', 'Red', 'arrow.cur', '', '', 'busy.cur', *['']*10, 'hand.cur',
        more='[Scheme.Cur]\narrow.cur,..\\base\\arrow.cur\nbusy.cur\nhand.cur,"..\\base\\link.cur"\n',
    )
    # ... or as the folder of a "disk".
    disk = tmp_path/'disk'
    blobs['disk'] = _cursor_files(disk/'cursors', 'arrow.cur')['arrow.cur']
    _cursor_files(disk/'preview', 'arrow.cur', 'wait.cur')
    _scheme_inf(
        disk/'Install.inf', 'Disk', 'arrow.cur',
        more='[SourceDisksNames]\n1="Files",,,\\cursors\n[SourceDisksFiles]\narrow.cur=1\n',
    )
    for source in (copied, disk):
        with zipfile.ZipFile(tmp_path/f'{source.name}.zip', 'w') as z:
            for path in source.rglob('*.*'):
                z.write(path, path.relative_to(source))
    red = {'default': 'arrow.cur', 'wait': 'busy.cur', 'pointer': 'link.cur'}
    for number, (source, title, roles) in enumerate((
        (copied, 'Red', red), (tmp_path/'copied.zip', 'Red', red),
        # Only the folder of one colour, the others beside it.
        (copied/'red', 'Red', red), (copied/'red'/'Install.inf', 'Red', red),
        (disk, 'Disk', {'default': 'disk'}), (tmp_path/'disk.zip', 'Disk', {'default': 'disk'}),
    )):
        result = build_windows_theme(source, tmp_path/f'themes{number}', native=True)
        assert (result.display_name, sorted(result.roles_found)) == (title, sorted(roles)), source
        for role, name in roles.items():
            assert (result.theme_path/'cursors'/f'{role}.cur').read_bytes() == blobs[name], (source, role)


def test_cursors_in_a_hidden_folder_are_found(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    hidden = _cursor_files(pack/'.windows', 'Arrow.cur', 'Wait.cur', '._Arrow.cur')
    _scheme_inf(pack/'.windows'/'.Install.inf', 'Hidden', 'Arrow.cur')
    result = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert result.display_name == 'Hidden'
    assert (result.theme_path/'cursors'/'default.cur').read_bytes() == hidden['Arrow.cur']

    # Anything in plain sight is what the author means.
    visible = _cursor_files(pack/'cursors', 'Wait.cur', 'Arrow.cur')
    result = build_windows_theme(pack, tmp_path/'themes', native=True)
    assert (result.theme_path/'cursors'/'default.cur').read_bytes() == visible['Arrow.cur']


def test_unreadable_cursor_does_not_stop_the_others(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    blobs = _cursor_files(pack, 'Arrow.cur', 'Help.cur', 'Wait.cur')
    (pack/'Arrow.cur').write_bytes(blobs['Arrow.cur'][:-20])
    for native in (True, False):
        result = build_windows_theme(pack, tmp_path/f'themes-{native}', native=native)
        assert sorted(result.roles_found) == ['help', 'wait']
        assert result.warnings[0].endswith(': Arrow.cur')
        # The missing arrow is replaced, not left out.
        arrow = result.theme_path/'cursors'/('default.cur' if native else 'default')
        assert arrow.read_bytes() == (blobs['Help.cur'] if native else (
            result.theme_path/'cursors'/'question_arrow').read_bytes())

    for name in ('Help.cur', 'Wait.cur'):
        (pack/name).write_bytes(b'x')
    for native in (True, False):
        with pytest.raises(CursorFormatError, match='Arrow.cur'):
            build_windows_theme(pack, tmp_path/'none', native=native)
    assert not any((tmp_path/'none').iterdir())


def test_theme_names_keep_letters_of_every_language(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    for name, expected in (
        ('Con trỏ đẹp', 'Con-trỏ-đẹp'), ('光标', '光标'), ('हिन्दी', 'हिन्दी'), ('Kem - White', 'Kem-White'),
        # Both systems split lists of names at such signs.
        ('Kem, (1); v2.0', 'Kem-1-v2.0'), ('../..', 'Windows-Cursor-Theme'),
        # No theme of its own: on Linux it names the one in use.
        ('default', 'default-2'),
    ):
        pack = tmp_path/'pack'
        _cursor_files(pack, 'Arrow.cur')
        result = build_windows_theme(pack, tmp_path/'themes', native=True, theme_name=name)
        assert (result.theme_id, result.display_name) == (expected, name)


def test_surest_file_name_wins_when_there_is_no_inf(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    expected = {
        'default': '01-Normal.cur', 'text': 'text.cur', 'wait': 'busy.cur',
        'fleur': 'move.cur', 'pointer': 'pointer.cur', 'help': 'Help.cur',
        'size_fdiag': '13-Diagonal Resize 1.cur', 'size_bdiag': '14-Diagonal Resize 2.cur',
        'pin': '09-Location Select.cur', 'person': '10-Person Select.cur',
    }
    # Each of these contains a role word and sorts before the real file.
    decoys = ('context-menu.cur', 'await.cur', 'dnd-move.cur', 'closedhand.cur', 'Help (Mirrored).cur')
    blobs = _cursor_files(pack, *expected.values(), *decoys)
    result = build_windows_theme(pack, tmp_path/'themes', native=True)
    for role, name in expected.items():
        assert (result.theme_path/'cursors'/f'{role}.cur').read_bytes() == blobs[name], role


def test_dropped_packs_are_told_apart_from_themes(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import looks_like_windows_pack

    def archive(name, *members):
        with zipfile.ZipFile(tmp_path/name, 'w') as z:
            for member in members:
                z.writestr(member, b'x')
        return tmp_path/name

    assert looks_like_windows_pack(archive('pack.zip', 'Pack/Arrow.cur', 'Pack/install.inf'))
    assert looks_like_windows_pack(archive('nested.zip', 'Pack/Cursors/Wait.ANI'))
    assert not looks_like_windows_pack(archive('flat.zip', 'index.theme', 'cursors/left_ptr'))
    assert not looks_like_windows_pack(archive('docs.zip', 'readme.txt'))
    (tmp_path/'broken.zip').write_bytes(b'not a zip')
    assert not looks_like_windows_pack(tmp_path/'broken.zip')

    _cursor_files(tmp_path/'folder'/'sub', 'Arrow.cur')
    assert looks_like_windows_pack(tmp_path/'folder') is True
    (tmp_path/'themes'/'T'/'cursors').mkdir(parents=True)
    (tmp_path/'themes'/'T'/'cursors'/'left_ptr').write_bytes(b'x')
    (tmp_path/'themes'/'T'/'index.theme').write_text('[Icon Theme]\nName=T\n')
    assert not looks_like_windows_pack(tmp_path/'themes')
    assert not looks_like_windows_pack(tmp_path/'themes'/'T')
    # A theme deep in a folder counts as much as in a ZIP.
    (tmp_path/'repo'/'usr'/'share').mkdir(parents=True)
    (tmp_path/'themes').rename(tmp_path/'repo'/'usr'/'share'/'icons')
    _cursor_files(tmp_path/'repo'/'windows', 'Arrow.cur')
    assert not looks_like_windows_pack(tmp_path/'repo', native=False)
    assert looks_like_windows_pack(tmp_path/'repo', native=True)


def test_each_platform_gets_the_format_it_reads(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import looks_like_windows_pack

    # Members ending in "/" are the folder entries most ZIP tools write.
    windows_theme = ('W/cursors/', 'W/index.theme', 'W/cursors/default.cur')
    both = ('X/cursors/', 'X/index.theme', 'X/cursors/left_ptr', 'Windows/Arrow.cur')
    for name, members, needs_import_on_windows in (
        # Exported by Cursor Shuffle on Windows: installed as it is there, converted on Linux.
        ('exported', windows_theme, False),
        # Ships both formats: the .cur files on Windows, the Xcursor theme on Linux.
        ('both', both, True),
    ):
        folder = tmp_path/name
        with zipfile.ZipFile(tmp_path/f'{name}.zip', 'w') as z:
            for member in members:
                z.writestr(member, b'')
        with zipfile.ZipFile(tmp_path/f'{name}.zip') as z:
            z.extractall(folder)
        for source in (tmp_path/f'{name}.zip', folder):
            assert looks_like_windows_pack(source, native=True) is needs_import_on_windows, source
            assert looks_like_windows_pack(source, native=False) is not needs_import_on_windows, source


def test_cursors_behind_many_other_files_are_still_imported(tmp_path, monkeypatch):
    from cursor_shuffle.cursors import windows_cursor

    for name in ('1.png', '2.png', '3.png'):
        (tmp_path/name).write_bytes(b'x')
    _cursor_files(tmp_path/'sub', 'Arrow.cur')
    # The quick look on the GUI thread ends before "sub"; a worker then goes on.
    monkeypatch.setattr(windows_cursor, '_QUICK_SCAN_NAMES', 3)
    assert windows_cursor.looks_like_windows_pack(tmp_path) is None
    folders = []
    assert windows_cursor.looks_like_windows_pack(tmp_path, step=lambda: folders.append(1)) is True
    assert len(folders) == 2


def test_themes_made_for_the_other_platform_are_left_out(tmp_path):
    from cursor_shuffle.cursors.windows_cursor import usable_themes

    xcursor, windows = tmp_path/'X', tmp_path/'W'
    for theme, cursor in ((xcursor, 'left_ptr'), (windows, 'default.cur')):
        (theme/'cursors').mkdir(parents=True)
        (theme/'cursors'/cursor).write_bytes(b'x')

    assert usable_themes([xcursor, windows], 'pack.zip', native=True) == [windows]
    assert usable_themes([xcursor, windows], 'pack.zip', native=False) == [xcursor]
    with pytest.raises(ValueError, match='pack.zip'):
        usable_themes([xcursor], 'pack.zip', native=True)
    with pytest.raises(ValueError):
        usable_themes([windows], 'pack.zip', native=False)


def test_native_theme_cursors_can_be_remapped(tmp_path):
    pytest.importorskip('PySide6.QtGui', exc_type=ImportError)
    from cursor_shuffle.cursors.cursor_customization import generate_custom_cursor_theme
    from cursor_shuffle.cursors.cur_image import parse_windows_cursor
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme

    pack = tmp_path/'pack'
    _cursor_files(pack, 'Arrow.cur')
    (pack/'Wait.ani').write_bytes(ani([cur([(2, 2, 0, 0, png())])] * 2))
    base = build_windows_theme(pack, tmp_path/'themes', native=True).theme_path

    _theme_id, custom = generate_custom_cursor_theme(
        base, {'help.cur': 'wait.ani'}, tmp_path/'themes', tmp_path/'backup',
    )
    # An animation is not installed under a still cursor's name.
    remapped = custom/'cursors'/'help.ani'
    assert not (custom/'cursors'/'help.cur').exists()
    assert remapped.read_bytes() == (base/'cursors'/'wait.ani').read_bytes()
    assert len(parse_windows_cursor(remapped, 32)) > 1  # still animated
