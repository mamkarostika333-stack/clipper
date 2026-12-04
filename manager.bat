@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
    echo ERROR: .venv not found. Run run.bat setup first.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
set PYTHONUTF8=1
rem CUDA DLLs for faster-whisper (same as run.bat)
set PATH=%CD%\ffmpeg\bin;%PATH%
set PATH=%CD%\.venv\Lib\site-packages\nvidia\cublas\bin;%PATH%
set PATH=%CD%\.venv\Lib\site-packages\nvidia\cudnn\bin;%PATH%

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


rem ---------- auto-update: refresh update.bat, run it only if changed ----------
set "UPDATED=0"
powershell -Command "try { Invoke-WebRequest ('https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/update.bat?r='+(Get-Random)) -OutFile update.bat.new -TimeoutSec 20 } catch {}" >NUL 2>&1
if not exist update.bat.new powershell -Command "try { Invoke-WebRequest ('https://cdn.jsdelivr.net/gh/mamkarostika333-stack/clipper@main/update.bat?r='+(Get-Random)) -OutFile update.bat.new -TimeoutSec 20 } catch {}" >NUL 2>&1
if exist update.bat.new (
    fc /b update.bat update.bat.new >NUL 2>&1
    if errorlevel 1 (
        copy /y update.bat.new update.bat >NUL
        del update.bat.new
        set UPDATED=1
    ) else (
        del update.bat.new
    )
)
if "%UPDATED%"=="1" (
    echo New version found - updating, please wait...
    call update.bat
)
python -m clipper --gui
if errorlevel 1 pause
