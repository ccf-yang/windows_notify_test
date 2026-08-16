@echo off
setlocal
cd /d "%~dp0"

echo [1/3] Checking Python...
where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python was not found in PATH.
    exit /b 1
)

echo [2/3] Checking PyInstaller...
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo PyInstaller is missing. Installing it now...
    pip install pyinstaller
    if errorlevel 1 (
        echo ERROR: Failed to install PyInstaller.
        exit /b 1
    )
)

echo [3/3] Building reminder.exe...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name reminder reminder.py
if errorlevel 1 (
    echo ERROR: Build failed.
    exit /b 1
)

if not exist build mkdir build
copy /y dist\reminder.exe build\reminder.exe >nul
copy /y config.json build\config.json >nul

echo Done. Artifacts: build\reminder.exe and build\config.json.
echo Usage: double-click build\reminder.exe to run in background; run stop.bat to stop it.
endlocal
exit /b 0
