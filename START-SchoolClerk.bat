@echo off
REM ============================================================
REM  SCHOOL CLERK PRO - one-click start (Windows)
REM  Double-click this file. The first run installs everything
REM  it needs; later runs start in a few seconds.
REM  Data (database, files, backups, keys) is kept in the "data"
REM  folder next to this file. Back up that folder.
REM ============================================================
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title SCHOOL CLERK PRO

set "VENV_PY=%~dp0backend\.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto run

REM ---- first run: find Python 3.12+ -------------------------------
set "PY="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul && set "PY=python"
)
if defined PY goto makevenv

echo.
echo   Python 3.12 or newer is needed and was not found.
echo   Python 3.12 કે નવું જોઈએ, જે મળ્યું નથી.
echo.
where winget >nul 2>nul
if errorlevel 1 goto nopython
choice /C YN /M "  Install Python now with winget? / હમણાં Python ઇન્સ્ટોલ કરવું છે"
if errorlevel 2 goto nopython
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
echo.
echo   Python installed. Close this window and double-click START-SchoolClerk.bat again.
echo   Python ઇન્સ્ટોલ થયું. આ વિન્ડો બંધ કરી START-SchoolClerk.bat ફરી ખોલો.
pause
exit /b 0

:nopython
echo   Download it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),
echo   then double-click START-SchoolClerk.bat again.
start "" https://www.python.org/downloads/
pause
exit /b 1

:makevenv
echo   Creating the application's Python environment (first run)...
echo   એપ્લિકેશનનું Python વાતાવરણ બને છે (પહેલી વાર)...
%PY% -m venv "%~dp0backend\.venv"
if errorlevel 1 (
  echo   Could not create the Python environment.
  pause
  exit /b 1
)

:run
REM ---- the web app needs Node.js only if it has not been built yet --
if exist "%~dp0frontend\out\index.html" goto start
where npm >nul 2>nul
if not errorlevel 1 goto start
echo.
echo   Node.js is needed once to build the web app and was not found.
echo   વેબ એપ બનાવવા એક વાર Node.js જોઈએ, જે મળ્યું નથી.
where winget >nul 2>nul
if errorlevel 1 goto nonode
choice /C YN /M "  Install Node.js LTS now with winget? / હમણાં Node.js ઇન્સ્ટોલ કરવું છે"
if errorlevel 2 goto nonode
winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements
echo.
echo   Node.js installed. Close this window and double-click START-SchoolClerk.bat again.
echo   Node.js ઇન્સ્ટોલ થયું. આ વિન્ડો બંધ કરી START-SchoolClerk.bat ફરી ખોલો.
pause
exit /b 0

:nonode
echo   Download the LTS version from https://nodejs.org , then start again.
start "" https://nodejs.org
pause
exit /b 1

:start
"%VENV_PY%" "%~dp0tools\launcher.py" %*
if errorlevel 1 (
  echo.
  echo   SCHOOL CLERK PRO stopped with an error. See the messages above.
  echo   ભૂલને કારણે બંધ થયું. ઉપરના સંદેશા જુઓ.
  pause
  exit /b 1
)
endlocal
