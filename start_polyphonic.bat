@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 polyphonic_local.py
) else (
  python polyphonic_local.py
)
if errorlevel 1 (
  echo.
  echo Proxena Pulse could not start. Install Python 3.10 or newer from python.org.
  pause
)
