#!/usr/bin/env bash
# Збирання для Linux: один виконуваний файл dist/diskid
# Потрібні: python3 (3.8+), python3-tk, python3-pip (або venv).
# Для ширшої сумісності збирайте на найстаршому дистрибутиві, який треба підтримати
# (файл, зібраний на Ubuntu 22.04, працює на Ubuntu 22.04+, Debian 12+, Mint 21+, Fedora 36+).
set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PYTHON:-python3}
"$PY" -c "import tkinter" || { echo "Встановіть python3-tk (apt) або python3-tkinter (dnf)"; exit 1; }
# Окреме віртуальне середовище для PyInstaller (системний pip у нових дистрибутивах заблоковано).
if [ ! -x build/.venv/bin/python ]; then
    "$PY" -m venv build/.venv || { echo "Встановіть python3-venv (apt)"; exit 1; }
fi
PY=build/.venv/bin/python
"$PY" -m pip install -q -r requirements-build.txt

"$PY" -m PyInstaller --noconfirm --clean --onefile --windowed --workpath build/.work \
    --name diskid diskid_app.py

echo "Готово: dist/diskid"
echo "Ярлик для меню: скопіюйте assets/diskid.desktop у ~/.local/share/applications/ і вкажіть шлях до файлу."
