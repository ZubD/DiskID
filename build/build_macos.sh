#!/usr/bin/env bash
# Збирання для macOS: dist/DiskID.app і архів dist/DiskID-macos-<архітектура>.zip
# Потрібен Python 3.10+ з python.org (містить Tcl/Tk). Python з Homebrew: brew install python-tk
# Збирайте на Mac з тією архітектурою, для якої потрібна програма (Apple Silicon або Intel).
set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PYTHON:-python3}
"$PY" -c "import tkinter" || { echo "У цьому Python немає Tkinter"; exit 1; }
if [ ! -x build/.venv/bin/python ]; then
    "$PY" -m venv build/.venv
fi
PY=build/.venv/bin/python
"$PY" -m pip install -q -r requirements-build.txt

"$PY" -m PyInstaller --noconfirm --clean --windowed --workpath build/.work \
    --name DiskID --icon assets/icon.icns \
    --osx-bundle-identifier ua.diskid.app diskid_app.py

ARCH=$(uname -m)
(cd dist && rm -f "DiskID-macos-$ARCH.zip" && ditto -c -k --keepParent DiskID.app "DiskID-macos-$ARCH.zip")
echo "Готово: dist/DiskID.app та dist/DiskID-macos-$ARCH.zip"
