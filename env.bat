@echo off
cd /d "%~dp0"

if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
if exist ffmpeg\bin\ffmpeg.exe set PATH=%CD%\ffmpeg\bin;%PATH%

set PATH=%CD%\.venv\Lib\site-packages\nvidia\cublas\bin;%PATH%
set PATH=%CD%\.venv\Lib\site-packages\nvidia\cudnn\bin;%PATH%
set WHISPER_DEVICE=cuda
set PYTHONUTF8=1
set HTTP_PROXY=http://127.0.0.1:10809
set HTTPS_PROXY=http://127.0.0.1:10809
set ALL_PROXY=
set NO_PROXY=

echo Environment ready: (.venv) + CUDA + proxy + UTF-8
echo Now you can run: python -m clipper "video.mp4" -o output --language ru
