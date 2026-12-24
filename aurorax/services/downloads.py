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
import urllib.request
from pathlib import Path
from typing import Callable

from aurorax.services.ytdlp import YtDlpError, normalize_youtube_quality, ytdlp_executable

log = logging.getLogger(__name__)

_DOWNLOAD_KINDS = ("video", "video_only", "audio_only")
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
_THUMB_TIMEOUT_S = 4


def video_id_from_uri(uri: str) -> str:
    """Extract the 11-character YouTube video id from common link forms."""
    from aurorax.core.metadata import resume_key

    key = resume_key(uri)
    return key.split(":", 1)[1] if key.startswith("youtube:") else ""


def fetch_thumbnail(uri: str) -> bytes | None:
    """Fetch a small YouTube thumbnail (best-effort, short timeout)."""
    video_id = video_id_from_uri(uri)
    if not video_id:
        return None
    url = f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "AuroraX-Player/1.1"},
        )
        with urllib.request.urlopen(request, timeout=_THUMB_TIMEOUT_S) as response:
            return response.read(512_000)
    except Exception as exc:  # noqa: BLE001 - decorative thumbnail only
        log.debug("could not fetch thumbnail %s: %s", url, exc)
        return None


def download_format(quality: str, kind: str = "video") -> str:
    if kind == "audio_only":
        return "bestaudio[ext=m4a]/bestaudio/best"
    base = _FORMAT_BY_QUALITY[normalize_youtube_quality(quality)]
    if kind == "video_only":
        return "/".join(
            part for part in base.split("/")
            if "bestaudio" not in part and part != "best"
        ) or "bestvideo/best"
    return base


def build_download_command(
    url: str, folder: str | Path, quality: str, kind: str = "video",
) -> list[str]:
    """Build the yt-dlp command; raises ``YtDlpError`` if yt-dlp is missing."""
    executable = ytdlp_executable()
    if not executable:
        raise YtDlpError(
            "yt-dlp was not found — install it with: pip install -r requirements.txt"
        )
    parts = executable.split() if isinstance(executable, str) else list(executable)
    target = Path(folder).expanduser() / _FILENAME_TEMPLATE
    command = [
        *parts,
        "--no-playlist",
        "--newline",
        "--no-warnings",
        "--no-progress",
        "--print", "after_move:filepath",
        "-f", download_format(quality, kind),
    ]
    if kind != "audio_only":
        command.extend(("--merge-output-format", "mp4"))
    command.extend(("-o", str(target), url))
    return command


def download_youtube(
    url: str,
    folder: str | Path,
    quality: str = "720p",
    *,
    kind: str = "video",
    on_progress: Callable[[float], None] | None = None,
    spawner: Callable[[list[str]], subprocess.Popen] | None = None,
) -> Path:
    """Download ``url`` into ``folder`` and return the saved file's path.

    ``kind`` is ``"video"`` (merged video + audio), ``"video_only"`` or
    ``"audio_only"``. ``on_progress`` receives a percentage (0–100) as yt-dlp
    reports it. ``spawner`` lets unit tests inject a fake process.
    """
    target_dir = Path(folder).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    command = build_download_command(url, target_dir, quality, kind)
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
