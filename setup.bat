@echo off
rem First-time setup: finds (or installs) Python 3.12, creates .venv and installs the packages.
rem Safe to run again; it skips whatever is already done.
setlocal
cd /d "%~dp0"
title Tarkov Hideout Helper setup

rem Python 3.12, .venv and requirements.txt: shared with other apps (appkit\setup_python.bat).
call "%~dp0appkit\setup_python.bat"
if errorlevel 1 exit /b 1
rem Drop the parts of Qt and OpenCV the app doesn't use (about 200 MB).
".venv\Scripts\python.exe" -I tools\slim.py
echo Setup done. Start it with run.bat.
if not "%~1"=="--quiet" pause
exit /b 0
