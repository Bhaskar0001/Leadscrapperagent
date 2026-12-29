@echo off
title Lead Engine V3 - First-Time Setup (Other Laptop)
cd /d "%~dp0"
echo.
echo ================================================================
echo   Lead Engine V3 - One-Click Setup for New Laptop
echo ================================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo Python is not installed yet. Please install Python 3.11+ from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment (.venv)...
    python -m venv .venv
) else (
    echo [1/3] Virtual environment already exists.
)

echo [2/3] Installing free open-source dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\pip.exe" install -r requirements.txt

echo [3/3] Installing Playwright Chromium browser (for JS-rendered websites)...
".venv\Scripts\python.exe" -m playwright install chromium

echo.
echo ================================================================
echo   SETUP COMPLETE! Double-click start.bat to launch dashboard.
echo   All saved leads, exports, backups & skills are already here!
echo ================================================================
echo.
pause
