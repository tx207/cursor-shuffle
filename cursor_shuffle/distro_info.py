"""Distribution detection for win2xcur installation guidance."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


_OS_RELEASE_PATHS = (Path("/etc/os-release"), Path("/usr/lib/os-release"))


@dataclass
class DistroInfo:
    id: str              # Normalized ID (e.g., "ubuntu", "fedora", "arch")
    name: str            # Pretty name (e.g., "Ubuntu 24.04")
    version: str         # Version string
    win2xcur_id: str     # Key for WIN2XCUR_SETUP_COMMANDS
    package_manager: str # "apt", "dnf", "pacman", "zypper", "apk", etc.
    is_known: bool       # Whether we have specific instructions


def read_os_release() -> dict[str, str]:
    """Parse /etc/os-release into a dict."""
    data: dict[str, str] = {}
    content = ""
    for path in _OS_RELEASE_PATHS:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            break
        except OSError:
            continue
    if not content:
        return data

    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"')
    return data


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

    # Map ID to our known distros
    distro_map: dict[str, tuple[str, str, str]] = {
        # (win2xcur_id, package_manager, pretty_name_prefix)
        "ubuntu": ("ubuntu", "apt", "Ubuntu"),
        "debian": ("debian", "apt", "Debian"),
        "kali": ("debian", "apt", "Kali Linux"),
        "linuxmint": ("ubuntu", "apt", "Linux Mint"),
        "mint": ("ubuntu", "apt", "Linux Mint"),
        "pop": ("ubuntu", "apt", "Pop!_OS"),
        "elementary": ("ubuntu", "apt", "elementary OS"),
        "zorin": ("ubuntu", "apt", "Zorin OS"),
        "neon": ("ubuntu", "apt", "KDE neon"),
        "fedora": ("fedora", "dnf", "Fedora"),
        "rhel": ("fedora", "dnf", "Red Hat Enterprise Linux"),
        "rocky": ("fedora", "dnf", "Rocky Linux"),
        "almalinux": ("fedora", "dnf", "AlmaLinux"),
        "centos": ("fedora", "dnf", "CentOS"),
        "arch": ("arch", "pacman", "Arch Linux"),
        "manjaro": ("arch", "pacman", "Manjaro"),
        "endeavouros": ("arch", "pacman", "EndeavourOS"),
        "artix": ("arch", "pacman", "Artix Linux"),
        "garuda": ("arch", "pacman", "Garuda Linux"),
        "opensuse-tumbleweed": ("opensuse", "zypper", "openSUSE Tumbleweed"),
        "opensuse-leap": ("opensuse", "zypper", "openSUSE Leap"),
        "opensuse": ("opensuse", "zypper", "openSUSE"),
        "sles": ("opensuse", "zypper", "SUSE Linux Enterprise"),
        "alpine": ("alpine", "apk", "Alpine Linux"),
        "void": ("void", "xbps", "Void Linux"),
        "nixos": ("nixos", "nix", "NixOS"),
        "gentoo": ("gentoo", "emerge", "Gentoo"),
    }

    # Check direct ID first
    if distro_id in distro_map:
        win2xcur_id, pkg_mgr, prefix = distro_map[distro_id]
        return DistroInfo(
            id=distro_id,
            name=f"{prefix} {version}",
            version=version,
            win2xcur_id=win2xcur_id,
            package_manager=pkg_mgr,
            is_known=True,
        )

    # Check ID_LIKE for derivatives
    for like_id in id_like.split():
        if like_id in distro_map:
            win2xcur_id, pkg_mgr, prefix = distro_map[like_id]
            return DistroInfo(
                id=distro_id,
                name=f"{name} (based on {prefix})",
                version=version,
                win2xcur_id=win2xcur_id,
                package_manager=pkg_mgr,
                is_known=True,
            )

    # Fallback: guess from ID_LIKE keywords
    if "debian" in id_like or "ubuntu" in id_like:
        return DistroInfo(
            id=distro_id,
            name=name,
            version=version,
            win2xcur_id="ubuntu",
            package_manager="apt",
            is_known=True,
        )
    if "fedora" in id_like or "rhel" in id_like:
        return DistroInfo(
            id=distro_id,
            name=name,
            version=version,
            win2xcur_id="fedora",
            package_manager="dnf",
            is_known=True,
        )
    if "arch" in id_like:
        return DistroInfo(
            id=distro_id,
            name=name,
            version=version,
            win2xcur_id="arch",
            package_manager="pacman",
            is_known=True,
        )
    if "suse" in id_like or "opensuse" in id_like:
        return DistroInfo(
            id=distro_id,
            name=name,
            version=version,
            win2xcur_id="opensuse",
            package_manager="zypper",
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
    from .windows_cursor import WIN2XCUR_SETUP_COMMANDS

    if distro is None:
        distro = detect_distro()

    commands = WIN2XCUR_SETUP_COMMANDS.get(distro.win2xcur_id, WIN2XCUR_SETUP_COMMANDS["other"])
    return commands


def distro_setup_key() -> str:
    """Return the setup-command key, using ``other`` for unknown distros."""
    info = detect_distro()
    direct = {
        "ubuntu": "ubuntu", "debian": "debian", "kali": "debian",
        "linuxmint": "debian", "mint": "debian", "pop": "ubuntu",
        "elementary": "ubuntu", "zorin": "ubuntu", "neon": "ubuntu",
        "fedora": "fedora", "rhel": "fedora", "rocky": "fedora",
        "almalinux": "fedora", "centos": "fedora", "arch": "arch",
        "manjaro": "arch", "endeavouros": "arch", "artix": "arch",
        "garuda": "arch", "opensuse-tumbleweed": "opensuse",
        "opensuse-leap": "opensuse", "opensuse": "opensuse", "sles": "opensuse",
        "alpine": "alpine",
    }
    if info.id in direct:
        return direct[info.id]
    id_like = read_os_release().get("ID_LIKE", "").lower().split()
    for family in id_like:
        if family in direct:
            return direct[family]
    return "other"


def distro_label() -> str:
    """Return the distribution's human-readable name without inventing one."""
    info = detect_distro()
    return read_os_release().get("PRETTY_NAME") or info.name or "Linux"
