"""GitHub Releases update checks for the Windows desktop app."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .. import APP_VERSION

RELEASE_API_URL = "https://api.github.com/repos/tx207/cursor-shuffle/releases/latest"
_RELEASES_BASE = "https://github.com/tx207/cursor-shuffle/releases"
RELEASES_URL = f"{_RELEASES_BASE}/latest"
PENDING_UPDATE_FILE = "pending_update.json"
_INSTALLER_NAME = re.compile(r"^Cursor_Shuffle_Setup_(\d+\.\d+\.\d+(?:\.\d+)?)_x64\.exe$", re.IGNORECASE)
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?(?:[-+][0-9a-z.+-]*)?$", re.IGNORECASE)
_SHA256_DIGEST = re.compile(r"sha256:([0-9a-f]{64})", re.IGNORECASE)
_MAX_INSTALLER_BYTES = 300 * 1024 * 1024


def _version_parts(version: str) -> tuple[int, int, int, int] | None:
    match = _VERSION.fullmatch(str(version).strip())
    if not match:
        return None
    major, minor, patch, revision = match.groups()
    return int(major), int(minor), int(patch), int(revision or 0)


def _installer_integrity(asset: dict) -> tuple[int, str]:
    """Return the published size and SHA-256, or raise when either is unusable.

    The installer is executed after the download, so missing metadata must
    block the update instead of skipping the check.
    """
    size = asset.get("size")
    if type(size) is not int or not 0 < size <= _MAX_INSTALLER_BYTES:
        raise ValueError("Installer size is missing, invalid or exceeds the 300 MB safety limit")
    digest = asset.get("digest")
    match = _SHA256_DIGEST.fullmatch(digest) if isinstance(digest, str) else None
    if match is None:
        raise ValueError("The release does not publish a valid SHA-256 installer checksum")
    return size, match.group(1).lower()


def check_latest_release(current_version: str = APP_VERSION, timeout: float = 8.0) -> dict | None:
    """Return latest release metadata if it is newer, else ``None``.

    Network and malformed-response errors are raised for the caller to handle.
    Only the known project's official GitHub release page and Windows installer
    asset are accepted as destinations.
    """
    current = _version_parts(current_version)
    if current is None:
        raise ValueError(f"Invalid current version: {current_version!r}")

    request = Request(
        RELEASE_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Cursor-Shuffle-Update-Checker",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    tag = str(payload.get("tag_name", ""))
    latest = _version_parts(tag)
    if latest is None or latest <= current:
        return None

    page_url = payload.get("html_url")
    if page_url != f"{_RELEASES_BASE}/tag/{tag}":
        page_url = RELEASES_URL

    asset_url = page_url
    installer_asset: dict[str, Any] | None = None
    assets = payload.get("assets", [])
    if isinstance(assets, list):
        expected = f"Cursor_Shuffle_Setup_{tag.lstrip('v')}_x64.exe".lower()
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", ""))
            if name.lower() != expected:
                continue
            download_url = asset.get("browser_download_url")
            if download_url != f"{_RELEASES_BASE}/download/{tag}/{name}":
                continue
            asset_url = download_url
            try:
                _installer_integrity(asset)
            except ValueError:
                # Unverifiable: offer the download page, never a direct install.
                break
            installer_asset = {
                "name": name,
                "url": download_url,
                "size": asset["size"],
                "digest": asset["digest"],
            }
            break

    return {
        "version": tag.lstrip("v"),
        "release_url": page_url,
        "download_url": asset_url,
        "installer_asset": installer_asset,
        "current_version": current_version,
    }


def _validated_pending_release(data: Any, current_version: str) -> dict | None:
    """Validate a cached release payload written by ``--check-update``."""
    if not isinstance(data, dict):
        return None
    current = _version_parts(current_version)
    version = str(data.get("version", "")).strip()
    latest = _version_parts(version)
    if current is None or latest is None or latest <= current:
        return None
    if str(data.get("current_version", "")) != current_version:
        return None

    tags = (f"v{version}", version)
    allowed_pages = (RELEASES_URL, *(f"{_RELEASES_BASE}/tag/{tag}" for tag in tags))
    page_url = data.get("release_url")
    if page_url not in allowed_pages:
        page_url = RELEASES_URL

    installer_asset: dict[str, Any] | None = None
    raw_asset = data.get("installer_asset")
    if isinstance(raw_asset, dict):
        name = str(raw_asset.get("name", ""))
        match = _INSTALLER_NAME.fullmatch(name)
        url = raw_asset.get("url")
        if match and match.group(1) == version and url in (
            f"{_RELEASES_BASE}/download/{tag}/{name}" for tag in tags
        ):
            try:
                _installer_integrity(raw_asset)
            except ValueError:
                pass
            else:
                installer_asset = {
                    "name": name,
                    "url": url,
                    "size": raw_asset["size"],
                    "digest": raw_asset["digest"],
                }

    download_url = data.get("download_url")
    if installer_asset is not None:
        download_url = installer_asset["url"]
    elif download_url not in (
        page_url,
        *(
            f"{_RELEASES_BASE}/download/{tag}/Cursor_Shuffle_Setup_{version}_x64.exe"
            for tag in tags
        ),
    ):
        download_url = page_url

    return {
        "version": version,
        "release_url": page_url,
        "download_url": download_url,
        "installer_asset": installer_asset,
        "current_version": current_version,
    }


def save_pending_update(
    config_dir: Path,
    release: dict,
    *,
    checked_at: float | None = None,
) -> Path:
    """Persist update metadata atomically for the tray agent and GUI handover."""
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / PENDING_UPDATE_FILE
    payload = {
        **release,
        "checked_at": time.time() if checked_at is None else float(checked_at),
    }
    fd, tmp_name = tempfile.mkstemp(dir=config_dir, prefix=f".{PENDING_UPDATE_FILE}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def clear_pending_update(config_dir: Path) -> None:
    """Remove any cached update notification metadata."""
    (config_dir / PENDING_UPDATE_FILE).unlink(missing_ok=True)


def load_pending_update(
    config_dir: Path,
    current_version: str = APP_VERSION,
    *,
    consume: bool = False,
) -> dict | None:
    """Load and validate ``pending_update.json``, optionally removing it."""
    path = config_dir / PENDING_UPDATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    finally:
        if consume:
            path.unlink(missing_ok=True)
    return _validated_pending_release(data, current_version)


def download_release_installer(
    asset: dict,
    *,
    timeout: float = 30.0,
    progress=None,
) -> Path:
    """Download and verify the official release installer to a temporary file."""
    name = str(asset.get("name", ""))
    name_match = _INSTALLER_NAME.fullmatch(name)
    if name_match is None:
        raise ValueError("The release does not contain a supported Windows installer")
    url = asset.get("url")
    version = name_match.group(1)
    # Whole-URL comparison: a prefix check would accept "..", "@" or a query.
    if url not in (f"{_RELEASES_BASE}/download/{tag}/{name}" for tag in (f"v{version}", version)):
        raise ValueError("Untrusted installer download URL")
    expected_size, expected_digest = _installer_integrity(asset)

    request = Request(url, headers={"User-Agent": "Cursor-Shuffle-Updater"})  # noqa: S310
    fd, tmp_name = tempfile.mkstemp(prefix="cursor-shuffle-update-", suffix=".exe")
    destination = Path(tmp_name)
    received = 0
    checksum = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as output, urlopen(request, timeout=timeout) as response:
            while True:
                chunk = response.read(128 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > expected_size:
                    raise ValueError("Downloaded installer is larger than expected")
                output.write(chunk)
                checksum.update(chunk)
                if progress:
                    progress(received, expected_size)
        if received != expected_size:
            raise ValueError("Downloaded installer size does not match the release metadata")
        if checksum.hexdigest() != expected_digest:
            raise ValueError("Downloaded installer checksum verification failed")
        return destination
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def launch_windows_installer(installer_path: str | Path, app_pid: int, app_executable: str | Path) -> Path:
    """Schedule a silent per-user install after this app process has exited.

    The detached PowerShell helper survives the app shutdown, waits for the
    executable to release its files, runs the GitHub release installer into
    the current app directory (which works for both installed and portable
    builds), then reopens the updated app. No administrator privileges are requested.
    ``installer.nsi`` recognises a portable copy by its missing uninstaller and
    then replaces the files only, without registering an installed application.
    """
    if sys.platform != "win32":
        raise OSError("Direct installation is supported only on Windows")
    installer = Path(installer_path).resolve(strict=True)
    app_exe = Path(app_executable).resolve()
    script = r'''$ErrorActionPreference = 'Stop'
$installer = $env:CS_UPDATE_INSTALLER
$application = $env:CS_UPDATE_APP
$installDir = $env:CS_UPDATE_INSTALL_DIR
try {
    $parent = [int]$env:CS_UPDATE_PARENT_PID
    while (Get-Process -Id $parent -ErrorAction SilentlyContinue) {
        Start-Sleep -Milliseconds 250
    }
    $arguments = '/S /NOSTARTMENU /NODESKTOP /NOAUTOSTART /D=' + $installDir
    $setup = Start-Process -FilePath $installer -ArgumentList $arguments -PassThru -Wait
    if ($setup.ExitCode -eq 0 -and (Test-Path -LiteralPath $application)) {
        Start-Process -FilePath $application
        Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
    } elseif (Test-Path -LiteralPath $application) {
        Start-Process -FilePath $application
    }
} catch {
    # Keep the verified installer available for recovery, but reopen the old app.
    if (Test-Path -LiteralPath $application) {
        Start-Process -FilePath $application
    }
} finally {
    Remove-Item -LiteralPath $env:CS_UPDATE_SCRIPT -Force -ErrorAction SilentlyContinue
}'''
    fd, script_name = tempfile.mkstemp(prefix="cursor-shuffle-update-", suffix=".ps1")
    helper = Path(script_name)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(script)
    env = os.environ.copy()
    env.update({
        "CS_UPDATE_INSTALLER": str(installer),
        "CS_UPDATE_APP": str(app_exe),
        "CS_UPDATE_INSTALL_DIR": str(app_exe.parent),
        "CS_UPDATE_PARENT_PID": str(int(app_pid)),
        "CS_UPDATE_SCRIPT": str(helper),
    })
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(helper)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )
    except Exception:
        helper.unlink(missing_ok=True)
        raise
    return helper
