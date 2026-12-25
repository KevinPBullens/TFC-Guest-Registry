@echo off
title Allow guest kiosk through Windows Firewall
net session >/dev/null 2>&1
if errorlevel 1 (
  echo Right-click this file and choose "Run as administrator".
  pause
  exit /b 1
)
netsh advfirewall firewall delete rule name="TFC Guest Kiosk" >/dev/null 2>&1
netsh advfirewall firewall add rule name="TFC Guest Kiosk" dir=in action=allow protocol=TCP localport=8090 profile=private,domain
echo.
echo Done. iPads on your network can now reach port 8090 on this PC.
pause
