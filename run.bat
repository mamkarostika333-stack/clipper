@echo off
cd /d "%~dp0"
echo Current folder: %CD%

if not exist .venv\Scripts\activate.bat (
    echo ERROR: .venv not found in this folder.
    echo Put run.bat into C:\projects and run the setup steps first.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
if exist ffmpeg\bin\ffmpeg.exe set PATH=%CD%\ffmpeg\bin;%PATH%

set PYTHONUTF8=1
set HTTP_PROXY=http://127.0.0.1:10809
set HTTPS_PROXY=http://127.0.0.1:10809
set ALL_PROXY=
set NO_PROXY=

echo Checking proxy 127.0.0.1:10809 ...
if exist ffmpeg\bin\curl.exe (set CURL=ffmpeg\bin\curl.exe) else (set CURL=curl)
%CURL% -x http://127.0.0.1:10809 -sS -m 6 -o NUL https://api.groq.com/openai/v1/models 2>NUL
if errorlevel 1 (
    echo Proxy is down - working WITHOUT proxy, direct connection.
    set HTTP_PROXY=
    set HTTPS_PROXY=
) else (
    echo Proxy is up.
)

set PATH=%CD%\.venv\Lib\site-packages\nvidia\cublas\bin;%PATH%
set PATH=%CD%\.venv\Lib\site-packages\nvidia\cudnn\bin;%PATH%
set WHISPER_DEVICE=cuda

echo ============================================
echo  Clipper: video -^> vertical clips
echo ============================================

set "VIDEO=%~1"
if not defined VIDEO set /p VIDEO="Video path OR video URL (drag file / paste link, then Enter): "
if not defined VIDEO (
    echo No video path given.
    pause
    exit /b 1
)
set "VIDEO=%VIDEO:"=%"

python -m clipper "%VIDEO%" -o output --language ru
echo.
echo Done. Clips are in %CD%\output
pause
