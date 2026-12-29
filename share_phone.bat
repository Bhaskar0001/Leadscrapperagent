@echo off
title Lead Engine - Free Phone Access (Cloudflare Tunnel)
cd /d "%~dp0"
echo.
echo ================================================================
echo   Lead Engine - Free HTTPS Phone Access via Cloudflare Tunnel
echo ================================================================
echo.
echo Make sure start.bat is running on http://127.0.0.1:8765 first!
echo Recommended: set a UI Password in Dashboard -> Settings before sharing.
echo.
where cloudflared >nul 2>nul
if %errorlevel% neq 0 (
    echo cloudflared is not installed yet.
    echo Install free with: winget install Cloudflare.cloudflared
    echo Or download from: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
    echo.
    pause
    exit /b 1
)
echo Starting temporary free HTTPS tunnel (no account needed)...
cloudflared tunnel --url http://127.0.0.1:8765
pause
