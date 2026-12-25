@echo off
title Club Automation - preview
cd /d "%~dp0.."
python Programs\ca_sender.py --dry-run
echo.
pause
