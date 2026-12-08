@echo off
rem Shared first-time setup (appkit): finds or installs Python 3.12/3.13, creates .venv in the app's
rem folder (the one above appkit\) and installs requirements.txt. Each app's setup.bat calls it:
rem     call "%~dp0appkit\setup_python.bat"
rem     if errorlevel 1 exit /b 1
rem and then does its own steps (trimming packages, downloading data). Safe to run again.
setlocal
cd /d "%~dp0.."

rem A .venv made with a too-old Python: start it over.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)" >nul 2>nul || (
        echo The .venv folder was made with an older Python; making it again with 3.12...
        rmdir /s /q ".venv"
    )
)
if exist ".venv\Scripts\python.exe" goto :packages

rem Python 3.12 or 3.13: the packages in requirements.txt (numpy, the Windows OCR packages)
rem don't exist for older versions.
echo Looking for Python 3.12 or 3.13...
set "PYEXE="
set "PYARG="
rem 1) The "py" launcher that comes with python.org installs.
for %%V in (3.12 3.13) do (
    if not defined PYEXE (
        py -%%V -c "import sys" >nul 2>nul && (set "PYEXE=py" & set "PYARG=-%%V")
    )
)
rem 2) The usual per-user install folders.
for %%V in (312 313) do (
    if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
)
rem 3) "python" on PATH (ignoring the Microsoft Store placeholder, which fails this check).
if not defined PYEXE (
    python -c "import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] <= (3, 13) else 1)" >nul 2>nul && set "PYEXE=python"
)

if defined PYEXE goto :venv

echo.
echo Python 3.12 is needed but wasn't found.
echo (An older Python you may have, like 3.10 or 3.11, is too old for the packages this uses.
echo  Installing 3.12 puts it NEXT TO the old one: nothing changes for anything else that uses it.)
choice /c YN /m "Install Python 3.12 now with winget (official python.org build, about 25 MB)"
if errorlevel 2 goto :nopython
winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PYEXE%" goto :nopython

:venv
echo.
echo Creating the Python environment (.venv)...
"%PYEXE%" %PYARG% -m venv .venv
if not exist ".venv\Scripts\python.exe" goto :venvfail

:packages
echo.
echo Installing packages (about 150 MB download the first time, a few minutes)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q --no-cache-dir --upgrade pip
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-cache-dir -r requirements.txt
if errorlevel 1 goto :pipfail
exit /b 0

:nopython
echo.
echo Python 3.12 is required. Get it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" in the installer), then run setup.bat again.
pause
exit /b 1

:venvfail
echo.
echo Could not create the .venv folder.
echo If this folder is inside Documents, Desktop or Pictures, Windows "Controlled folder
echo access" may be blocking Python. Move the folder somewhere like C:\Games and run setup.bat again.
pause
exit /b 1

:pipfail
echo.
echo Installing packages failed. Check your internet connection and run setup.bat again.
pause
exit /b 1
