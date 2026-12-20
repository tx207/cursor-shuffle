"""GitHub Releases update checks for the Windows desktop app."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

from . import APP_VERSION

RELEASE_API_URL = "https://api.github.com/repos/tx207/cursor-shuffle/releases/latest"
RELEASES_URL = "https://github.com/tx207/cursor-shuffle/releases/latest"
_INSTALLER_NAME = re.compile(r"^Cursor_Shuffle_Setup_(\d+\.\d+\.\d+(?:\.\d+)?)_x64\.exe$", re.IGNORECASE)
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?(?:[-+].*)?$", re.IGNORECASE)


def _version_parts(version: str) -> tuple[int, int, int, int] | None:
    match = _VERSION.fullmatch(str(version).strip())
    if not match:
        return None
    major, minor, patch, revision = match.groups()
    return int(major), int(minor), int(patch), int(revision or 0)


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
    if not isinstance(page_url, str) or not page_url.startswith(RELEASES_URL.rsplit("/", 1)[0] + "/tag/"):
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
            expected_prefix = f"/tx207/cursor-shuffle/releases/download/{tag}/"
            parsed_url = urlsplit(download_url) if isinstance(download_url, str) else None
            if (
                parsed_url is not None
                and parsed_url.scheme == "https"
                and parsed_url.netloc == "github.com"
                and parsed_url.path.startswith(expected_prefix)
                and unquote(parsed_url.path.rsplit("/", 1)[-1]) == name
            ):
                asset_url = str(download_url)
                installer_asset = {
                    "name": name,
                    "url": download_url,
                    "size": asset.get("size"),
                    "digest": asset.get("digest"),
                }
                break

    return {
        "version": tag.lstrip("v"),
        "release_url": page_url,
        "download_url": asset_url,
        "installer_asset": installer_asset,
        "current_version": current_version,
    }


def download_release_installer(
    asset: dict,
    *,
    timeout: float = 30.0,
    progress=None,
) -> Path:
    """Download and verify the official release installer to a temporary file."""
    name = str(asset.get("name", ""))
    if not _INSTALLER_NAME.fullmatch(name):
        raise ValueError("The release does not contain a supported Windows installer")
    url = asset.get("url")
    parsed_url = urlsplit(url) if isinstance(url, str) else None
    if (
        parsed_url is None
        or parsed_url.scheme != "https"
        or parsed_url.netloc != "github.com"
        or not parsed_url.path.startswith("/tx207/cursor-shuffle/releases/download/")
        or unquote(parsed_url.path.rsplit("/", 1)[-1]) != name
    ):
        raise ValueError("Untrusted installer download URL")
    url = str(url)

    try:
        expected_size = int(asset["size"])
    except (KeyError, TypeError, ValueError):
        expected_size = 0
    if expected_size < 0 or expected_size > 300 * 1024 * 1024:
        raise ValueError("Installer size is invalid or exceeds the 300 MB safety limit")

    digest = asset.get("digest")
    expected_digest = None
    if digest:
        if not isinstance(digest, str) or not digest.startswith("sha256:"):
            raise ValueError("Unsupported installer checksum format")
        expected_digest = digest.split(":", 1)[1].lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
            raise ValueError("Invalid installer checksum")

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
                if received > 300 * 1024 * 1024 or (expected_size and received > expected_size):
                    raise ValueError("Downloaded installer is larger than expected")
                output.write(chunk)
                checksum.update(chunk)
                if progress:
                    progress(received, expected_size)
        if not received or (expected_size and received != expected_size):
            raise ValueError("Downloaded installer size does not match the release metadata")
        if expected_digest and checksum.hexdigest() != expected_digest:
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
