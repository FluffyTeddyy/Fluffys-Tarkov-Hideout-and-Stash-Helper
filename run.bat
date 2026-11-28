@echo off
rem Starts Tarkov Hideout Helper (sets itself up on the first run).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo First run: setting things up...
    call setup.bat --quiet
    if errorlevel 1 exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m hideouthelper %*
