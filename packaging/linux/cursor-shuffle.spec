# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Cursor Shuffle — deliberately slim.

Unlike the 1.x spec this does NOT ``collect_all("PySide6")`` (which drags in
QtWebEngine, QtQuick/QML, Qt3D, multimedia, SQL, ...). Only the Qt modules
the app actually imports are collected by PyInstaller's Qt hooks, everything
else is excluded below, binaries are stripped, and UPX is off (squashfs
compression in the AppImage makes UPX redundant, and UPX-packed Qt plugins
are a recurring source of loader warnings).
"""

from pathlib import Path

ROOT = Path(SPECPATH).parents[1]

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
        'PySide6.QtDBus',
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
        # Windows-specific modules (excluded on Linux build)
        'cursor_shuffle.platforms.windows',
        'winreg',
        'ctypes.wintypes',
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
    strip=True,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=True,
    upx=False,
    upx_exclude=[],
    name='cursor-shuffle',
)
