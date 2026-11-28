@echo off
rem First-time setup: finds Python 3.12/3.13, creates .venv and installs the packages.
rem Safe to run again; it skips whatever is already done.
setlocal
cd /d "%~dp0"
title Tarkov Hideout Helper setup

if exist ".venv\Scripts\python.exe" goto :packages

set "PYEXE="
set "PYARG="
for %%V in (3.12 3.13) do (
    if not defined PYEXE (
        py -%%V -c "import sys" >nul 2>nul && (set "PYEXE=py" & set "PYARG=-%%V")
    )
)
for %%V in (312 313) do (
    if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
)
if not defined PYEXE (
    python -c "import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] <= (3, 13) else 1)" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
    echo Python 3.12 is needed. Get it from https://www.python.org/downloads/ and run setup.bat again.
    pause
    exit /b 1
)

echo Creating the Python environment (.venv)...
"%PYEXE%" %PYARG% -m venv .venv
if not exist ".venv\Scripts\python.exe" (
    echo Could not create .venv.
    pause
    exit /b 1
)

:packages
echo Installing packages (about 150 MB download, about 230 MB on disk)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-cache-dir -q -r requirements.txt
if errorlevel 1 (
    echo Installing packages failed. Check your internet connection and run setup.bat again.
    pause
    exit /b 1
)
rem Drop the parts of Qt and OpenCV the app doesn't use (about 200 MB).
".venv\Scripts\python.exe" -I tools\slim.py
echo Setup done. Start it with run.bat.
if not "%~1"=="--quiet" pause
exit /b 0
