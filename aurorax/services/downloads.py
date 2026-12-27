"""Download YouTube videos into a local folder through yt-dlp.

Pure process/filesystem code (no Tk, no mpv). Called from ``TaskRunner`` so a
slow download never blocks the UI thread.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from PIL import Image

from aurorax.config import MEDIA_EXTS
from aurorax.services.ytdlp import (
    YOUTUBE_DOWNLOAD_CLIENTS,
    YtDlpError,
    normalize_youtube_quality,
    youtube_thumbnail_url,
    youtube_thumbnail_urls,
    youtube_ytdl_args,
    ytdlp_executable,
)

log = logging.getLogger(__name__)

_DOWNLOAD_KINDS = ("video", "video_only", "audio_only")
# YouTube serves DASH video-only + audio-only streams over HTTPS, plus some
# fragmented HLS (``m3u8_native``) variants that yt-dlp orders first for
# "best". HLS downloads are slow and can fail mid-way on expired/403 segments,
# so prefer direct HTTPS streams first at each cap and let yt-dlp merge them
# into one MP4. The remaining fallbacks still work for other clients/formats.
_FORMAT_BY_QUALITY = {
    "360p": (
        "bestvideo[height<=360][ext=mp4][protocol=https]+bestaudio[ext=m4a][protocol=https]/"
        "bestvideo[height<=360][protocol=https]+bestaudio[protocol=https]/"
        "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=360]+bestaudio/best[height<=360]/best"
    ),
    "480p": (
        "bestvideo[height<=480][ext=mp4][protocol=https]+bestaudio[ext=m4a][protocol=https]/"
        "bestvideo[height<=480][protocol=https]+bestaudio[protocol=https]/"
        "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=480]+bestaudio/best[height<=480]/best"
    ),
    "720p": (
        "bestvideo[height<=720][ext=mp4][protocol=https]+bestaudio[ext=m4a][protocol=https]/"
        "bestvideo[height<=720][protocol=https]+bestaudio[protocol=https]/"
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    ),
    "1080p": (
        "bestvideo[height<=1080][ext=mp4][protocol=https]+bestaudio[ext=m4a][protocol=https]/"
        "bestvideo[height<=1080][protocol=https]+bestaudio[protocol=https]/"
        "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
    ),
    "best": (
        "bestvideo[protocol=https]+bestaudio[protocol=https]/"
        "bestvideo+bestaudio/best"
    ),
}
_FILENAME_TEMPLATE = "%(title).150B [%(id)s].%(ext)s"
_PROGRESS_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")
_FRAGMENT_RE = re.compile(r"\(frag\s+(\d+)/(\d+)\)")
_DESTINATION_RE = re.compile(r"^\[download\]\s+Destination:")
_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
_NICE = None if os.name == "nt" else shutil.which("nice")
_TIMEOUT_S = 900
_THUMB_TIMEOUT_S = 4
_THUMB_MAX_BYTES = 2 * 1024 * 1024
_THUMB_MIN_SIZE = (320, 180)
_PROGRESS_STEP = 2.0
_FILENAME_ID_RE = re.compile(r"\[([A-Za-z0-9_-]{11})\]")
_PARTIAL_ENDINGS = (".part", ".ytdl")
_PARTIAL_FRAGMENT_RE = re.compile(r"\.part-frag\d+(?:\.part)?$", re.IGNORECASE)
# ffmpeg post-processing writes ``Title [id].temp.mp4`` / ``.orig.mp4`` next
# to the final file. Requiring yt-dlp's ``[id]`` marker keeps a user-renamed
# completed file such as ``holiday.temp.mp4`` from being mistaken for a remnant.
_PARTIAL_TEMP_RE = re.compile(r"\.(?:temp|orig)(?:\.[a-z0-9]+)?$", re.IGNORECASE)
_INCOMPLETE_DIRNAME = ".incomplete"


class DownloadCancelled(YtDlpError):
    """Raised when the user cancels a running download."""

    log_quiet = True


class DownloadInterrupted(YtDlpError):
    """Raised when a download is stopped to preserve it for resuming later."""

    log_quiet = True


def incomplete_dir(folder: str | Path) -> Path:
    """Hidden folder inside the downloads folder for temporary media files."""
    return Path(folder).expanduser() / _INCOMPLETE_DIRNAME


def _mark_hidden(path: Path) -> None:
    """Best-effort hidden attribute for the temp folder on Windows."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def clear_incomplete_downloads(folder: str | Path) -> list[Path]:
    """Remove all partial files under ``<folder>/.incomplete``.

    Only call this for an explicitly cancelled/failed job, after a completed
    job, or at startup when no saved queue needs the files.
    """
    path = incomplete_dir(folder)
    removed: list[Path] = []
    try:
        if not path.exists():
            return removed
        if path.is_dir():
            removed = [p for p in path.rglob("*") if p.is_file() or p.is_symlink()]
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink()
            removed = [path]
    except OSError as exc:
        log.debug("could not clear incomplete downloads in %s: %s", path, exc)
    if removed:
        log.info("Removed %d incomplete download file(s) from %s", len(removed), path)
    return removed


def _process_pid(process) -> int | None:
    pid = getattr(process, "pid", None)
    return pid if isinstance(pid, int) and pid > 0 else None


def _signal_process(pid: int, sig: int) -> None:
    """Send a POSIX signal to the process group when it owns one."""
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except OSError:
        pass


def _windows_suspend(pid: int, suspend: bool) -> None:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
        if not handle:
            return
        try:
            func = ctypes.windll.ntdll.NtSuspendProcess if suspend else ctypes.windll.ntdll.NtResumeProcess
            func(handle)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - best-effort OS control
        log.debug("could not %s download process %s", "suspend" if suspend else "resume", pid, exc_info=True)


def _pause_process(process, paused: bool) -> None:
    pid = _process_pid(process)
    if pid is None:
        return
    if os.name == "posix":
        _signal_process(pid, signal.SIGSTOP if paused else signal.SIGCONT)
    elif sys.platform.startswith("win"):
        _windows_suspend(pid, paused)


def _kill_process(process) -> None:
    pid = _process_pid(process)
    if pid is None:
        terminate = getattr(process, "terminate", None)
        if callable(terminate):
            try:
                terminate()
            except OSError:
                pass
        return
    if os.name == "posix":
        _signal_process(pid, signal.SIGKILL)
    elif sys.platform.startswith("win"):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_CREATIONFLAGS, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
            except OSError:
                pass
    else:
        try:
            process.kill()
        except OSError:
            pass


class DownloadControl:
    """Thread-safe pause/resume/cancel handle for one running download."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process = None
        self._paused = False
        self._cancelled = False
        self._interrupted = False

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    @property
    def interrupted(self) -> bool:
        with self._lock:
            return self._interrupted

    def attach(self, process) -> None:
        with self._lock:
            self._process = process
            paused = self._paused
            cancelled = self._cancelled
            interrupted = self._interrupted
        if cancelled or interrupted:
            _kill_process(process)
        elif paused:
            _pause_process(process, True)

    def pause(self) -> bool:
        with self._lock:
            if self._cancelled or self._interrupted or self._paused:
                return False
            self._paused = True
            process = self._process
        if process is not None:
            _pause_process(process, True)
        return True

    def resume(self) -> bool:
        with self._lock:
            if not self._paused:
                return False
            self._paused = False
            process = self._process
        if process is not None:
            _pause_process(process, False)
        return True

    def cancel(self) -> bool:
        with self._lock:
            if self._cancelled:
                return False
            self._cancelled = True
            self._paused = False
            process = self._process
        if process is not None:
            _kill_process(process)
        return True

    def interrupt(self) -> bool:
        """Stop the process while preserving partial files for resuming."""
        with self._lock:
            if self._cancelled or self._interrupted:
                return False
            self._interrupted = True
            self._paused = False
            process = self._process
        if process is not None:
            _kill_process(process)
        return True


def video_id_from_uri(uri: str) -> str:
    """Extract the 11-character YouTube video id from common link forms."""
    from aurorax.core.metadata import resume_key

    key = resume_key(uri)
    return key.split(":", 1)[1] if key.startswith("youtube:") else ""


def thumbnail_url_for_video_id(video_id: str) -> str | None:
    """High-resolution YouTube thumbnail URL for an 11-character video id."""
    return youtube_thumbnail_url(video_id)


def video_id_from_filename(filename: str) -> str:
    """Extract the ``[id]`` that yt-dlp's filename template appends."""
    match = _FILENAME_ID_RE.search(Path(filename).name)
    return match.group(1) if match else ""


def thumbnail_url_for_filename(filename: str) -> str | None:
    """Thumbnail URL for a downloaded file named by our yt-dlp template."""
    return thumbnail_url_for_video_id(video_id_from_filename(filename))


def is_partial_download(name: str | Path) -> bool:
    """True for temporary files yt-dlp/ffmpeg leave while downloading.

    Normal yt-dlp downloads use ``.part`` and fragment state uses ``.ytdl``;
    ffmpeg post-processing writes ``name.temp.ext`` / ``name.orig.ext`` files
    that are renamed into place only on success.
    """
    text = Path(str(name)).name.lower()
    if text.endswith(_PARTIAL_ENDINGS):
        return True
    if _PARTIAL_FRAGMENT_RE.search(text):
        return True
    return bool(_FILENAME_ID_RE.search(text) and _PARTIAL_TEMP_RE.search(text))


def cleanup_partial_downloads(folder: str | Path) -> list[Path]:
    """Delete leftover download temp files in ``folder``.

    Only interrupted-download artefacts (``.part``, ``.ytdl``, fragment files
    and ffmpeg ``.temp`` artefacts) are removed; completed media and unrelated
    files are left untouched. Returns the removed paths.
    """
    target_dir = Path(folder).expanduser()
    removed: list[Path] = []
    try:
        if not target_dir.is_dir():
            return removed
        candidates = list(target_dir.iterdir())
    except OSError as exc:
        log.debug("could not scan downloads folder %s: %s", target_dir, exc)
        return removed
    for path in candidates:
        try:
            if not path.is_file() or not is_partial_download(path.name):
                continue
            path.unlink()
            removed.append(path)
        except OSError as exc:
            log.debug("could not remove interrupted download file %s: %s", path, exc)
    if removed:
        log.info("Removed %d interrupted download file(s) from %s", len(removed), target_dir)
    return removed


def renamed_file_path(path: str | Path, new_name: str) -> Path:
    """Return the destination path for renaming a downloaded file.

    The original extension is always kept (whether the user typed it again or
    not). Raises ``ValueError`` with a short user-facing message for invalid
    names.
    """
    source = Path(path)
    suffix = source.suffix
    raw = str(new_name or "").strip()
    if suffix and raw.lower().endswith(suffix.lower()):
        raw = raw[: -len(suffix)].rstrip()
    elif suffix and Path(raw).suffix.lower() in MEDIA_EXTS:
        raw = raw[: -len(Path(raw).suffix)].rstrip()
    if not raw or raw in (".", ".."):
        raise ValueError("Enter a new file name.")
    if any(ch in raw for ch in "/\\\x00") or any(ord(ch) < 32 for ch in raw):
        raise ValueError("A file name cannot contain slashes or control characters.")
    return source.with_name(f"{raw}{suffix}")


def safe_folder_name(title: str, fallback: str = "YouTube Playlist") -> str:
    """Turn a playlist title into a safe, cross-platform folder name."""
    text = " ".join(str(title or "").split())
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', "_", text)
    text = text.strip(" ._-")
    if not text:
        return fallback
    base = text.split(".", 1)[0].strip().upper()
    if base in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }:
        text = f"_{text}"
    text = text[:120].rstrip(" ._-")
    if len(text.encode("utf-8")) > 180:
        text = text.encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(" ._-")
    return text or fallback


def _usable_thumbnail(data: bytes) -> bool:
    """Reject tiny placeholder images returned for missing HD thumbnails."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
    except Exception:
        return False
    return width >= _THUMB_MIN_SIZE[0] and height >= _THUMB_MIN_SIZE[1]


def fetch_thumbnail(uri: str) -> bytes | None:
    """Fetch the sharpest available YouTube thumbnail (best-effort)."""
    video_id = video_id_from_uri(uri)
    if not video_id:
        return None
    for url in youtube_thumbnail_urls(video_id):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "AuroraX-Player/1.1"},
            )
            with urllib.request.urlopen(request, timeout=_THUMB_TIMEOUT_S) as response:
                data = response.read(_THUMB_MAX_BYTES)
        except urllib.error.HTTPError as exc:
            # maxresdefault/hq720 can 404 for older videos; try the next size.
            log.debug("thumbnail %s unavailable: %s", url, exc)
            continue
        except Exception as exc:  # noqa: BLE001 - decorative thumbnail only
            log.debug("could not fetch thumbnail %s: %s", url, exc)
            return None
        if data and _usable_thumbnail(data):
            return data
        log.debug("ignoring low-resolution thumbnail %s", url)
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


_YTDLP_AUDIO_FORMATS = {
    "mp3": "mp3",
    "m4a": "m4a",
    "ogg": "vorbis",
    "opus": "opus",
    "flac": "flac",
    "wav": "wav",
}


def build_download_command(
    url: str, folder: str | Path, quality: str, kind: str = "video",
    *, audio_format: str | None = None, audio_bitrate=None,
    output_template: str | None = None,
) -> list[str]:
    """Build the yt-dlp command; raises ``YtDlpError`` if yt-dlp is missing."""
    executable = ytdlp_executable()
    if not executable:
        raise YtDlpError(
            "yt-dlp was not found — install it with: pip install -r requirements.txt"
        )
    parts = executable.split() if isinstance(executable, str) else list(executable)
    target_dir = Path(folder).expanduser()
    incomplete = incomplete_dir(target_dir)
    command = [
        *parts,
        "--no-playlist",
        "--continue",
        "--newline",
        "--no-warnings",
        *youtube_ytdl_args(",".join(YOUTUBE_DOWNLOAD_CLIENTS)),
        "--progress",
        "--progress-delta", "1",
        "--print", "after_move:filepath",
        "-f", download_format(quality, kind),
        "-P", str(target_dir),
        "-P", f"temp:{incomplete}",
    ]
    if kind == "audio_only" and audio_format:
        from aurorax.services.audio_convert import format_for, normalize_bitrate

        fmt = format_for(audio_format)
        ytdlp_format = _YTDLP_AUDIO_FORMATS.get(fmt.key, "mp3")
        command.extend(("--extract-audio", "--audio-format", ytdlp_format))
        if not fmt.lossless:
            rate = normalize_bitrate(fmt.key, audio_bitrate)
            command.extend(("--audio-quality", f"{rate}K"))
    if kind != "audio_only":
        command.extend(("--merge-output-format", "mp4"))
    command.extend(("-o", output_template or _FILENAME_TEMPLATE, url))
    return command


def _new_files(target_dir: Path, before: set[str]) -> list[Path]:
    try:
        return [
            path for path in target_dir.iterdir()
            if path.is_file() and path.name not in before
        ]
    except OSError:
        return []


def download_youtube(
    url: str,
    folder: str | Path,
    quality: str = "720p",
    *,
    kind: str = "video",
    audio_format: str | None = None,
    audio_bitrate=None,
    output_template: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    control: DownloadControl | None = None,
    spawner: Callable[[list[str]], subprocess.Popen] | None = None,
) -> Path:
    """Download ``url`` into ``folder`` and return the saved file's path.

    ``kind`` is ``"video"`` (merged video + audio), ``"video_only"`` or
    ``"audio_only"``. For ``audio_only``, ``audio_format``/``audio_bitrate``
    request an ffmpeg-extracted audio file in the chosen format.
    ``on_progress`` receives a percentage (0–100) as yt-dlp reports it.
    ``control`` lets the caller pause/resume/cancel the subprocess; cancelling
    raises ``DownloadCancelled`` and removes this run's partial files.
    ``spawner`` lets unit tests inject a fake process.
    """
    target_dir = Path(folder).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    incomplete = incomplete_dir(target_dir)
    incomplete.mkdir(parents=True, exist_ok=True)
    _mark_hidden(incomplete)
    command = build_download_command(
        url, target_dir, quality, kind,
        audio_format=audio_format, audio_bitrate=audio_bitrate,
        output_template=output_template,
    )
    if _NICE and spawner is None:
        command = [_NICE, "-n", "10", *command]
    before = {path.name for path in target_dir.iterdir() if path.is_file()}

    def discard_partials() -> None:
        for path in _new_files(target_dir, before):
            try:
                path.unlink()
            except OSError as exc:
                log.debug("could not remove cancelled download file %s: %s", path, exc)
        clear_incomplete_downloads(target_dir)

    lines: list[str] = []
    last_progress = -5.0
    try:
        if control is not None and control.cancelled:
            raise DownloadCancelled("Download cancelled.")
        if control is not None and control.interrupted:
            raise DownloadInterrupted("Download interrupted.")
        if spawner is None:
            popen_kwargs = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "creationflags": _CREATIONFLAGS,
            }
            if os.name == "posix":
                # Own process group so pause/cancel reaches ffmpeg too.
                popen_kwargs["start_new_session"] = True
            process = subprocess.Popen(command, **popen_kwargs)
        else:
            process = spawner(command)
        if control is not None:
            control.attach(process)
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.strip()
            if not line:
                continue
            lines.append(line)
            if _DESTINATION_RE.search(line):
                # yt-dlp starts the next format/stream at 0%.
                last_progress = -_PROGRESS_STEP
            match = _PROGRESS_RE.search(line)
            if match and on_progress is not None:
                percent = float(match.group(1))
                fragment = _FRAGMENT_RE.search(line)
                if fragment:
                    # Fragmented downloads initially estimate the total from
                    # the first tiny fragment and can report bogus 100% (or a
                    # fresh 0% revision) until more fragments arrive. The
                    # completed-fragment count is stable and monotonic.
                    index, total = int(fragment.group(1)), int(fragment.group(2))
                    if total > 0:
                        percent = index * 100.0 / total
                # Never claim 100% while yt-dlp is still downloading or
                # merging; the real 100% is emitted after the file is saved.
                percent = max(0.0, min(99.0, percent))
                if (
                    percent - last_progress >= _PROGRESS_STEP
                    or percent < last_progress - _PROGRESS_STEP
                ):
                    last_progress = percent
                    on_progress(percent)
        code = process.wait(timeout=_TIMEOUT_S)
        if code != 0 and control is not None and control.cancelled:
            raise DownloadCancelled("Download cancelled.")
        if code != 0 and control is not None and control.interrupted:
            raise DownloadInterrupted("Download interrupted.")
    except DownloadCancelled:
        discard_partials()
        raise
    except DownloadInterrupted:
        # Keep the .part files in .incomplete so yt-dlp can --continue later.
        raise
    except FileNotFoundError as exc:
        discard_partials()
        raise YtDlpError("yt-dlp was not found on this system.") from exc
    except subprocess.TimeoutExpired as exc:
        discard_partials()
        raise YtDlpError("Timed out waiting for yt-dlp.") from exc
    except OSError as exc:
        discard_partials()
        raise YtDlpError(f"Could not run yt-dlp: {exc}") from exc

    if code != 0:
        error = next((line for line in reversed(lines) if "ERROR:" in line), "")
        discard_partials()
        if error:
            raise YtDlpError(error.split("ERROR:", 1)[-1].strip())
        tail = " | ".join(lines[-3:]) if lines else "no output"
        raise YtDlpError(f"Download failed: {tail}")

    # yt-dlp prints the final absolute path thanks to --print after_move:filepath.
    for line in reversed(lines):
        candidate = Path(line.strip().strip('"'))
        if candidate.is_absolute() and candidate.is_file():
            clear_incomplete_downloads(target_dir)
            if on_progress is not None:
                on_progress(100.0)
            return candidate
    # Fallback: newest new file in the folder (or a matching previously downloaded one).
    new_files = _new_files(target_dir, before)
    if new_files:
        clear_incomplete_downloads(target_dir)
        if on_progress is not None:
            on_progress(100.0)
        return max(new_files, key=lambda path: path.stat().st_mtime)
    clear_incomplete_downloads(target_dir)
    raise YtDlpError("yt-dlp finished without producing a file.")
