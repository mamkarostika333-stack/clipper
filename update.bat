@echo off
cd /d "%~dp0"
echo ============================================
echo  Clipper updater
echo ============================================

echo Updating updater itself...
call :dl update.bat update.bat.new
if exist update.bat.new (
    fc /b update.bat update.bat.new >NUL 2>&1
    if errorlevel 1 (
        copy /y update.bat.new update.bat >NUL
        del update.bat.new
        echo   updater updated. Restarting with new version...
        call update.bat
        exit /b 0
    )
    del update.bat.new
    echo   updater already up to date.
)

for %%F in (clipper/highlights.py clipper/cutter.py clipper/pipeline.py clipper/downloader.py clipper/cli.py clipper/transcribe.py clipper/store.py clipper/library.py clipper/worker.py clipper/qc.py clipper/export.py clipper/gui.py run.bat manager.bat install_ffmpeg.bat) do (
    call :dl %%F
)

echo.
echo Verifying...
findstr /C:"find_banner" clipper\cutter.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cutter.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/cutter.py
) else (
    echo cutter.py: OK
)
findstr /C:"ProxyAPI" clipper\highlights.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: highlights.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/highlights.py
) else (
    echo highlights.py: OK
)
findstr /C:"sm13" clipper\cli.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cli.py is older than sm13, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/cli.py
) else (
    echo cli.py build sm13: OK
)
findstr /C:"SourceManagerApp" clipper\gui.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: gui.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/gui.py
) else (
    echo gui.py: OK
)
findstr /C:"resolve_video_id" clipper\worker.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: worker.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/worker.py
) else (
    echo worker.py: OK
)
findstr /C:"check_clip" clipper\qc.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: qc.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/qc.py
) else (
    echo qc.py: OK
)
findstr /C:"export_approved" clipper\export.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: export.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/export.py
) else (
    echo export.py: OK
)
echo.
echo Update finished.
pause
exit /b 0

:dl
rem %1 = relative path on github, %2 = optional local destination (default: same)
set "REL=%~1"
set "DEST=%~2"
if not defined DEST set "DEST=%REL%"
set /a N=0
:dl_try
set /a N+=1
if exist "%DEST%.part" del "%DEST%.part"
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/%REL%' -OutFile '%DEST%.part' -TimeoutSec 60; exit 0 }catch{ exit 1 }"
if errorlevel 1 (
    echo   direct failed, trying via proxy...
    powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/%REL%' -OutFile '%DEST%.part' -TimeoutSec 60 -Proxy 'http://127.0.0.1:10809'; exit 0 }catch{ exit 1 }"
)
if not exist "%DEST%.part" if %N% lss 3 (
    echo   retry %N%/3 for %REL% ...
    goto dl_try
)
if exist "%DEST%.part" (
    move /y "%DEST%.part" "%DEST%" >NUL
    echo   %DEST%: updated
) else (
    echo   *** FAILED: %REL% - download manually: https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/%REL%
)
goto :eof
