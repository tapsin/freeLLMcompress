@echo off
setlocal
cd /d "%~dp0.."
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3 is required. Install it from https://python.org and try again.
  pause
  exit /b 1
)
python scripts\api_share_tui.py %*
if errorlevel 1 pause
