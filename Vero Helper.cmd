@echo off
rem Double-click to pair this PC with Vero (Vero Helper). Run it again to pair again.
rem It asks for Vero's address and a pairing code from Vero: Settings, Devices, Pair a PC.
cd /d "%~dp0"
powershell -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0scripts\vero-helper.ps1"
echo.
pause
