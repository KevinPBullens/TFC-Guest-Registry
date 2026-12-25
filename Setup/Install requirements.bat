@echo off
title Install guest kiosk requirements
cd /d "%~dp0"
python -m pip install --upgrade fpdf2
echo.
echo Done. You can close this window.
pause
