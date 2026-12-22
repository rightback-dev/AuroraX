@echo off
setlocal
cd /d "%~dp0"

if not exist "libs\" mkdir "libs"
set "PATH=%~dp0libs;%PATH%"

if not exist "libs\libmpv-2.dll" (
    echo [ERROR] Missing libs\libmpv-2.dll
    echo Download the latest mpv-dev-x86_64-*.7z from:
    echo   https://github.com
    echo Extract libmpv-2.dll into the "libs" folder and run this script again.
    pause
    exit /b 1
)

where yt-dlp.exe >nul 2>&1
if errorlevel 1 (
    echo [WARNING] yt-dlp.exe not found in libs\ or PATH. YouTube playback will not work.
    echo Download yt-dlp.exe from https://github.com
    echo and place it inside the "libs" folder.
    echo.
)

if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -c "import customtkinter, mpv, PIL, platformdirs, yt_dlp" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --upgrade pip -q || exit /b 1
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -q || exit /b 1
)
".venv\Scripts\python.exe" -m aurorax %*
