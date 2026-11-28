@echo off
cd /d C:\projects

call .venv\Scripts\activate.bat
if exist C:\projects\ffmpeg\bin\ffmpeg.exe set PATH=C:\projects\ffmpeg\bin;%PATH%

set PYTHONUTF8=1
set HTTP_PROXY=http://127.0.0.1:10809
set HTTPS_PROXY=http://127.0.0.1:10809
set ALL_PROXY=
set NO_PROXY=

echo ============================================
echo  Clipper: video -^> vertical clips
echo ============================================
set "VIDEO="
set /p VIDEO="Video path (drag and drop the file here, then press Enter): "
if "%VIDEO%"=="" goto :novideo
set "VIDEO=%VIDEO:"=%"

python -m clipper "%VIDEO%" -o output --language ru
echo.
echo Done. Clips are in C:\projects\output
pause
exit /b

:novideo
echo No video path given.
pause
