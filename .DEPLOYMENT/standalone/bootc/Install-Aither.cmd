@echo off
REM Install awnix on this Windows PC -- double-click me.
REM Runs Windows Goodbye (https://a30.run/goodbye -> Aitherium/windowsgoodbye),
REM which downloads the SHA-256-verified CentOS Stream 9 awnix rootfs and imports
REM it as a WSL2 distro named awnix with no Docker, no reboot, and no admin needed.
REM Unsigned on purpose: Windows may say "Windows protected your PC"; click
REM "More info", then "Run anyway". If WSL2 is not turned on yet, run
REM `wsl --install --no-distribution` once in an admin PowerShell and restart
REM (or use install-aither-windows.ps1 beside this file for guided reboot-resuming setup).
title Installing Aither (awnix)
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; irm https://a30.run/goodbye | iex"
if errorlevel 1 pause
