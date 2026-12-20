@echo off
rem Double-click to open Vero on your phone too (free, private, via Tailscale).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-phone.ps1"
echo.
pause
