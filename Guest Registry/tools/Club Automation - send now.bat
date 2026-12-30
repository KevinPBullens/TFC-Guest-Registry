@echo off
title Club Automation - send now
rem For testing while send_to_club_automation = no. Sends the waiting forms once.
net session >nul 2>&1
if %errorlevel%==0 goto admin
echo Asking for administrator permission...
powershell -NoProfile -Command "Start-Process -FilePath \"%~f0\" -Verb RunAs"
exit /b
:admin
cd /d "%~dp0.."
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (where py >nul 2>nul && set "PY=py")
if not defined PY set "PY=python"
%PY% "program\ca_sender.py" --once
echo.
pause
