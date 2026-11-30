@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
    echo ERROR: .venv not found. Run run.bat setup first.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
set PYTHONUTF8=1
python -m clipper --gui
if errorlevel 1 pause
