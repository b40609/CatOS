@echo off
rem CatOS: set up on first run, then open http://127.0.0.1:8770/
rem Port 8770 taken by another program: .\start.bat -Port 8771
setlocal
rem When started from a PowerShell 7 terminal, the inherited PSModulePath makes Windows
rem PowerShell load incompatible modules (built-in cmdlets go missing). Clear it here.
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
set "EC=%ERRORLEVEL%"
if not "%EC%"=="0" pause
exit /b %EC%
