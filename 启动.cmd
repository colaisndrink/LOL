@echo off
setlocal
title LoL LCU Desktop
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
if errorlevel 1 (
    echo.
    echo Startup failed. Please send the error above for troubleshooting.
    pause
)
endlocal
