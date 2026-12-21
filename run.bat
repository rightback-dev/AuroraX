@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -c "import customtkinter, mpv, PIL, platformdirs, yt_dlp" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --upgrade pip -q || exit /b 1
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -q || exit /b 1
)
".venv\Scripts\python.exe" -m aurorax %*
