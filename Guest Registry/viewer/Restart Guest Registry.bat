@echo off
title Restart the guest registry
rem Stops the guest registry, waits a moment, and starts it again. Use this if the guest registry acts up,
rem or after IT changes settings.ini.
echo Stopping the guest registry...
schtasks /end /tn "TFC Guest Registry" >nul 2>&1
timeout /t 3 /nobreak >nul
echo Starting the guest registry...
schtasks /run /tn "TFC Guest Registry" >nul 2>&1
if errorlevel 1 (
  echo Could not start the guest registry. The "TFC Guest Registry" task is missing or blocked. Ask IT.
  pause
  exit /b 1
)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (where py >nul 2>nul && set "PY=py")
if not defined PY set "PY=python"
title Guest registry - live log (closing this window does not stop the guest registry)
%PY% "%~dp0viewer.py"
pause
