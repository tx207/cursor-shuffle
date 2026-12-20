#!/usr/bin/env python3
"""Direct entry point for running Cursor Shuffle from source.

``--version`` is answered without importing PySide6 at all, so version
checks (and packaging scripts) stay instant even without a display.
"""
import os
import sys
from pathlib import Path

if "--version" in sys.argv[1:] or "-v" in sys.argv[1:]:
    from cursor_shuffle import APP_NAME, APP_VERSION

    # Windowed (console=False) builds may have no writable stdout.
    try:
        print(f"{APP_NAME} {APP_VERSION}")
    except (AttributeError, OSError, ValueError):
        pass
    sys.exit(0)

try:
    # QtCore is enough to prove PySide6 is installed.  The GUI imports
    # QtWidgets later, so a machine without the X11/OpenGL system libraries can
    # still run the headless commands (--status, --set-triggers, --help, …)
    # instead of being told that PySide6 is missing.
    import PySide6.QtCore  # noqa: F401
except ImportError as import_error:
    root_dir = Path(__file__).resolve().parent
    if sys.platform == "win32":
        venv_python = root_dir / ".venv" / "Scripts" / "python.exe"
    else:
        venv_python = root_dir / ".venv" / "bin" / "python"

    if venv_python.is_file() and Path(sys.executable).resolve() != venv_python.resolve():
        os.execv(str(venv_python), [str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]])

    # Never try to execute a POSIX shell script on Windows.  run.sh is only a
    # convenience fallback on POSIX and must not hide the original Qt error.
    run_script = root_dir / "run.sh"
    if sys.platform != "win32" and run_script.is_file():
        os.execv("/bin/bash", ["/bin/bash", str(run_script), *sys.argv[1:]])
    sys.exit(f"Missing dependency: PySide6 ({import_error}). Install requirements.txt in the active Python environment.")

from cursor_shuffle.app import main

if __name__ == "__main__":
    main()
