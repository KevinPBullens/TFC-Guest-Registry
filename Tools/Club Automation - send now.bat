@echo off
title Club Automation - send now
cd /d "%~dp0.."
python Programs\ca_sender.py --once
echo.
pause
