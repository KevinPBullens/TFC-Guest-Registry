@echo off
title Guest registry - live log (closing this window does not stop the guest registry)
rem Starts the guest registry (the "TFC Guest Registry" task, which runs as SYSTEM), then shows its live log.
rem If the guest registry is already running, it only opens the log.
schtasks /run /tn "TFC Guest Registry" >nul 2>&1
if errorlevel 1 (
  echo Could not start the guest registry. The "TFC Guest Registry" task is missing or blocked. Ask IT.
  echo.
)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (where py >nul 2>nul && set "PY=py")
if not defined PY set "PY=python"
%PY% "%~dp0viewer.py"
pause
