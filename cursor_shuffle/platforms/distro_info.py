"""Distribution detection for win2xcur installation guidance.

One table drives both :func:`detect_distro` and :func:`distro_setup_key`, so the
package-manager hint shown to the user and the command block copied to the
clipboard can never disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


_OS_RELEASE_PATHS = (Path("/etc/os-release"), Path("/usr/lib/os-release"), Path("/usr/local/lib/os-release"))


@dataclass
class DistroInfo:
    id: str              # Normalized ID (e.g., "ubuntu", "fedora", "arch")
    name: str            # Pretty name (e.g., "Ubuntu 24.04")
    version: str         # Version string
    win2xcur_id: str     # Always a real key of WIN2XCUR_SETUP_COMMANDS
    package_manager: str # "apt", "dnf", "pacman", "zypper", "apk", etc.
    is_known: bool       # Whether we have specific instructions


@dataclass(frozen=True)
class _DistroEntry:
    """Single source of truth for one /etc/os-release ID."""

    win2xcur_id: str
    package_manager: str
    prefix: str


# Keys are /etc/os-release ``ID`` values (lowercased).
_DISTROS: dict[str, _DistroEntry] = {
    "ubuntu": _DistroEntry("ubuntu", "apt", "Ubuntu"),
    "debian": _DistroEntry("debian", "apt", "Debian"),
    "kali": _DistroEntry("debian", "apt", "Kali Linux"),
    "linuxmint": _DistroEntry("debian", "apt", "Linux Mint"),
    "mint": _DistroEntry("debian", "apt", "Linux Mint"),
    "pop": _DistroEntry("ubuntu", "apt", "Pop!_OS"),
    "elementary": _DistroEntry("ubuntu", "apt", "elementary OS"),
    "zorin": _DistroEntry("ubuntu", "apt", "Zorin OS"),
    "neon": _DistroEntry("ubuntu", "apt", "KDE neon"),
    "fedora": _DistroEntry("fedora", "dnf", "Fedora"),
    "rhel": _DistroEntry("el", "dnf", "Red Hat Enterprise Linux"),
    "rocky": _DistroEntry("el", "dnf", "Rocky Linux"),
    "almalinux": _DistroEntry("el", "dnf", "AlmaLinux"),
    "centos": _DistroEntry("el", "dnf", "CentOS"),
    "ol": _DistroEntry("el", "dnf", "Oracle Linux"),
    "arch": _DistroEntry("arch", "pacman", "Arch Linux"),
    "manjaro": _DistroEntry("arch", "pacman", "Manjaro"),
    "endeavouros": _DistroEntry("arch", "pacman", "EndeavourOS"),
    "artix": _DistroEntry("arch", "pacman", "Artix Linux"),
    "garuda": _DistroEntry("arch", "pacman", "Garuda Linux"),
    "opensuse-tumbleweed": _DistroEntry("opensuse", "zypper", "openSUSE Tumbleweed"),
    "opensuse-leap": _DistroEntry("opensuse", "zypper", "openSUSE Leap"),
    "opensuse": _DistroEntry("opensuse", "zypper", "openSUSE"),
    "sles": _DistroEntry("opensuse", "zypper", "SUSE Linux Enterprise"),
    "alpine": _DistroEntry("alpine", "apk", "Alpine Linux"),
    "nixos": _DistroEntry("nixos", "nix", "NixOS"),
    "gentoo": _DistroEntry("gentoo", "emerge", "Gentoo"),
    # Known distributions without a dedicated win2xcur block reuse "generic".
    "void": _DistroEntry("generic", "xbps", "Void Linux"),
}

# Dedicated setup blocks; "generic"/"other" cover everything else.
_SETUP_KEYS = frozenset(
    {"ubuntu", "debian", "fedora", "el", "arch", "opensuse", "alpine", "gentoo", "nixos"}
)

# ``ID_LIKE`` tokens that are not distro IDs of their own.
_ID_LIKE_ALIASES = {"suse": "opensuse", "sles": "opensuse"}


def read_os_release() -> dict[str, str]:
    """Parse the first readable os-release file into a dict."""
    content = ""
    for path in _OS_RELEASE_PATHS:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            break
        except OSError:
            continue
    if not content:
        return {}

    data: dict[str, str] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"')
    return data


def _entry_for_id_like(id_like: str) -> _DistroEntry | None:
    """Resolve ``ID_LIKE`` (space separated IDs) through the shared table."""
    for token in id_like.split():
        token = token.strip().lower()
        if not token:
            continue
        entry = _DISTROS.get(_ID_LIKE_ALIASES.get(token, token))
        if entry is not None:
            return entry
    return None


def detect_distro() -> DistroInfo:
    """Detect the current Linux distribution."""
    os_release = read_os_release()
    if not os_release:
        return DistroInfo(
            id="unknown",
            name="Unknown Linux",
            version="",
            win2xcur_id="generic",
            package_manager="unknown",
            is_known=False,
        )

    id_like = os_release.get("ID_LIKE", "").lower()
    distro_id = os_release.get("ID", "").lower()
    name = os_release.get("PRETTY_NAME", os_release.get("NAME", "Linux"))
    version = os_release.get("VERSION_ID", "")

    entry = _DISTROS.get(distro_id)
    if entry is not None:
        return DistroInfo(
            id=distro_id,
            name=f"{entry.prefix} {version}".strip(),
            version=version,
            win2xcur_id=entry.win2xcur_id,
            package_manager=entry.package_manager,
            is_known=True,
        )

    # Derivatives (e.g. ID=nobara, ID_LIKE="ubuntu debian").
    entry = _entry_for_id_like(id_like)
    if entry is not None:
        return DistroInfo(
            id=distro_id,
            name=f"{name} (based on {entry.prefix})",
            version=version,
            win2xcur_id=entry.win2xcur_id,
            package_manager=entry.package_manager,
            is_known=True,
        )

    return DistroInfo(
        id=distro_id,
        name=name,
        version=version,
        win2xcur_id="generic",
        package_manager="unknown",
        is_known=False,
    )


def get_win2xcur_install_commands(distro: DistroInfo | None = None) -> tuple[str, ...]:
    """Get the installation commands for win2xcur for the detected distro."""
    from ..cursors.windows_cursor import WIN2XCUR_SETUP_COMMANDS

    if distro is None:
        distro = detect_distro()

    key = distro.win2xcur_id if distro.win2xcur_id in WIN2XCUR_SETUP_COMMANDS else "other"
    return WIN2XCUR_SETUP_COMMANDS[key]


def distro_setup_key() -> str:
    """Return the setup-command key, using ``other`` for unknown distros."""
    key = detect_distro().win2xcur_id
    return key if key in _SETUP_KEYS else "other"


def distro_label() -> str:
    """Return the distribution's human-readable name without inventing one."""
    os_release = read_os_release()
    pretty = os_release.get("PRETTY_NAME")
    if pretty:
        return pretty
    return detect_distro().name or "Linux"
