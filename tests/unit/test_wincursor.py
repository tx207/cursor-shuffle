"""Synthetic format fixtures; no cursor artwork is distributed with tests."""
import io
import os
import struct
import subprocess
import sys
import zipfile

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
    masks = struct.pack('<III', 0xff0000, 0xff00, 0xff) if compression == 3 else b''
    row = bytearray(stride)
    for x in range(width):
        if bpp <= 8:
            row[x*bpp//8] |= 1 << (8-bpp - (x*bpp % 8))
        elif bpp == 24:
            row[x*3:x*3+3] = b'\x32\x64\xc8'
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


def test_effects_scale_and_shadow():
    image = decode_cur(cur([(4, 4, 2, 2, png(4, 4))])).frames[0].images[0]
    scaled = apply_effects(image, ConvertOptions(scale=1.5))
    assert (scaled.width, scaled.height, scaled.xhot, scaled.yhot) == (6, 6, 3, 3)
    shadow = apply_effects(image, ConvertOptions(scale=1.5, shadow=True))
    assert shadow.width > 6 and shadow.height > 6
    assert shadow.xhot > 3 and shadow.yhot > 3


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


def test_zip_symlink_count_and_size_limits(tmp_path):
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
        for i in range(2001):
            z.writestr(f'{i}.cur', b'')
    with pytest.raises(UnsafeArchiveError):
        convert_zip(archive, tmp_path/'out')
    archive = tmp_path/'large.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('large.cur', b'\0' * (32*1024*1024+1))
    with pytest.raises(UnsafeArchiveError):
        convert_zip(archive, tmp_path/'out')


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
    }
    for filename, role in cases.items():
        assert map_windows_filename(filename) == role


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
