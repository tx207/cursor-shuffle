"""Linux distribution identification for diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


_OS_RELEASE_PATHS = (Path("/etc/os-release"), Path("/usr/lib/os-release"), Path("/usr/local/lib/os-release"))


@dataclass
class DistroInfo:
    id: str              # Normalized ID (e.g., "ubuntu", "fedora", "arch")
    name: str            # Pretty name (e.g., "Ubuntu 24.04")
    version: str         # Version string
    package_manager: str # "apt", "dnf", "pacman", "zypper", "apk", etc.
    is_known: bool       # Whether we have specific instructions


@dataclass(frozen=True)
class _DistroEntry:
    """Single source of truth for one /etc/os-release ID."""

    package_manager: str
    prefix: str


# Keys are /etc/os-release ``ID`` values (lowercased).
_DISTROS: dict[str, _DistroEntry] = {
    "ubuntu": _DistroEntry("apt", "Ubuntu"),
    "debian": _DistroEntry("apt", "Debian"),
    "kali": _DistroEntry("apt", "Kali Linux"),
    "linuxmint": _DistroEntry("apt", "Linux Mint"),
    "mint": _DistroEntry("apt", "Linux Mint"),
    "pop": _DistroEntry("apt", "Pop!_OS"),
    "elementary": _DistroEntry("apt", "elementary OS"),
    "zorin": _DistroEntry("apt", "Zorin OS"),
    "neon": _DistroEntry("apt", "KDE neon"),
    "fedora": _DistroEntry("dnf", "Fedora"),
    "rhel": _DistroEntry("dnf", "Red Hat Enterprise Linux"),
    "rocky": _DistroEntry("dnf", "Rocky Linux"),
    "almalinux": _DistroEntry("dnf", "AlmaLinux"),
    "centos": _DistroEntry("dnf", "CentOS"),
    "ol": _DistroEntry("dnf", "Oracle Linux"),
    "arch": _DistroEntry("pacman", "Arch Linux"),
    "manjaro": _DistroEntry("pacman", "Manjaro"),
    "endeavouros": _DistroEntry("pacman", "EndeavourOS"),
    "artix": _DistroEntry("pacman", "Artix Linux"),
    "garuda": _DistroEntry("pacman", "Garuda Linux"),
    "opensuse-tumbleweed": _DistroEntry("zypper", "openSUSE Tumbleweed"),
    "opensuse-leap": _DistroEntry("zypper", "openSUSE Leap"),
    "opensuse": _DistroEntry("zypper", "openSUSE"),
    "sles": _DistroEntry("zypper", "SUSE Linux Enterprise"),
    "alpine": _DistroEntry("apk", "Alpine Linux"),
    "nixos": _DistroEntry("nix", "NixOS"),
    "gentoo": _DistroEntry("emerge", "Gentoo"),
    "void": _DistroEntry("xbps", "Void Linux"),
}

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

            package_manager=entry.package_manager,
            is_known=True,
        )

    return DistroInfo(
        id=distro_id,
        name=name,
        version=version,

        package_manager="unknown",
        is_known=False,
    )


def distro_label() -> str:
    """Return the distribution's human-readable name without inventing one."""
    os_release = read_os_release()
    pretty = os_release.get("PRETTY_NAME")
    if pretty:
        return pretty
    return detect_distro().name or "Linux"
