@echo off
setlocal
set "PORT=48888"
set "EXE=reminder"

echo Sending stop signal on port %PORT%...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $c = New-Object System.Net.Sockets.TcpClient; $c.Connect('127.0.0.1', %PORT%); $c.Close(); exit 0 } catch { exit 1 }"
if errorlevel 1 (
    echo No running reminder instance found on port %PORT%.
    exit /b 0
)

echo Waiting for graceful exit...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$deadline=(Get-Date).AddSeconds(3); while ((Get-Process -Name %EXE% -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }; if (Get-Process -Name %EXE% -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
    echo Process still running after 3 seconds, forcing termination...
    taskkill /F /IM %EXE%.exe >nul 2>&1
    echo Forced termination done.
)

echo Reminder stopped.
exit /b 0
