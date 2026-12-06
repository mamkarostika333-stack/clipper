@echo off
cd /d "%~dp0"
echo ============================================
echo  Clipper updater v4 (fresh-first + cache-bust)
echo ============================================
set "REPO=mamkarostika333-stack/clipper"
set "TAG=sm37d"
set "PROXY=127.0.0.1:10809"
set /a FAILS=0

echo Updating updater itself...
call :dl update.bat update.bat.new
if exist update.bat.new (
    findstr /C:"statically" update.bat.new >NUL 2>&1
    if errorlevel 1 (
        del update.bat.new 2>NUL
        echo   skipping stale updater copy from mirror.
        goto updater_done
    )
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
:updater_done

for %%F in (clipper/highlights.py clipper/cutter.py clipper/pipeline.py clipper/downloader.py clipper/cli.py clipper/transcribe.py clipper/store.py clipper/library.py clipper/worker.py clipper/qc.py clipper/export.py clipper/gui.py clipper/yt_upload.py clipper/tt_upload.py clipper/publish.py run.bat manager.bat install_ffmpeg.bat) do (
    call :dl %%F
)

echo.

rem keep yt-dlp fresh - YouTube changes its protection often (403 errors)
if exist .venv\Scripts\python.exe (
    echo Updating yt-dlp...
    .venv\Scripts\python.exe -m pip install -q -U yt-dlp
)
echo Verifying...
findstr /C:"find_banner" clipper\cutter.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cutter.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/cutter.py
) else (
    echo cutter.py: OK
)
findstr /C:"ProxyAPI" clipper\highlights.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: highlights.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/highlights.py
) else (
    echo highlights.py: OK
)
findstr /C:"sm37d" clipper\cli.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cli.py is older than sm37d, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/cli.py
) else (
    echo cli.py build sm37d: OK
)
findstr /C:"clip_capacity" clipper\gui.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: gui.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/gui.py
) else (
    echo gui.py: OK
)
findstr /C:"_extend_fragments" clipper\worker.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: worker.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/worker.py
) else (
    echo worker.py: OK
)
findstr /C:"check_clip" clipper\qc.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: qc.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/qc.py
) else (
    echo qc.py: OK
)
findstr /C:"export_approved" clipper\export.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: export.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/export.py
) else (
    echo export.py: OK
)
findstr /C:"resumable" clipper\yt_upload.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: yt_upload.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/yt_upload.py
) else (
    echo yt_upload.py: OK
)
findstr /C:"FILE_UPLOAD" clipper\tt_upload.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: tt_upload.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/tt_upload.py
) else (
    echo tt_upload.py: OK
)
findstr /C:"enqueue_approved" clipper\publish.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: publish.py MISSING, download it manually via browser:
    echo https://raw.githubusercontent.com/%REPO%/main/clipper/publish.py
) else (
    echo publish.py: OK
)
findstr /C:"jsdelivr" update.bat >NUL 2>&1
if errorlevel 1 (
    echo WARNING: update.bat itself is OLD - see bootstrap instructions
) else (
    echo update.bat v3: OK
)

echo.
if %FAILS% GTR 0 (
    echo %FAILS% file(s) FAILED to download.
    echo Turn ON v2rayN proxy and run update.bat again.
) else (
    echo All files updated successfully.
)
echo Update finished.
pause
exit /b 0

:dl
rem %1 = relative path on github (forward slashes), %2 = optional local destination
set "REL=%~1"
set "DEST=%~2"
if not defined DEST set "DEST=%REL%"
set "DEST=%DEST:/=\%"
set /a N=0
:dl_try
set /a N+=1
if exist "%DEST%.part" del "%DEST%.part" >NUL 2>&1
rem method 1: curl direct from github raw (cache-busted)
curl.exe -fsSL --max-time 60 -o "%DEST%.part" "https://raw.githubusercontent.com/%REPO%/main/%REL%?v=%TAG%" 2>NUL
if not errorlevel 1 goto dl_have
rem method 2: GitHub API (no CDN cache - always the latest version)
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ $j=Invoke-RestMethod -Uri 'https://api.github.com/repos/%REPO%/contents/%REL%'; [IO.File]::WriteAllBytes('%DEST%.part',[Convert]::FromBase64String($j.content)); exit 0 }catch{ exit 1 }" 2>NUL
if not errorlevel 1 goto dl_have
rem method 3: powershell direct (raw, cache-busted)
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/%REPO%/main/%REL%?v=%TAG%' -OutFile '%DEST%.part' -TimeoutSec 60; exit 0 }catch{ exit 1 }" 2>NUL
if not errorlevel 1 goto dl_have
rem method 4: curl from jsDelivr CDN mirror (may lag behind by some hours)
curl.exe -fsSL --max-time 60 -o "%DEST%.part" "https://cdn.jsdelivr.net/gh/%REPO%@main/%REL%?v=%TAG%" 2>NUL
if not errorlevel 1 goto dl_have
rem method 5: curl from statically.io CDN mirror (may lag behind)
curl.exe -fsSL --max-time 60 -o "%DEST%.part" "https://cdn.statically.io/gh/%REPO%/main/%REL%?v=%TAG%" 2>NUL
if not errorlevel 1 goto dl_have
rem method 6: curl via local proxy
curl.exe -fsSL --max-time 60 --proxy "http://%PROXY%" -o "%DEST%.part" "https://raw.githubusercontent.com/%REPO%/main/%REL%?v=%TAG%" 2>NUL
if not errorlevel 1 goto dl_have
rem method 7: powershell via local proxy
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/%REPO%/main/%REL%?v=%TAG%' -OutFile '%DEST%.part' -TimeoutSec 60 -Proxy 'http://%PROXY%'; exit 0 }catch{ exit 1 }" 2>NUL
if not errorlevel 1 goto dl_have
if %N% lss 2 (
    echo   all methods failed, retry %N%/2 for %REL% ...
    goto dl_try
)
:dl_fail
set /a FAILS+=1
echo   *** FAILED: %REL%
echo       download manually: https://raw.githubusercontent.com/%REPO%/main/%REL%
goto :eof
:dl_have
set "PSIZE="
if exist "%DEST%.part" for %%A in ("%DEST%.part") do set "PSIZE=%%~zA"
if not defined PSIZE set "PSIZE=0"
if %PSIZE% LSS 50 (
    del "%DEST%.part" >NUL 2>&1
    if %N% lss 2 (
        echo   bad download, retry for %REL% ...
        goto dl_try
    )
    goto dl_fail
)
move /y "%DEST%.part" "%DEST%" >NUL
echo   %DEST%: updated
goto :eof
