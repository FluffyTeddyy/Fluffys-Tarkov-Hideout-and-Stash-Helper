@echo off
rem Starts Tarkov Hideout Helper (sets itself up on the first run).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo First run: setting things up...
    call "%~dp0setup.bat" --quiet
    if errorlevel 1 exit /b 1
)
rem A newer version on GitHub? Installs it first (about a second; skipped when offline).
".venv\Scripts\python.exe" -m tools.self_update
start "" ".venv\Scripts\pythonw.exe" -m hideouthelper %*
