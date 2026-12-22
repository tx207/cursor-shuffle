"""Import Windows ``.cur``/``.ani`` packs on Linux and Windows.

Windows installs the original files directly into the shared theme layout;
no converter, symlink privilege or administrator rights are required.  Linux
uses the external ``win2xcur`` converter to produce standard Xcursor files.
Both paths validate inputs, map the 15 canonical roles and install
atomically under ``index.theme`` + ``cursors/``.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from ..core.i18n import tr
from ..core.randomizer import CANONICAL_ROLES

__all__ = [
    "CANONICAL_ROLES",
    "SYMLINK_ALIASES",
    "WIN2XCUR_DISTRO_IDS",
    "WIN2XCUR_SETUP_COMMANDS",
    "Win2xcurConversionError",
    "Win2xcurNotFoundError",
    "WindowsImportCancelled",
    "WindowsImportResult",
    "build_windows_theme",
    "convert_with_win2xcur",
    "find_win2xcur",
    "map_windows_filename",
    "parse_install_inf",
    "parse_windows_cursor",
    "validate_windows_cursor_bytes",
    "win2xcur_search_paths",
]

def parse_windows_cursor(filepath: Path, preferred_size: int = 24):
    """Lazy re-export of the native CUR/ANI preview decoder."""
    from .cur_image import parse_windows_cursor as decoder

    return decoder(Path(filepath), preferred_size)


def validate_windows_cursor_bytes(data: bytes) -> bool:
    """Lazy re-export of structural CUR/ANI validation."""
    from .cur_image import validate_windows_cursor_bytes as validator

    return validator(data)


class WindowsImportCancelled(Exception):
    """Raised via the progress callback when the user cancels an import."""


@dataclass
class WindowsImportResult:
    theme_id: str
    theme_path: Path
    display_name: str
    roles_found: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    converted_files: int = 0
    copied_files: int = 0


# Standard Xcursor alias symlinks per canonical anchor (relative targets).
SYMLINK_ALIASES: dict[str, list[str]] = {
    "default": (
        "left_ptr arrow alias copy link context-menu grab openhand dnd-copy "
        "dnd-link dotbox dot_box_mask icon target zoom-in zoom-out pirate "
        "center_ptr color-picker down-arrow left-arrow right-arrow draft_large "
        "draft_small draped_box ll_angle lr_angle ul_angle ur_angle "
        "top_left_arrow right_ptr top_left_corner top_right_corner top_side "
        "bottom_side left_side right_side top_tee bottom_tee left_tee right_tee "
        "sb_down_arrow sb_left_arrow sb_right_arrow vertical-text wayland-cursor "
        "x-cursor X_cursor 1081e37283d90000800003c07f3ef6bf "
        "3085a0e285430894940527032f8b26df 6407b0e94181790501fd1e167b474872 "
        "640fb0e74195791501fd1ed57b41487f a2a266d0498c3104214a47bd64ab0fc8 "
        "b66166c04f8c3109214a4fbd64a50fc8"
    ).split(),
    "pointer": "hand hand2 pointing_hand hand1 9d800788f1b08800ae810202380a0822 e29285e634086352946a0e7090d73106".split(),
    "wait": ["watch"],
    "progress": "left_ptr_watch half-busy 00000000000000020006000e7e9ffc3f 08e8e1c95fe2fc01f976f1e063a24ccd 3ecb610c1bf2410f44200f48c40d3599".split(),
    "help": "question_arrow whats_this left_ptr_help 5c6cd98b3f3ebcb1f9c7f1c204630408 d9ce0ab605698f320427677b458ad60b".split(),
    "crosshair": "cross plus cell tcross cross_reverse diamond_cross".split(),
    "text": "xterm ibeam".split(),
    "pencil": ["draft"],
    "not-allowed": "forbidden no-drop dnd-no-drop circle crossed_circle 03b6e0fcb3499374a867c041f52298f0".split(),
    "size_ver": "ns-resize n-resize s-resize row-resize split_v v_double_arrow double_arrow sb_v_double_arrow size-ver 2870a09082c103050810ffdffffe0204 00008160000006810000408080010102".split(),
    "size_hor": "ew-resize e-resize w-resize col-resize split_h h_double_arrow sb_h_double_arrow size-hor 028006030e0e7ebffc7f7070c0600140 14fef782d02440884392942c11205230".split(),
    "size_fdiag": "nwse-resize nw-resize se-resize bd_double_arrow size-fdiag c7088f0f3e6c8088236ef8e1e3e70000".split(),
    "size_bdiag": "nesw-resize ne-resize sw-resize fd_double_arrow size-bdiag fcf1c3c7cd4491d801f1e1c78f100000".split(),
    "fleur": "move size_all grabbing closedhand dnd-move dnd-none dnd-ask all-scroll fcf21c00b30f7e3f83fe0dfd12e71cff 4498f0e0c1937ffe01fd06f973665830 9081237383d90e509aa00f00170e968f".split(),
    "up-arrow": ["sb_up_arrow"],
}

# Normalised Windows role / file-stem names -> canonical Xcursor role.
_WINDOWS_ROLE_MAP: dict[str, str] = {
    "arrow": "default",
    "normal": "default",
    "default": "default",
    "select": "default",
    "help": "help",
    "appstarting": "progress",
    "working": "progress",
    "progress": "progress",
    "wait": "wait",
    "busy": "wait",
    "crosshair": "crosshair",
    "cross": "crosshair",
    "precision": "crosshair",
    "ibeam": "text",
    "text": "text",
    "nwpen": "pencil",
    "pen": "pencil",
    "handwriting": "pencil",
    "pencil": "pencil",
    "no": "not-allowed",
    "unavailable": "not-allowed",
    "unavailiable": "not-allowed",
    "notallowed": "not-allowed",
    "sizens": "size_ver",
    "sizever": "size_ver",
    "vert": "size_ver",
    "vertical": "size_ver",
    "sizevertical": "size_ver",
    "sizewe": "size_hor",
    "sizehor": "size_hor",
    "horz": "size_hor",
    "horizontal": "size_hor",
    "sizehorizontal": "size_hor",
    "sizensw": "size_fdiag",
    "sizenwse": "size_fdiag",
    "sizefdiag": "size_fdiag",
    "dgn1": "size_fdiag",
    "sizendiag": "size_fdiag",
    "sizenesw": "size_bdiag",
    "sizebdiag": "size_bdiag",
    "dgn2": "size_bdiag",
    "move": "fleur",
    "fleur": "fleur",
    "sizeall": "fleur",
    "uparrow": "up-arrow",
    "alternate": "up-arrow",
    "up": "up-arrow",
    "hand": "pointer",
    "link": "pointer",
    "hyperlink": "pointer",
    "pointer": "pointer",
}

# Ordered substring heuristics for stems like "Arrow (Working)" or
# "Busy Animated Cursor". Checked only after exact normalised matches.
_SUBSTRING_RULES: tuple[tuple[str, str], ...] = (
    ("appstarting", "progress"),
    ("unavail", "not-allowed"),
    ("sizens", "size_ver"),
    ("sizewe", "size_hor"),
    ("sizenwse", "size_fdiag"),
    ("sizene", "size_bdiag"),
    ("crosshair", "crosshair"),
    ("ibeam", "text"),
    ("arrow", "default"),
    ("help", "help"),
    ("wait", "wait"),
    ("busy", "wait"),
    ("working", "progress"),
    ("move", "fleur"),
    ("uparrow", "up-arrow"),
    ("hand", "pointer"),
    ("link", "pointer"),
    ("pen", "pencil"),
    ("text", "text"),
    ("vert", "size_ver"),
    ("horz", "size_hor"),
)


def _normalise_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def map_windows_filename(filename: str) -> str | None:
    """Map a Windows cursor file/role name to a canonical Xcursor role."""
    stem = Path(filename).stem
    key = _normalise_key(stem)
    if key in _WINDOWS_ROLE_MAP:
        return _WINDOWS_ROLE_MAP[key]
    # Strip common decorative verbs stuck to the real role name.
    for prefix in ("normal", "default", "the"):
        if key.startswith(prefix) and len(key) > len(prefix):
            rest = key[len(prefix):]
            if rest in _WINDOWS_ROLE_MAP:
                return _WINDOWS_ROLE_MAP[rest]
    for needle, role in _SUBSTRING_RULES:
        if needle in key:
            return role
    return None


# ---------------------------------------------------------------------------
# install.inf parsing
# ---------------------------------------------------------------------------

def _decode_inf(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:200]:
        # Common INF files are UTF-16 without a BOM.
        encoding = "utf-16-le" if raw[1:2] == b"\x00" else "utf-16-be"
        return raw.decode(encoding, errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _strip_inf_comment(line: str) -> str:
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ";" and not quoted:
            return line[:index]
    return line


def parse_install_inf(inf_path: Path) -> tuple[str | None, dict[str, str]]:
    """Return ``(display_name, canonical role -> filename)`` from an INF.

    Both real registry-style scheme entries and simple ``Role=file.cur``
    assignments are supported.  ``[Strings]`` may appear before or after its
    references, and UTF-8, UTF-16 and cp1252 files are accepted.
    """
    try:
        text = _decode_inf(Path(inf_path).read_bytes())
    except OSError:
        return None, {}

    entries: list[tuple[str, str]] = []
    strings: dict[str, str] = {}
    section = ""
    for raw_line in text.splitlines():
        line = _strip_inf_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and "]" in line:
            section = line[1:line.index("]")].strip().lower()
            continue
        entries.append((section, line))
        if section == "strings" and "=" in line:
            key, value = line.split("=", 1)
            strings[key.strip().upper()] = value.strip().strip('"')

    def substitute(value: str) -> str:
        result = value.strip().strip('"')
        for _ in range(5):
            replaced = re.sub(
                r"%([^%]+)%",
                lambda match: strings.get(match.group(1).upper(), match.group(0)),
                result,
            )
            if replaced == result:
                break
            result = replaced
        return result.strip().strip('"')

    role_files: dict[str, str] = {}
    display_name: str | None = None

    def assign(role_name: str, filename: str) -> None:
        role = map_windows_filename(role_name)
        filename = substitute(filename)
        if role and filename.lower().endswith((".cur", ".ani")) and role not in role_files:
            role_files[role] = filename

    for entry_section, line in entries:
        if "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            if entry_section == "default" and key.lower() in ("name", "displayname", "description"):
                display_name = substitute(value)
                continue
            if entry_section == "strings":
                # Some simple packs put Role=file.cur directly in [Strings].
                assign(key, value)
                continue
            if not line.lstrip().lower().startswith(("hklm,", "hkcu,", "hkcr,")):
                assign(key, value)

        quoted = re.findall(r'"([^"]*)"', line)
        if len(quoted) >= 3 and "cursors" in quoted[0].lower() and "schemes" in quoted[0].lower():
            # HKLM,"...\\Cursors\\Schemes","Arrow",flags,"Arrow.cur"
            role_name, value = quoted[1], substitute(quoted[-1])
            if _normalise_key(role_name) in ("", "default") and not value.lower().endswith((".cur", ".ani")):
                display_name = display_name or value
            else:
                assign(role_name, value)

    if display_name is None:
        for key in ("S_NAME", "NAME", "THEMENAME", "DISPLAYNAME"):
            if strings.get(key):
                display_name = substitute(strings[key])
                break
    return display_name, role_files


# ---------------------------------------------------------------------------
# win2xcur location & conversion
# ---------------------------------------------------------------------------

# Choices offered by the setup guide, one per distinct set of commands.
WIN2XCUR_DISTRO_IDS: tuple[str, ...] = (
    "debian", "fedora", "el", "arch", "opensuse", "alpine", "gentoo", "nixos", "other",
)

WIN2XCUR_SETUP_COMMANDS: dict[str, tuple[str, ...]] = {
    "ubuntu": (
        "sudo apt update && sudo apt install -y pipx imagemagick",
        "pipx install win2xcur",
    ),
    "debian": (
        "sudo apt update && sudo apt install -y pipx imagemagick",
        "pipx install win2xcur",
    ),
    "fedora": (
        "sudo dnf install -y pipx ImageMagick ImageMagick-libs",
        "pipx install win2xcur",
    ),
    # RHEL and its rebuilds: ImageMagick comes from EPEL, which needs CRB, and
    # pipx is not packaged for EL9, so it is installed with pip.
    "el": (
        "sudo dnf install -y dnf-plugins-core https://dl.fedoraproject.org/pub/epel/epel-release-latest-$(rpm -E %rhel).noarch.rpm"
        " && sudo crb enable && sudo dnf install -y ImageMagick ImageMagick-libs python3-pip"
        " && python3 -m pip install --user pipx",
        "python3 -m pipx install win2xcur",
    ),
    "arch": (
        "sudo pacman -S --needed python-pipx imagemagick",
        "pipx install win2xcur",
    ),
    "opensuse": (
        "sudo zypper install -y python3-pipx ImageMagick",
        "pipx install win2xcur",
    ),
    "alpine": (
        "sudo apk add pipx imagemagick imagemagick-jpeg",
        "pipx install win2xcur",
    ),
    # Gentoo dropped dev-python/pipx; uv provides the same isolated install.
    "gentoo": (
        "sudo emerge --ask media-gfx/imagemagick dev-python/uv",
        "uv tool install win2xcur",
    ),
    # Wheels from PyPI do not run on NixOS; nixpkgs packages win2xcur itself.
    "nixos": (
        "nix-env -iA nixos.win2xcur",
        "# Nothing else to do: this package already includes ImageMagick.",
    ),
    "generic": (
        "# Install ImageMagick and pipx, then run: pipx install win2xcur",
        "pipx install win2xcur",
    ),
    "other": (
        "# Install ImageMagick and pipx, then run: pipx install win2xcur",
        "pipx install win2xcur",
    ),
}


def win2xcur_search_paths() -> list[Path]:
    return [
        Path.home() / ".local" / "bin" / "win2xcur",
        Path("/usr/local/bin/win2xcur"),
        Path("/usr/bin/win2xcur"),
    ]


def find_win2xcur() -> Path | None:
    if (exe := shutil.which("win2xcur")):
        return Path(exe)
    for p in win2xcur_search_paths():
        # Windows console-script entry points are commonly emitted as .cmd
        # files; shutil.which handles these on PATH, but the explicit user-bin
        # fallback must account for PATHEXT too.
        candidates = (p.with_suffix(".cmd"), p.with_suffix(".exe"), p) if sys.platform == "win32" else (p,)
        for candidate in candidates:
            if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
                return candidate
    return None


class Win2xcurNotFoundError(Exception):
    def __init__(self, searched: list[str]) -> None:
        self.searched = searched
        super().__init__("\n".join([tr("win2xcur_not_found"), *(f"  - {path}" for path in searched)]))


class Win2xcurConversionError(Exception):
    def __init__(self, file: Path, message: str, returncode: int | None = None) -> None:
        self.file = file
        self.message = message
        lines = [tr("win2xcur_convert_failed", name=file.name)]
        lowered = message.lower()
        if "magickwand" in lowered or "libmagick" in lowered:
            lines.append(tr("win2xcur_magick_missing"))
        elif "permission denied" in lowered:
            lines.append(tr("win2xcur_permission_denied"))
        if returncode:
            lines.append(tr("win2xcur_exit_code", code=returncode))
        # The tool's own output, for whatever the lines above do not explain.
        lines.append("\n".join(message.splitlines()[-4:]) or tr("win2xcur_no_output"))
        super().__init__("\n".join(lines))


def validate_xcursor_header(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            magic = f.read(4)
            return magic == b"Xcur"
    except OSError:
        return False


def convert_with_win2xcur(src: Path, dest: Path, win2xcur_path: Path | None = None) -> None:
    exe = Path(win2xcur_path).expanduser() if win2xcur_path else find_win2xcur()
    if exe is None:
        raise Win2xcurNotFoundError(["$PATH (shutil.which)", *[p.as_posix() for p in win2xcur_search_paths()]])

    # win2xcur output goes to a directory; we want a specific output file.
    # Use a temp dir and then move the generated file.
    with tempfile.TemporaryDirectory(prefix="cursor-shuffle-win2xcur-") as tmp:
        tmp_path = Path(tmp)
        cmd = [str(exe), str(src), "-o", str(tmp_path)]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise Win2xcurConversionError(src, tr("win2xcur_timeout", seconds=60, name=src.name))
        except OSError as e:
            raise Win2xcurConversionError(src, tr("win2xcur_launch_failed", exe=exe, error=e))

        if result.returncode != 0:
            raise Win2xcurConversionError(src, result.stderr.strip() or result.stdout.strip(), result.returncode)

        generated = sorted(path for path in tmp_path.rglob("*") if path.is_file())
        if not generated:
            detail = result.stderr.strip() or result.stdout.strip()
            raise Win2xcurConversionError(src, detail)

        for generated_file in generated:
            if validate_xcursor_header(generated_file):
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(generated_file), str(dest))
                return

        detail = result.stderr.strip() or result.stdout.strip()
        raise Win2xcurConversionError(src, detail)


def _safe_extract_zip(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        for member in members:
            name = member.filename.replace("\\", "/")
            mode = member.external_attr >> 16
            if (
                not name
                or "\x00" in name
                or name.startswith("/")
                or re.match(r"^[A-Za-z]:", name)
                or ".." in name.split("/")
                or stat.S_ISLNK(mode)
            ):
                raise ValueError(tr("zip_unsafe_path"))
            target = (dest / name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(tr("zip_unsafe_path"))
        # Validate every member before writing any of them.  extractall() is
        # used only after symlink entries and traversal paths were rejected.
        archive.extractall(dest, members=members)


def _find_pack_group(root: Path) -> tuple[Path, list[Path], Path | None]:
    groups: dict[Path, list[Path]] = {}
    inf_candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        current = Path(dirpath)
        cursor_files = [current / f for f in filenames if f.lower().endswith((".cur", ".ani"))]
        if cursor_files:
            groups[current] = sorted(cursor_files, key=lambda p: p.name.lower())
        for f in filenames:
            if f.lower() == "install.inf":
                inf_candidates.append(current / f)

    if not groups:
        raise ValueError(tr("win_pack_no_cursors"))

    def score(item: tuple[Path, list[Path]]) -> tuple:
        folder, files = item
        has_inf = any(inf.parent == folder for inf in inf_candidates)
        depth = len(folder.relative_to(root).parts) if folder != root else 0
        return (0 if has_inf else 1, 0 if "cursor" in folder.name.lower() else 1, depth, -len(files))

    group_dir, files = min(groups.items(), key=score)
    inf_path = next((inf for inf in inf_candidates if inf.parent == group_dir), None)
    if inf_path is None and inf_candidates:
        inf_path = min(inf_candidates, key=lambda p: len(p.parts))
    return group_dir, files, inf_path


def _sanitise_dir_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-._")
    return cleaned or "Windows-Cursor-Theme"


def _unique_theme_dirname(install_root: Path, base: str) -> str:
    if not (install_root / base).exists():
        return base
    for i in range(2, 1000):
        candidate = f"{base}-{i}"
        if not (install_root / candidate).exists():
            return candidate
    raise ValueError(tr("win_pack_no_dirname", base=repr(base)))


def _prepare_windows_pack(source: Path, tmp_path: Path) -> tuple[dict[str, Path], str | None, str]:
    """Extract and map a pack without writing to the destination."""
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise ValueError(tr("import_source_missing", path=source))

    if source.is_file() and source.suffix.lower() == ".zip":
        search_root = tmp_path / "src"
        _safe_extract_zip(source, search_root)
        default_base = source.stem
    elif source.is_dir():
        search_root = source
        default_base = source.name
    elif source.is_file() and source.suffix.lower() in (".cur", ".ani"):
        search_root = source.parent
        default_base = source.stem
    else:
        raise ValueError(tr("win_import_bad_source"))

    if source.is_file() and source.suffix.lower() in (".cur", ".ani"):
        group_files = [source]
        inf_path = next(
            (path for path in search_root.iterdir() if path.is_file() and path.name.lower() == "install.inf"),
            None,
        )
    else:
        _group_dir, group_files, inf_path = _find_pack_group(search_root)

    inf_display, inf_roles = parse_install_inf(inf_path) if inf_path is not None else (None, {})
    by_basename = {path.name.lower(): path for path in group_files}
    role_to_file: dict[str, Path] = {}
    for role, filename in inf_roles.items():
        basename = filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
        found = by_basename.get(basename)
        if found is not None and role not in role_to_file:
            role_to_file[role] = found

    for cursor_file in group_files:
        if cursor_file in role_to_file.values():
            continue
        mapped = map_windows_filename(cursor_file.name)
        if mapped and mapped not in role_to_file:
            role_to_file[mapped] = cursor_file

    missing = [role for role in CANONICAL_ROLES if role not in role_to_file]
    if missing and len(group_files) >= len(missing):
        numeric: list[tuple[int, Path]] = []
        for cursor_file in group_files:
            match = re.fullmatch(r"(\d+)", _normalise_key(cursor_file.stem))
            if match:
                numeric.append((int(match.group(1)), cursor_file))
        if numeric and len(numeric) == len(group_files):
            numeric.sort(key=lambda item: item[0])
            for number, cursor_file in numeric:
                index = number - 1
                if 0 <= index < len(CANONICAL_ROLES):
                    role = CANONICAL_ROLES[index]
                    if role not in role_to_file:
                        role_to_file[role] = cursor_file

    if not role_to_file:
        raise ValueError(tr("win_import_unmapped"))
    return role_to_file, inf_display, default_base


def _validate_source_cursor(path: Path) -> None:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError(tr("win_import_invalid_file", name=path.name)) from exc
    if not validate_windows_cursor_bytes(data):
        raise ValueError(tr("win_import_invalid_file", name=path.name))


def _link_or_copy(target: str, link: Path) -> None:
    """Prefer relative symlinks on Linux; copy where symlinks are unavailable."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        shutil.copy2(link.parent / target, link)


def build_windows_theme(
    source: Path,
    install_root: Path,
    *,
    progress=None,
    theme_name: str | None = None,
    win2xcur_path: Path | None = None,
    native: bool | None = None,
) -> WindowsImportResult:
    """Install a ZIP/folder/single CUR/ANI pack atomically.

    ``native=True`` keeps original Windows files.  By default native mode is
    selected only on Windows; Linux converts to Xcursor with win2xcur.
    """
    def report(percent: int, message: str) -> None:
        if progress is not None:
            progress(percent, message)

    native = sys.platform == "win32" if native is None else native
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="cursor-shuffle-win-import-") as tmp:
        tmp_path = Path(tmp)
        report(3, tr("win_import_reading"))
        role_to_file, inf_display, default_base = _prepare_windows_pack(Path(source), tmp_path)
        for source_file in role_to_file.values():
            _validate_source_cursor(source_file)

        win2xcur_exe: Path | None = None
        if not native:
            win2xcur_exe = Path(win2xcur_path).expanduser() if win2xcur_path else find_win2xcur()
            if win2xcur_exe is None:
                raise Win2xcurNotFoundError(
                    ["$PATH (shutil.which)", *[path.as_posix() for path in win2xcur_search_paths()]]
                )
            report(2, tr("win_import_using", path=win2xcur_exe))

        display_name = (
            theme_name
            or inf_display
            or default_base.replace("-", " ").strip()
            or "Windows Cursor Theme"
        )
        dir_base = _sanitise_dir_name(theme_name or inf_display or default_base)
        install_root = Path(install_root)
        install_root.mkdir(parents=True, exist_ok=True)
        theme_id = _unique_theme_dirname(install_root, dir_base)
        staging_theme = Path(tempfile.mkdtemp(prefix=f".{theme_id}-", dir=install_root))
        dest_theme = install_root / theme_id
        converted = 0
        copied = 0
        try:
            cursors_dir = staging_theme / "cursors"
            cursors_dir.mkdir()
            ordered_roles = [role for role in CANONICAL_ROLES if role in role_to_file]
            total = max(1, len(ordered_roles))
            for index, role in enumerate(ordered_roles):
                source_file = role_to_file[role]
                report(5 + int(80 * index / total), tr("win_import_converting", name=source_file.name, role=role))
                if native:
                    destination = cursors_dir / f"{role}{source_file.suffix.lower()}"
                    shutil.copy2(source_file, destination)
                    copied += 1
                else:
                    convert_with_win2xcur(source_file, cursors_dir / role, win2xcur_path=win2xcur_exe)
                    converted += 1

            if native:
                fallback_role = "default" if "default" in role_to_file else ordered_roles[0]
                fallback_source = role_to_file[fallback_role]
                for role in CANONICAL_ROLES:
                    destination = cursors_dir / f"{role}{fallback_source.suffix.lower()}"
                    if role in role_to_file or destination.exists():
                        continue
                    # Preserve each role's own extension when present; only
                    # missing roles inherit the fallback file and suffix.
                    shutil.copy2(fallback_source, destination)
                    copied += 1
                    if role != "default":
                        warnings.append(
                            tr("win_import_missing_role", role=role, fallback=fallback_role)
                        )
            else:
                anchored = [role for role in CANONICAL_ROLES if (cursors_dir / role).exists()]
                if not anchored:
                    raise ValueError(tr("win_import_no_cursor_created"))
                fallback = "default" if "default" in anchored else anchored[0]
                for role in CANONICAL_ROLES:
                    link = cursors_dir / role
                    if not link.exists() and not link.is_symlink():
                        _link_or_copy(fallback, link)
                        if role != "default":
                            warnings.append(
                                tr("win_import_missing_role", role=role, fallback=fallback)
                            )
                for anchor, aliases in SYMLINK_ALIASES.items():
                    if not (cursors_dir / anchor).exists():
                        continue
                    for alias in aliases:
                        link = cursors_dir / alias
                        if not link.exists() and not link.is_symlink():
                            _link_or_copy(anchor, link)

            report(90, tr("win_import_making_index"))
            platform = "Windows" if native else "Linux"
            cursor_format = "cur-ani" if native else "xcursor"
            (staging_theme / "index.theme").write_text(
                "[Icon Theme]\n"
                f"Name={display_name}\n"
                f"Comment={tr('win_import_comment')}\n"
                f"Platform={platform}\n"
                f"CursorFormat={cursor_format}\n",
                encoding="utf-8",
            )
            report(95, tr("win_import_installing"))
            os.replace(staging_theme, dest_theme)
        except BaseException:
            if staging_theme.exists():
                shutil.rmtree(staging_theme, ignore_errors=True)
            raise

        report(100, tr("win_import_done", name=display_name))
        return WindowsImportResult(
            theme_id=theme_id,
            theme_path=dest_theme,
            display_name=display_name,
            roles_found=ordered_roles,
            warnings=warnings,
            converted_files=converted,
            copied_files=copied,
        )
