@echo off
rem Double-click to turn Vero off. Your chats and settings are kept.
cd /d "%~dp0"
echo Turning Vero off...
docker compose stop
echo.
echo Vero is off. Your chats and settings are kept. Double-click "Start Vero" to turn it back on.
echo.
pause
