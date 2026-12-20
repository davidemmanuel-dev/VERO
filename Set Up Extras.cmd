@echo off
rem Double-click to turn on Vero's extras: voice, web search, local AI, Telegram, Google.
rem It asks about each one, saves your answers in .env, then restarts Vero.
cd /d "%~dp0"
set VERO_EXTRAS_RESTARTS=1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-extras.ps1"
if errorlevel 1 goto done
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-vero.ps1"
:done
echo.
pause
