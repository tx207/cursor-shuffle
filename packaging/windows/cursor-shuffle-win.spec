# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Cursor Shuffle — Windows build."""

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
        # NOTE: cursor_shuffle.ui.shop is deliberately absent — the Shop tab
        # and Steamworks are excluded from the public GitHub build.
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
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # --- Shop / Steamworks: excluded from the public GitHub build ---
        # The Shop tab ships in the Steam build only.  Excluding the whole
        # package keeps both the shop code and any Steamworks integration out
        # of the public artefact; MainWindow degrades to the author's credits
        # plus the Steam link when the package cannot be imported.
        'cursor_shuffle.ui.shop',
        'cursor_shuffle.ui.shop.config',
        'cursor_shuffle.ui.shop.security',
        'cursor_shuffle.ui.shop.importer',
        'cursor_shuffle.ui.shop.steam_auth',
        'cursor_shuffle.ui.shop.downloads',
        'cursor_shuffle.ui.shop.bridge',
        'cursor_shuffle.ui.shop.pages',
        'cursor_shuffle.ui.shop.profiles',
        'cursor_shuffle.ui.shop.webengine',
        'cursor_shuffle.ui.shop.window',
        'cursor_shuffle.ui.shop.host',
        'steamworks',
        'steamworks.py',
        # Heavy Qt add-ons the app never imports:
        'PySide6.QtWebEngine',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebView',
        'PySide6.Qt3DAnimation',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DExtras',
        'PySide6.Qt3DInput',
        'PySide6.Qt3DLogic',
        'PySide6.Qt3DRender',
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtQuick3D',
        'PySide6.QtQuickWidgets',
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
        'PySide6.QtOpenGL',
        'PySide6.QtOpenGLWidgets',
        'PySide6.QtXml',
        'PySide6.QtTest',
        'PySide6.QtDBus',
        # Linux-only runtime integration (imported lazily in LinuxBackend.apply_theme).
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
