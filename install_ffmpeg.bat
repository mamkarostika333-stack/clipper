@echo off
cd /d "%~dp0"
echo ============================================
echo  FFmpeg 7.1 installer (works with GTX 1050 Ti NVENC)
echo ============================================

if exist ffmpeg\bin\ffmpeg.exe (
    echo Found existing ffmpeg:
    ffmpeg\bin\ffmpeg.exe -version | findstr /C:"ffmpeg version"
    ffmpeg\bin\ffmpeg.exe -version 2>NUL | findstr /C:"ffmpeg version 7.1" >NUL
    if not errorlevel 1 (
        echo Already ffmpeg 7.1 - nothing to do.
        pause
        exit /b 0
    )
    echo This version is too NEW for GTX 1050 Ti NVENC. Replacing with 7.1...
    rd /s /q ffmpeg
)

echo Downloading ffmpeg 7.1 essentials (~88 MB)...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-essentials_build.zip' -OutFile 'ffmpeg.zip' -TimeoutSec 600; exit 0 }catch{ exit 1 }"
if errorlevel 1 (
    echo   direct failed, trying via proxy...
    powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-essentials_build.zip' -OutFile 'ffmpeg.zip' -TimeoutSec 600 -Proxy 'http://127.0.0.1:10809'; exit 0 }catch{ exit 1 }"
)
if not exist ffmpeg.zip (
    echo *** FAILED to download. Open in browser manually:
    echo https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-essentials_build.zip
    echo and unzip the bin folder contents into C:\projects\ffmpeg\bin
    pause
    exit /b 1
)

echo Extracting...
powershell -NoProfile -Command "Expand-Archive -Path 'ffmpeg.zip' -DestinationPath 'ffmpeg_tmp' -Force"
if exist ffmpeg_tmp\ffmpeg-7.1-essentials_build\bin\ffmpeg.exe (
    mkdir ffmpeg\bin 2>NUL
    copy /y ffmpeg_tmp\ffmpeg-7.1-essentials_build\bin\*.exe ffmpeg\bin\ >NUL
    rd /s /q ffmpeg_tmp
    del ffmpeg.zip
    echo.
    ffmpeg\bin\ffmpeg.exe -version | findstr /C:"ffmpeg version"
    echo.
    echo OK: ffmpeg 7.1 installed into ffmpeg\bin
    echo The clipper will use it automatically.
) else (
    echo *** FAILED to extract. Unzip ffmpeg.zip manually:
    echo copy files from ffmpeg-7.1-essentials_build\bin into C:\projects\ffmpeg\bin
)
pause
