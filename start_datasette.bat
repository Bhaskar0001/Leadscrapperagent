@echo off
title Lead Engine V4 - Read-Only Datasette Browser
cd /d "%~dp0"
echo Starting read-only Datasette browser for data\leads.db on http://127.0.0.1:8766 ...
start "" /min powershell -NoProfile -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8766'"
".venv\Scripts\python.exe" -m datasette serve "data\leads.db" --host 127.0.0.1 --port 8766 --immutable "data\leads.db"
pause
