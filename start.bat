@echo off
title Lead Engine - 4-Agent Dashboard
cd /d "%~dp0"
echo.
echo =======================================================
echo   Lead Engine - 4-Agent Dashboard (UP UK HP HR PB)
echo =======================================================
echo.

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/overview' -UseBasicParsing -TimeoutSec 2; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
    echo Server is already running at http://127.0.0.1:8765
    start "" http://127.0.0.1:8765
    exit /b 0
)

echo Starting local server on http://127.0.0.1:8765 ...
start "" /min powershell -NoProfile -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8765'"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
pause
