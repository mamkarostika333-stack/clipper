@echo off
cd /d "%~dp0"
echo ============================================
echo  Clipper updater
echo ============================================

echo Updating updater itself...
powershell -Command "Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/update.bat' -OutFile 'update.bat.new'"
if errorlevel 1 (
    echo   failed, trying via proxy...
    powershell -Command "Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/update.bat' -OutFile 'update.bat.new' -Proxy 'http://127.0.0.1:10809'"
)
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
) else (
    echo   updater update failed, continuing with current version.
)

for %%F in (clipper/highlights.py clipper/cutter.py clipper/pipeline.py clipper/downloader.py clipper/cli.py clipper/transcribe.py clipper/store.py clipper/library.py clipper/worker.py clipper/qc.py clipper/export.py clipper/gui.py run.bat manager.bat) do (
    echo Updating %%F ...
    powershell -Command "Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/%%F' -OutFile '%%F'"
    if errorlevel 1 (
        echo   failed, trying without proxy...
        powershell -Command "Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/%%F' -OutFile '%%F' -Proxy 'http://127.0.0.1:10809'"
    )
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
findstr /C:"cache-guard" clipper\cli.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cli.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/cli.py
) else (
    echo cli.py cache-guard: OK
)
findstr /C:"sm4" clipper\cli.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: cli.py is older than sm4, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/cli.py
) else (
    echo cli.py build sm4: OK
)
findstr /C:"SourceManagerApp" clipper\gui.py >NUL 2>&1
if errorlevel 1 (
    echo WARNING: gui.py looks OLD, download it manually via browser:
    echo https://raw.githubusercontent.com/mamkarostika333-stack/clipper/main/clipper/gui.py
) else (
    echo gui.py: OK
)
findstr /C:"generate_clips" clipper\worker.py >NUL 2>&1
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
