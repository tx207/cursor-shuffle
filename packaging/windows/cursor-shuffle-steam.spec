# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Cursor Shuffle — **Steam build** (Windows).

This is the build that ships the Shop tab.  It differs from
``cursor-shuffle-win.spec`` (the public GitHub build) in exactly two ways:

* ``PySide6.QtWebEngine*`` is **included** — the Shop tab is a real browser.
* ``cursor_shuffle.ui.shop`` and the Steamworks binding are **included**.

The two artefacts must never be mixed up: the shop and the Steamworks
integration belong in the Steam build only.  Build this spec from the private
Steam repository, not from the public one.

Requires the full ``PySide6`` wheel (not ``PySide6-Essentials``), which is what
actually carries QtWebEngine, plus the Steamworks binding used at the
``cursor_shuffle.ui.shop.steam_auth._steamworks_get_ticket`` hook point.
"""

from pathlib import Path

ROOT = Path(SPECPATH).parents[1]

APP_NAME = "Cursor_Shuffle"
APP_ID = "io.github.tx207.cursor-shuffle"
ICON_PATH = ROOT / 'data' / 'icons' / 'hicolor' / 'scalable' / 'apps' / f'{APP_ID}.ico'

a = Analysis(
    [str(ROOT / 'main.py')],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / 'data'), 'data')],
    hiddenimports=[
        'cursor_engines.wincursor',
        'PIL.PngImagePlugin',
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtNetwork',
        'PySide6.QtSvg',
        'PySide6.QtWidgets',
        'cursor_shuffle.platforms.windows',
        'winreg',
        'ctypes.wintypes',
        # --- Shop tab (Steam build only) ---
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebChannel',
        'cursor_shuffle.ui.shop',
        'cursor_shuffle.ui.shop.window',
        'cursor_shuffle.ui.shop.bridge',
        'cursor_shuffle.ui.shop.host',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Still excluded: heavy Qt add-ons the app never imports.
        'PySide6.QtWebView',
        'PySide6.Qt3DAnimation',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DExtras',
        'PySide6.Qt3DInput',
        'PySide6.Qt3DLogic',
        'PySide6.Qt3DRender',
        'PySide6.QtQuick3D',
        'PySide6.QtSql',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        'PySide6.QtBluetooth',
        'PySide6.QtNfc',
        'PySide6.QtSensors',
        'PySide6.QtSerialPort',
        'PySide6.QtWebSockets',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        'PySide6.QtPrintSupport',
        'PySide6.QtTest',
        'cursor_shuffle.cursors.gnome_cursor_theme',
    ],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='cursor-shuffle',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='cursor-shuffle',
)
