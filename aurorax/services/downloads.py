"""Download YouTube videos into a local folder through yt-dlp.

Pure process/filesystem code (no Tk, no mpv). Called from ``TaskRunner`` so a
slow download never blocks the UI thread.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from aurorax.services.ytdlp import YtDlpError, normalize_youtube_quality, ytdlp_executable

log = logging.getLogger(__name__)

# YouTube usually serves DASH video-only + audio-only streams, so request the
# best H.264/AAC pair at each cap and let yt-dlp merge them into one MP4; the
# trailing ``/best[height<=N]`` fallback still works when ffmpeg is absent.
_FORMAT_BY_QUALITY = {
    "360p": "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=360]+bestaudio/best[height<=360]/best",
    "480p": "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=480]+bestaudio/best[height<=480]/best",
    "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]/best",
    "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
    "best": "bestvideo+bestaudio/best",
}
_FILENAME_TEMPLATE = "%(title).150B [%(id)s].%(ext)s"
_PROGRESS_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")
_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
_NICE = None if os.name == "nt" else shutil.which("nice")
_TIMEOUT_S = 900


def download_format(quality: str) -> str:
    return _FORMAT_BY_QUALITY[normalize_youtube_quality(quality)]


def build_download_command(url: str, folder: str | Path, quality: str) -> list[str]:
    """Build the yt-dlp command; raises ``YtDlpError`` if yt-dlp is missing."""
    executable = ytdlp_executable()
    if not executable:
        raise YtDlpError(
            "yt-dlp was not found — install it with: pip install -r requirements.txt"
        )
    parts = executable.split() if isinstance(executable, str) else list(executable)
    target = Path(folder).expanduser() / _FILENAME_TEMPLATE
    return [
        *parts,
        "--no-playlist",
        "--newline",
        "--no-warnings",
        "--no-progress",
        "--print", "after_move:filepath",
        "--merge-output-format", "mp4",
        "-f", download_format(quality),
        "-o", str(target),
        url,
    ]


def download_youtube(
    url: str,
    folder: str | Path,
    quality: str = "ask",
    *,
    on_progress: Callable[[float], None] | None = None,
    spawner: Callable[[list[str]], subprocess.Popen] | None = None,
) -> Path:
    """Download ``url`` into ``folder`` and return the saved file's path.

    ``on_progress`` receives a percentage (0–100) as yt-dlp reports it.
    ``spawner`` allows unit tests to inject a fake process without network I/O.
    """
    target_dir = Path(folder).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    command = build_download_command(url, target_dir, quality)
    if _NICE and spawner is None:
        command = [_NICE, "-n", "10", *command]
    before = {path.name for path in target_dir.iterdir() if path.is_file()}

    lines: list[str] = []
    last_progress = -5.0
    try:
        process = (spawner or (lambda cmd: subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=_CREATIONFLAGS,
        )))(command)
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.strip()
            if not line:
                continue
            lines.append(line)
            match = _PROGRESS_RE.search(line)
            if match and on_progress is not None:
                percent = float(match.group(1))
                if percent - last_progress >= 5 or percent >= 100:
                    last_progress = percent
                    on_progress(percent)
        code = process.wait(timeout=_TIMEOUT_S)
    except FileNotFoundError as exc:
        raise YtDlpError("yt-dlp was not found on this system.") from exc
    except subprocess.TimeoutExpired as exc:
        raise YtDlpError("Timed out waiting for yt-dlp.") from exc
    except OSError as exc:
        raise YtDlpError(f"Could not run yt-dlp: {exc}") from exc

    if code != 0:
        error = next((line for line in reversed(lines) if "ERROR:" in line), "")
        if error:
            raise YtDlpError(error.split("ERROR:", 1)[-1].strip())
        tail = " | ".join(lines[-3:]) if lines else "no output"
        raise YtDlpError(f"Download failed: {tail}")

    # yt-dlp prints the final absolute path thanks to --print after_move:filepath.
    for line in reversed(lines):
        candidate = Path(line.strip().strip('"'))
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    # Fallback: newest new file in the folder (or a matching previously downloaded one).
    new_files = [
        path for path in target_dir.iterdir()
        if path.is_file() and path.name not in before
    ]
    if new_files:
        return max(new_files, key=lambda path: path.stat().st_mtime)
    raise YtDlpError("yt-dlp finished without producing a file.")
