@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
    echo ERROR: .venv not found. Run run.bat setup first.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
set PYTHONUTF8=1

echo Checking proxy 127.0.0.1:10809 ...
if exist ffmpeg\bin\curl.exe (set CURL=ffmpeg\bin\curl.exe) else (set CURL=curl)
%CURL% -x http://127.0.0.1:10809 -sS -m 6 -o NUL https://www.youtube.com 2>NUL
if errorlevel 1 (
    echo Proxy is down - working WITHOUT proxy.
    echo NOTE: video links from YouTube will NOT work without VPN! Enable v2rayN.
    set HTTP_PROXY=
    set HTTPS_PROXY=
) else (
    echo Proxy is up.
    set HTTP_PROXY=http://127.0.0.1:10809
    set HTTPS_PROXY=http://127.0.0.1:10809
)

python -m clipper --gui
if errorlevel 1 pause
