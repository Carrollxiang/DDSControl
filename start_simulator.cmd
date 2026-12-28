@echo off
setlocal
rem Double-click to start; extra arguments are forwarded to PowerShell.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_simulator.ps1" %*
set "SIMULATOR_EXIT=%ERRORLEVEL%"
echo.
echo Simulator exited with code %SIMULATOR_EXIT%. Press any key to close.
pause >nul
exit /b %SIMULATOR_EXIT%
