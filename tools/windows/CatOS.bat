@echo off
setlocal DisableDelayedExpansion
title CatOS
"%~dp0runtime\python.exe" -I -B -X utf8 "%~dp0app\launch.py" %*
if errorlevel 1 (
  echo CatOS could not start. Extract the entire ZIP before running CatOS.bat.
  pause
  exit /b 1
)
