#!/usr/bin/env bash
# Build Cursor_Shuffle-<version>-<arch>.AppImage
#
# Pipeline: PyInstaller (slim spec, stripped) -> pruned AppDir -> appimagetool
# with the static FUSE 3 type2-runtime, so the AppImage runs on modern
# distros that ship only FUSE 3 (no libfuse2). Compression defaults to zstd:
# the static FUSE 3 runtime (squashfuse) cannot mount xz payloads, and the
# current appimagetool bundles an mksquashfs with zstd support only. Override
# with APPIMAGE_COMP=xz only if you supply a runtime/mksquashfs that supports
# it — a default xz image would fail to start on FUSE3-only systems.
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
cd "$ROOT"

APP_ID="io.github.tx207.cursor-shuffle"
APP_NAME="Cursor_Shuffle"
ARCH="$(uname -m)"
case "$ARCH" in
    amd64) ARCH="x86_64" ;;
esac
DIST_DIR="$ROOT/dist/cursor-shuffle"
APPDIR="$ROOT/AppDir"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Error: .venv/bin/python not found. Create it with: python3 -m venv .venv" >&2
    exit 1
fi

VERSION="$("$ROOT/.venv/bin/python" -c 'from cursor_shuffle import APP_VERSION; print(APP_VERSION)')"
OUTPUT="$ROOT/${APP_NAME}-${VERSION}-${ARCH}.AppImage"

"$ROOT/.venv/bin/python" -c "import PySide6" >/dev/null
"$ROOT/.venv/bin/python" -c "import PyInstaller" >/dev/null || {
    echo "Error: PyInstaller not found in .venv. Install with: pip install pyinstaller" >&2
    exit 1
}

rm -rf "$ROOT/dist" "$ROOT/build" "$APPDIR"
"$ROOT/.venv/bin/python" -m PyInstaller \
    --noconfirm \
    --clean \
    "$ROOT/packaging/linux/cursor-shuffle.spec"

if [ ! -x "$DIST_DIR/cursor-shuffle" ]; then
    echo "Error: PyInstaller did not create the cursor-shuffle executable." >&2
    exit 1
fi

# The tray agent (agent/, Rust) holds the tray icon and the schedule while the
# window is closed. It goes beside the app, which copies it out of the image.
if ! command -v cargo >/dev/null 2>&1; then
    echo "Error: cargo not found. Install Rust (https://rustup.rs) to build the tray agent." >&2
    exit 1
fi
cargo build --release --locked --manifest-path "$ROOT/agent/Cargo.toml" --target-dir "$ROOT/agent/target"
install -m 755 "$ROOT/agent/target/release/cursor-shuffle-agent" "$DIST_DIR/"

mkdir -p \
    "$APPDIR/usr/bin" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
    "$APPDIR/usr/share/metainfo" \
    "$APPDIR/usr/share/cursor-shuffle/gnome-shell-extension"

cp -a "$DIST_DIR/." "$APPDIR/usr/bin/"
cp "$ROOT/data/$APP_ID.desktop" "$APPDIR/$APP_ID.desktop"
cp "$ROOT/data/$APP_ID.desktop" "$APPDIR/usr/share/applications/$APP_ID.desktop"
cp "$ROOT/data/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$APPDIR/.DirIcon"
cp "$ROOT/data/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$APPDIR/$APP_ID.svg"
cp "$ROOT/data/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
cp "$ROOT/data/$APP_ID.metainfo.xml" \
    "$APPDIR/usr/share/metainfo/$APP_ID.metainfo.xml"
cp -a "$ROOT/packaging/gnome-shell-extension/." \
    "$APPDIR/usr/share/cursor-shuffle/gnome-shell-extension/"

# ---------------------------------------------------------------------------
# Slim the AppDir: drop everything the app does not use at runtime.
# (The spec already excludes the big Qt modules; this is the belt-and-braces
# pass over whatever PyInstaller's Qt hooks still collected.)
# ---------------------------------------------------------------------------
echo "==> Pruning unused files from AppDir…"
find "$APPDIR" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
find "$APPDIR" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.pyi' \) -delete 2>/dev/null || true
find "$APPDIR" -type f \( -name '*.h' -o -name '*.hpp' \) -delete 2>/dev/null || true
find "$APPDIR" -type d \( -name tests -o -name test -o -name include -o -name doc -o -name docs \) -exec rm -rf {} + 2>/dev/null || true

QT_DIR="$APPDIR/usr/bin/_internal/PySide6/Qt"
if [ -d "$QT_DIR" ]; then
    # Qt translations: Cursor Shuffle ships its own vi/en strings; Qt's
    # built-in dialogs fall back to English without these files.
    find "$QT_DIR" -name '*.qm' -delete 2>/dev/null || true
    rm -rf "$QT_DIR/qml" "$APPDIR/usr/bin/_internal/PySide6/Qt/qml" 2>/dev/null || true
    # Unused plugin categories (keep: platforms, imageformats, iconengines,
    # style, tls, generic, platforminputcontexts, xcbglintegrations).
    for plugin_dir in sqldrivers mediaservice multimedia position sensors \
                      printsupport webview networkinformation; do
        rm -rf "$QT_DIR/plugins/$plugin_dir" 2>/dev/null || true
    done
    rm -f "$APPDIR/usr/bin/_internal"/libQt6WebEngine* \
          "$APPDIR/usr/bin/_internal"/libQt6Quick* \
          "$APPDIR/usr/bin/_internal"/libQt6Qml* \
          "$APPDIR/usr/bin/_internal"/libQt6Sql* \
          "$APPDIR/usr/bin/_internal"/libQt6Multimedia* \
          "$APPDIR/usr/bin/_internal"/libQt6Bluetooth* \
          "$APPDIR/usr/bin/_internal"/libQt63D* \
          "$APPDIR/usr/bin/_internal"/libQt6Pdf* \
          "$APPDIR/usr/bin/_internal"/libQt6Charts* \
          "$APPDIR/usr/bin/_internal"/libQt6DataVisualization* 2>/dev/null || true
    rm -rf "$APPDIR/usr/bin/_internal/PySide6/QtWebEngineProcess.app" 2>/dev/null || true
fi

# The C++ runtime must come from the host: graphics drivers are loaded into this
# process and may need a newer one than the (deliberately old) build system has.
rm -f "$APPDIR/usr/bin/_internal/libstdc++.so.6" "$APPDIR/usr/bin/_internal/libgcc_s.so.1"

echo "==> Stripping binaries…"
find "$APPDIR/usr/bin" -type f -name '*.so*' -exec strip --strip-unneeded {} + 2>/dev/null || true
strip --strip-unneeded "$APPDIR/usr/bin/cursor-shuffle" 2>/dev/null || true

# ---------------------------------------------------------------------------
# AppRun: first launch installs a .desktop entry pointing at the AppImage so
# Cursor Shuffle shows up in the GNOME App Grid (XDG_DATA_HOME/applications).
# ---------------------------------------------------------------------------
cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
export APPDIR="$HERE"
# Tell the app when xcb is our choice, so host programs do not inherit it.
unset CURSOR_SHUFFLE_FORCED_QPA
if [ -z "${QT_QPA_PLATFORM:-}" ]; then
    export CURSOR_SHUFFLE_FORCED_QPA=1
fi
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"

APP_ID="io.github.tx207.cursor-shuffle"
APPIMAGE_PATH="${APPIMAGE:-}"
# Install the bundled GNOME bridge per-user on GNOME Wayland. It is a
# Shell extension, not a system service; no root permission is needed.
if [ "${CURSOR_SHUFFLE_FROM_AGENT:-}" != "1" ] && \
    [[ "${XDG_CURRENT_DESKTOP:-} ${DESKTOP_SESSION:-}" =~ [Gg][Nn][Oo][Mm][Ee] ]] && \
    { [ "${XDG_SESSION_TYPE:-}" = "wayland" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    EXTENSION_UUID="cursor-shuffle@tx207.github.io"
    EXTENSION_SOURCE="$HERE/usr/share/cursor-shuffle/gnome-shell-extension"
    EXTENSIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions"
    EXTENSION_DEST="$EXTENSIONS_DIR/$EXTENSION_UUID"
    if [ -d "$EXTENSION_SOURCE" ] && command -v gnome-extensions >/dev/null 2>&1; then
        if mkdir -p "$EXTENSION_DEST" && cp -a "$EXTENSION_SOURCE/." "$EXTENSION_DEST/"; then
            if ! gnome-extensions enable "$EXTENSION_UUID"; then
                echo "Warning: GNOME Shell could not enable the Cursor Shuffle bridge." >&2
                echo "Enable it with: gnome-extensions enable $EXTENSION_UUID" >&2
            fi
        else
            echo "Warning: could not install the per-user GNOME Shell bridge." >&2
        fi
    else
        echo "Warning: gnome-extensions was not found; the Wayland typing gesture is unavailable." >&2
    fi
fi
# The tray agent's background commands leave the menu entry alone.
if [ -z "${CURSOR_SHUFFLE_FROM_AGENT:-}" ] && \
    [ -n "$APPIMAGE_PATH" ] && [ -f "$APPIMAGE_PATH" ] && [ -x "$APPIMAGE_PATH" ]; then
    DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
    APPLICATIONS_DIR="$DATA_HOME/applications"
    ICONS_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
    DESKTOP_FILE="$APPLICATIONS_DIR/$APP_ID.desktop"
    ICON_FILE="$ICONS_DIR/$APP_ID.svg"
    ESCAPED_APPIMAGE="$(printf '%s' "$APPIMAGE_PATH" | sed \
        -e 's/\\/\\\\/g' \
        -e 's/"/\\"/g' \
        -e 's/`/\\`/g' \
        -e 's/\$/\\$/g')"

    if mkdir -p "$APPLICATIONS_DIR" "$ICONS_DIR" && \
        cp "$HERE/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg" "$ICON_FILE"; then
        DESKTOP_TMP="$DESKTOP_FILE.tmp.$$"
        if cat > "$DESKTOP_TMP" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Cursor Shuffle
Comment=Shuffle cursor themes on Linux and Windows
Exec="$ESCAPED_APPIMAGE"
Icon=$ICON_FILE
Terminal=false
Categories=Settings;DesktopSettings;
Keywords=cursor;mouse;pointer;xcursor;theme;gnome;shuffle;
StartupNotify=true
DESKTOP
        then
            mv "$DESKTOP_TMP" "$DESKTOP_FILE"
            if command -v update-desktop-database >/dev/null 2>&1; then
                update-desktop-database "$APPLICATIONS_DIR" || \
                    echo "Warning: failed to refresh desktop application database." >&2
            fi
        else
            rm -f "$DESKTOP_TMP"
            echo "Warning: failed to create Cursor Shuffle desktop entry." >&2
        fi
    else
        echo "Warning: failed to install Cursor Shuffle desktop icon." >&2
    fi
fi

exec "$HERE/usr/bin/cursor-shuffle" "$@"
EOF
chmod 755 "$APPDIR/AppRun" "$APPDIR/usr/bin/cursor-shuffle"

# ---------------------------------------------------------------------------
# appimagetool: prefer an explicit $APPIMAGETOOL, then tools/, then PATH.
# The current AppImage/appimagetool embeds/downloads the static FUSE 3
# type2-runtime; pin an explicit runtime file with --runtime-file when one
# is available locally (tools/runtime-<arch> or $APPIMAGETOOL_RUNTIME_FILE).
# ---------------------------------------------------------------------------
resolve_appimagetool() {
    if [ -n "${APPIMAGETOOL:-}" ] && [ -x "${APPIMAGETOOL}" ]; then
        printf '%s' "$APPIMAGETOOL"; return 0
    fi
    for candidate in \
        "$ROOT/tools/appimagetool-$ARCH.AppImage" \
        "$ROOT/tools/appimagetool-x86_64.AppImage" \
        "$ROOT/tools/appimagetool"; do
        if [ -x "$candidate" ]; then
            printf '%s' "$candidate"; return 0
        fi
    done
    if command -v appimagetool >/dev/null 2>&1; then
        command -v appimagetool; return 0
    fi
    # Last resort: download the current appimagetool (FUSE 3 capable).
    local dest="$ROOT/tools/appimagetool-$ARCH.AppImage"
    mkdir -p "$ROOT/tools"
    echo "==> appimagetool not found; downloading to $dest …" >&2
    if command -v wget >/dev/null 2>&1; then
        wget -q "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage" -O "$dest" && chmod +x "$dest" && printf '%s' "$dest" && return 0
    elif command -v curl >/dev/null 2>&1; then
        curl -fsSL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage" -o "$dest" && chmod +x "$dest" && printf '%s' "$dest" && return 0
    fi
    return 1
}

APPIMAGETOOL_BIN="$(resolve_appimagetool)" || {
    echo "Error: appimagetool not found and download failed." >&2
    echo "Download it from https://github.com/AppImage/appimagetool/releases" >&2
    echo "and place it at $ROOT/tools/appimagetool-$ARCH.AppImage" >&2
    exit 1
}
echo "==> Using appimagetool: $APPIMAGETOOL_BIN"

# appimagetool is itself an AppImage; allow it to run without FUSE (CI).
export APPIMAGE_EXTRACT_AND_RUN="${APPIMAGE_EXTRACT_AND_RUN:-1}"

APPIMAGETOOL_ARGS=()
if "$APPIMAGETOOL_BIN" --help 2>&1 | grep -q -- '--runtime-file'; then
    RUNTIME_FILE="${APPIMAGETOOL_RUNTIME_FILE:-${APPIMAGE_RUNTIME_FILE:-}}"
    if [ -z "$RUNTIME_FILE" ] && [ -f "$ROOT/tools/runtime-$ARCH" ]; then
        RUNTIME_FILE="$ROOT/tools/runtime-$ARCH"
    fi
    if [ -n "$RUNTIME_FILE" ] && [ -f "$RUNTIME_FILE" ]; then
        echo "==> Using explicit FUSE 3 runtime: $RUNTIME_FILE"
        APPIMAGETOOL_ARGS+=("--runtime-file" "$RUNTIME_FILE")
    else
        echo "==> No explicit runtime file; appimagetool will embed the current static FUSE 3 type2-runtime."
    fi
fi

APPIMAGE_COMP="${APPIMAGE_COMP:-zstd}"
if "$APPIMAGETOOL_BIN" --help 2>&1 | grep -q -- '--comp'; then
    echo "==> Squashfs compression: $APPIMAGE_COMP"
    APPIMAGETOOL_ARGS+=("--comp" "$APPIMAGE_COMP")
fi

rm -f "$OUTPUT"
ARCH="$ARCH" "$APPIMAGETOOL_BIN" "${APPIMAGETOOL_ARGS[@]}" "$APPDIR" "$OUTPUT"
chmod 755 "$OUTPUT"

# Guard: the legacy runtime is trivially recognisable by this string. If it
# shows up, the image will still demand libfuse2 on FUSE3-only distros.
if grep -a -q 'libfuse\.so\.2' "$OUTPUT" 2>/dev/null; then
    echo "Warning: embedded runtime still references libfuse.so.2 (FUSE 2)." >&2
    echo "Update appimagetool / pass --runtime-file with the static FUSE 3 type2-runtime." >&2
fi

echo "Built: $OUTPUT"
ls -lh "$OUTPUT"
