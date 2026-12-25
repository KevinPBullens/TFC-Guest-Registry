@echo off
title TFC Guest Kiosk
cd /d "%~dp0"
python Programs\guest_kiosk.py
echo.
echo The kiosk has stopped.
pause
