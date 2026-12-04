@echo off
setlocal
cd /d "%~dp0.."

if not exist "logs" mkdir "logs"

set "PYTHON_EXE=.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
    set "PYTHON_EXE=python"
)

if "%~1"=="" (
    "%PYTHON_EXE%" sync.py --once >> "logs\sync.log" 2>&1
) else (
    "%PYTHON_EXE%" sync.py %* >> "logs\sync.log" 2>&1
)

exit /b %ERRORLEVEL%
