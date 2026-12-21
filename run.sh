#!/usr/bin/env bash
# Launch AuroraX from wherever this script lives (no hardcoded paths).
set -e
cd "$(dirname "$0")"

VENV_PY=".venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
    python3 -m venv .venv
fi
# Also repair an existing but incomplete venv (e.g. left over from an interrupted setup).
if ! "$VENV_PY" -c "import customtkinter, mpv, PIL, platformdirs, yt_dlp" >/dev/null 2>&1; then
    "$VENV_PY" -m pip install --upgrade pip -q
    "$VENV_PY" -m pip install -r requirements.txt -q
fi
exec "$VENV_PY" -m aurorax "$@"
