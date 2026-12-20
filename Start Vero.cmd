@echo off
rem Double-click to start Vero. It opens in your browser when it is ready.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-vero.ps1"
echo.
pause
