#!/usr/bin/env bash
set -e

cd "$(dirname "$(readlink -f "$0")")"

# 1. Already have .venv with PySide6 -> launch app immediately
if [ -x ".venv/bin/python" ] && .venv/bin/python -c "import PySide6.QtWidgets" >/dev/null 2>&1; then
    exec .venv/bin/python main.py "$@"
fi

# 2. Machine already has PySide6 in current env -> run directly, no need to create .venv
if python3 -c "import PySide6.QtWidgets" >/dev/null 2>&1; then
    exec python3 main.py "$@"
fi

# 3. Create a virtual environment only when one does not already exist. If an
# existing environment cannot load Qt, reinstalling it on every launch cannot
# fix missing system libraries (for example libGL.so.1) and can recurse through
# main.py's fallback. Fail clearly instead of repeatedly rebuilding the venv.
if [ -e ".venv/bin/python" ]; then
    echo "PySide6 in .venv could not be loaded; checking the underlying error:" >&2
    .venv/bin/python -c "import PySide6.QtWidgets" >&2 || true
    echo "Install the missing Python package or system library, then try again." >&2
    exit 1
fi

# python3 is too old on some distributions (3.9 on Enterprise Linux 9) that can
# install a newer interpreter next to it, so look for a versioned one too.
PYTHON=""
for candidate in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "Cursor Shuffle needs Python 3.10 or newer; python3 is $(python3 -V 2>&1)." >&2
    exit 1
fi

echo "Creating virtual environment and installing dependencies..."
# A half-built environment (no python3-venv, no network) would block every later
# launch, so remove what this run created if it does not finish.
if [ ! -e ".venv" ]; then
    trap 'rm -rf .venv' EXIT
fi
"$PYTHON" -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
trap - EXIT

exec .venv/bin/python main.py "$@"
