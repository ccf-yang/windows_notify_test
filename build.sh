#!/bin/bash
set -e
cd "$(dirname "$0")"

echo "[1/2] Checking PyInstaller..."
python3 -m PyInstaller --version >/dev/null 2>&1 || {
    echo "PyInstaller is missing. Installing it now..."
    pip install --break-system-packages pyinstaller
}

echo "[2/2] Building reminder.linux..."
python3 -m PyInstaller --noconfirm --clean --onefile --name reminder reminder.py

mkdir -p build
cp dist/reminder build/reminder.linux
cp config.json build/config.json

echo "Done. Artifacts: build/reminder.linux and build/config.json."
