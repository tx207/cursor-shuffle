<#
.SYNOPSIS
    Build Cursor Shuffle for Windows (portable ZIP and/or NSIS installer).
.DESCRIPTION
    Run on Windows from anywhere; outputs go to <repo>\dist. Python 3.10+, PyInstaller and
    Pillow are required. NSIS is required unless -SkipNSIS is specified.
#>

param(
    # Empty = read cursor_shuffle/__init__.py, so the installer can never be
    # built with a different version than the app reports at runtime.
    [string]$Version = "",
    [ValidateSet("x64")][string]$Arch = "x64",
    [switch]$SkipPyInstaller,
    [switch]$SkipNSIS,
    [switch]$SkipPortable
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

if ([string]::IsNullOrWhiteSpace($Version)) {
    $versionSource = Join-Path $PSScriptRoot "..\..\cursor_shuffle\__init__.py"
    $match = Select-String -Path $versionSource -Pattern '^_FALLBACK_VERSION = "([^"]+)"' |
        Select-Object -First 1
    if (-not $match) {
        throw "Could not read _FALLBACK_VERSION from $versionSource"
    }
    $Version = $match.Matches[0].Groups[1].Value
    Write-Host "==> Version from cursor_shuffle/__init__.py: $Version" -ForegroundColor DarkGray
}

$Version = $Version -replace '^v', ''
$versionParts = @($Version -split '\.' | Where-Object { $_ -match '^\d+$' })
if ($versionParts.Count -ge 1 -and $versionParts.Count -le 4) {
    while ($versionParts.Count -lt 4) {
        $versionParts += '0'
    }
    $ViVersion = ($versionParts[0..3]) -join '.'
} else {
    throw "Version must be numeric, for example 1.2.3 or 1.2.3.0 (without a leading v)."
}

if ($SkipNSIS -and $SkipPortable) {
    throw "Nothing to package: enable at least one of portable ZIP or NSIS."
}
if ($Version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') {
    throw "Version must be numeric, for example 1.2.3 or 1.2.3.0 (without a leading v)."
}

$ROOT = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $ROOT
$VENV_PYTHON = Join-Path $ROOT ".venv\Scripts\python.exe"
$DIST_DIR = "$ROOT\dist\cursor-shuffle"
$OUTPUT_DIR = "$ROOT\dist"
$INSTALLER_NAME = "Cursor_Shuffle_Setup_${Version}_${Arch}.exe"
$PORTABLE_NAME = "Cursor_Shuffle_Portable_${Version}_${Arch}.zip"
$PORTABLE_DIR = "$OUTPUT_DIR\Cursor_Shuffle_Portable_${Version}_${Arch}"

Write-Host "==> Cursor Shuffle Windows Build" -ForegroundColor Cyan
Write-Host "    Version: $Version (VI: $ViVersion)"
Write-Host "    Arch: $Arch"
Write-Host "    Root: $ROOT"

if (-not (Test-Path $VENV_PYTHON)) {
    throw "Missing $VENV_PYTHON. Create it with: python -m venv .venv"
}

# Check PyInstaller
& $VENV_PYTHON -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Error: PyInstaller not found in .venv. Install with: pip install pyinstaller"
    exit 1
}

# Ensure Windows .ico exists and is up to date with the source .svg
if ((-not $SkipPyInstaller) -or (-not $SkipNSIS)) {
    $SVG_ICON = "$ROOT\data\icons\hicolor\scalable\apps\io.github.tx207.cursor-shuffle.svg"
    $ICO_ICON = "$ROOT\data\icons\hicolor\scalable\apps\io.github.tx207.cursor-shuffle.ico"

    if (-not (Test-Path $SVG_ICON)) {
        Write-Error "Error: Source SVG icon not found: $SVG_ICON"
        exit 1
    }

    $needsIco = (-not (Test-Path $ICO_ICON)) -or ((Get-Item $SVG_ICON).LastWriteTimeUtc -gt (Get-Item $ICO_ICON).LastWriteTimeUtc)
    if ($needsIco) {
        Write-Host "`n==> Generating Windows .ico from .svg..." -ForegroundColor Yellow
        $icoScript = @'
import io
import os
from pathlib import Path
from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
svg_path = Path(r"__SVG_ICON__")
ico_path = Path(r"__ICO_ICON__")
app = QGuiApplication.instance() or QGuiApplication([])
renderer = QSvgRenderer(str(svg_path))
if not renderer.isValid():
    raise SystemExit(f"Invalid SVG icon: {svg_path}")
img = QImage(256, 256, QImage.Format.Format_ARGB32)
img.fill(Qt.GlobalColor.transparent)
painter = QPainter(img)
renderer.render(painter)
painter.end()
buf = QBuffer()
buf.open(QIODevice.OpenModeFlag.WriteOnly)
img.save(buf, "PNG")
pil_img = Image.open(io.BytesIO(bytes(buf.data())))
pil_img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(f"Created {ico_path}")
'@
        $icoScript = $icoScript.Replace("__SVG_ICON__", $SVG_ICON).Replace("__ICO_ICON__", $ICO_ICON)
        $icoScript | & $VENV_PYTHON -
        if (($LASTEXITCODE -ne 0) -or (-not (Test-Path $ICO_ICON))) {
            Write-Error "Error: Failed to generate .ico icon. Ensure PySide6-Essentials and pillow are installed in .venv."
            exit 1
        }
    }
}

if (-not $SkipPyInstaller) {
    Write-Host "`n==> Running PyInstaller..." -ForegroundColor Yellow

    # Clean previous builds
    Remove-Item -Recurse -Force "$ROOT\dist", "$ROOT\build" -ErrorAction SilentlyContinue

    # Run PyInstaller
    & $VENV_PYTHON -m PyInstaller `
        --noconfirm `
        --clean `
        "$ROOT\packaging\windows\cursor-shuffle-win.spec"

    if (($LASTEXITCODE -ne 0) -or (-not (Test-Path "$DIST_DIR\cursor-shuffle.exe"))) {
        Write-Error "Error: PyInstaller failed or did not create cursor-shuffle.exe"
        exit 1
    }

    # The tray agent (agent\, Rust) holds the tray icon and the schedule while the
    # window is closed. Link the C runtime in: nothing beside it provides one.
    Write-Host "`n==> Building the tray agent..." -ForegroundColor Yellow
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Error "Error: cargo not found. Install Rust from https://rustup.rs to build the tray agent."
        exit 1
    }
    $previousRustFlags = $env:RUSTFLAGS
    $env:RUSTFLAGS = "-C target-feature=+crt-static"
    & cargo build --release --locked --manifest-path "$ROOT\agent\Cargo.toml" --target-dir "$ROOT\agent\target"
    $env:RUSTFLAGS = $previousRustFlags
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Error: building the tray agent failed"
        exit 1
    }
    Copy-Item -Force "$ROOT\agent\target\release\cursor-shuffle-agent.exe" $DIST_DIR
}

# Create portable ZIP
if (-not (Test-Path "$DIST_DIR\cursor-shuffle.exe")) {
    Write-Error "Error: PyInstaller output not found at $DIST_DIR\cursor-shuffle.exe"
    exit 1
}

Write-Host "`n==> Creating portable ZIP..." -ForegroundColor Yellow

Remove-Item -Recurse -Force $PORTABLE_DIR -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $PORTABLE_DIR | Out-Null

# Copy the PyInstaller output
Copy-Item -Recurse -Force "$DIST_DIR\*" "$PORTABLE_DIR\"

# Create ZIP
Compress-Archive -Path "$PORTABLE_DIR\*" -DestinationPath "$OUTPUT_DIR\$PORTABLE_NAME" -Force
Write-Host "==> Portable ZIP created: $PORTABLE_NAME" -ForegroundColor Green

# Build NSIS Installer
if (-not $SkipNSIS) {
    Write-Host "`n==> Building NSIS installer..." -ForegroundColor Yellow
    $MAKENSIS = "makensis"
    if (-not (Get-Command $MAKENSIS -ErrorAction SilentlyContinue)) {
        $NSIS_PATHS = @(
            "C:\Program Files (x86)\NSIS\makensis.exe",
            "C:\Program Files\NSIS\makensis.exe",
            "$env:ProgramFiles\NSIS\makensis.exe",
            "${env:ProgramFiles(x86)}\NSIS\makensis.exe"
        )
        foreach ($path in $NSIS_PATHS) {
            if (Test-Path $path) { $MAKENSIS = $path; break }
        }
    }
    if (-not (Get-Command $MAKENSIS -ErrorAction SilentlyContinue)) {
        Write-Warning "NSIS (makensis) not found. Skipping installer build."
        Write-Warning "Install NSIS from https://nsis.sourceforge.io/ to create the .exe installer."
    } else {
        $NSIS_SCRIPT = "$ROOT\packaging\windows\installer.nsi"
        if (-not (Test-Path $NSIS_SCRIPT)) {
            Write-Error "NSIS script not found: $NSIS_SCRIPT"
            exit 1
        }

        # Define NSIS variables
        $NSIS_DEFINES = @(
            "/DVERSION=$Version",
            "/DVI_VERSION=$ViVersion",
            "/DARCH=$Arch",
            "/DAPP_NAME=Cursor Shuffle",
            "/DAPP_ID=io.github.tx207.cursor-shuffle",
            "/DOUTPUT=$OUTPUT_DIR\$INSTALLER_NAME",
            "/DSOURCEDIR=$PORTABLE_DIR"
        )

        & $MAKENSIS @NSIS_DEFINES $NSIS_SCRIPT

        if (($LASTEXITCODE -eq 0) -and (Test-Path "$OUTPUT_DIR\$INSTALLER_NAME")) {
            Write-Host "==> NSIS Installer created: $INSTALLER_NAME" -ForegroundColor Green
            Write-Host "    Size: $([math]::Round((Get-Item "$OUTPUT_DIR\$INSTALLER_NAME").Length / 1MB, 1)) MB" -ForegroundColor Gray
        } else {
            Write-Error "NSIS build failed - installer not found"
            exit 1
        }
    }
}

Write-Host "`n==> Build completed successfully!" -ForegroundColor Cyan
Write-Host "Output directory: $OUTPUT_DIR"
if (-not $SkipNSIS) { Write-Host "  - $INSTALLER_NAME (NSIS installer)" }
if (-not $SkipPortable) { Write-Host "  - $PORTABLE_NAME (portable ZIP)" }
