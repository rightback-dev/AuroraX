"""Convert videos to audio files through ffmpeg.

Pure process/filesystem code: no Tk, no mpv. The UI calls this from
``TaskRunner`` so a long conversion never blocks the window. Source videos
are never modified; converted audio is written into the ``Audio`` folder
inside the configured downloads folder.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from aurorax.config import VIDEO_EXTS
from aurorax.core.models import is_stream_uri

log = logging.getLogger(__name__)

AUDIO_OUTPUT_SUBDIR = "Audio"
AUDIO_FORMAT_DEFAULT = "mp3"
AUDIO_BITRATE_DEFAULT = 192

_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
_NICE = None if os.name == "nt" else shutil.which("nice")
_TIMEOUT_S = 6 * 60 * 60
_PROGRESS_STEP = 1.0
_TIME_US_RE = re.compile(r"^out_time_(?:us|ms)=(-?\d+)$")
_TIME_CLOCK_RE = re.compile(r"^out_time=(\d+):(\d+):(\d+(?:\.\d+)?)$")
_ERROR_LINE_RE = re.compile(r"error|invalid|failed|no such|not found", re.IGNORECASE)


class AudioConversionError(Exception):
    """User-facing conversion failure."""

    log_quiet = True


class ConversionCancelled(AudioConversionError):
    """Raised when the user cancels a running conversion."""


class ConversionInterrupted(AudioConversionError):
    """Raised when a conversion is stopped for shutdown."""


@dataclass(frozen=True)
class AudioFormat:
    key: str
    label: str
    extension: str
    codec: str
    bitrates: tuple[int, ...]
    default_bitrate: int
    lossless: bool = False
    extra_args: tuple[str, ...] = ()


AUDIO_FORMATS: dict[str, AudioFormat] = {
    "mp3": AudioFormat(
        "mp3", "MP3", ".mp3", "libmp3lame", (128, 192, 256, 320), 192,
    ),
    "m4a": AudioFormat(
        "m4a", "M4A (AAC)", ".m4a", "aac", (128, 192, 256, 320), 192,
        extra_args=("-movflags", "+faststart"),
    ),
    "ogg": AudioFormat(
        "ogg", "OGG (Vorbis)", ".ogg", "libvorbis", (128, 192, 256, 320), 192,
    ),
    "opus": AudioFormat(
        "opus", "Opus", ".opus", "libopus", (96, 128, 160, 192), 192,
    ),
    "flac": AudioFormat(
        "flac", "FLAC (lossless)", ".flac", "flac", (), 0, lossless=True,
    ),
    "wav": AudioFormat(
        "wav", "WAV (lossless)", ".wav", "pcm_s16le", (), 0, lossless=True,
    ),
}
AUDIO_FORMAT_ORDER = ("mp3", "m4a", "ogg", "opus", "flac", "wav")


def normalize_audio_format(value: object) -> str:
    """Return a supported format key, defaulting to MP3."""
    if isinstance(value, AudioFormat):
        return value.key if value.key in AUDIO_FORMATS else AUDIO_FORMAT_DEFAULT
    text = str(value or "").strip().casefold()
    if text in AUDIO_FORMATS:
        return text
    for key in AUDIO_FORMAT_ORDER:
        fmt = AUDIO_FORMATS[key]
        if text in {fmt.label.casefold(), fmt.extension.lstrip(".").casefold()}:
            return key
    if text in {"mp4", "aac", "m4v"}:
        return "m4a"
    if text in {"vorbis"}:
        return "ogg"
    return AUDIO_FORMAT_DEFAULT


def format_for(value: object) -> AudioFormat:
    return AUDIO_FORMATS[normalize_audio_format(value)]


def normalize_bitrate(audio_format: object, value: object = None) -> int:
    """Clamp/normalize a bitrate for the chosen format (0 for lossless)."""
    fmt = format_for(audio_format)
    if fmt.lossless:
        return 0
    if isinstance(value, str):
        match = re.search(r"\d+", value)
        number = int(match.group(0)) if match else None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = int(value)
    else:
        number = None
    if number in fmt.bitrates:
        return number
    if number is not None and fmt.bitrates:
        # Pick the closest supported bitrate instead of silently failing.
        return min(fmt.bitrates, key=lambda candidate: abs(candidate - number))
    return fmt.default_bitrate


def audio_output_dir(downloads_dir: str | Path) -> Path:
    """Folder where converted audio is saved (``<downloads>/Audio``)."""
    return Path(downloads_dir).expanduser() / AUDIO_OUTPUT_SUBDIR


def ffmpeg_executable() -> str | None:
    return shutil.which("ffmpeg")


def ffprobe_executable() -> str | None:
    return shutil.which("ffprobe")


def local_path_from_uri(uri: str) -> Path | None:
    """Resolve a local media URI/path (including ``file://``) to a Path."""
    if not uri or is_stream_uri(uri):
        return None
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        path = url2pathname(unquote(parsed.path))
        if parsed.netloc and parsed.netloc not in ("", "localhost"):
            if os.name == "nt":
                path = f"//{parsed.netloc}{path}"
            else:
                path = f"//{parsed.netloc}{path}"
        return Path(path).expanduser()
    if parsed.scheme and not (os.name == "nt" and len(parsed.scheme) == 1):
        return None
    return Path(uri).expanduser()


def is_local_video_item(item) -> bool:
    """True for a local playable item whose extension is a video format."""
    if item is None or is_stream_uri(getattr(item, "uri", "")):
        return False
    path = local_path_from_uri(str(getattr(item, "uri", "")))
    return bool(path is not None and path.suffix.lower() in VIDEO_EXTS)


def is_youtube_video_item(item) -> bool:
    if item is None:
        return False
    from aurorax.services.ytdlp import is_youtube_playlist_url, is_youtube_url

    uri = str(getattr(item, "uri", ""))
    return bool(is_youtube_url(uri) and not is_youtube_playlist_url(uri))


def is_convertible_video_item(item) -> bool:
    """True when the right-click menu should offer audio conversion."""
    return is_local_video_item(item) or is_youtube_video_item(item)


def safe_audio_stem(title: str, fallback: str = "audio") -> str:
    """Turn a title/source name into a safe filename stem."""
    text = " ".join(str(title or "").split())
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', "_", text)
    text = text.strip(" ._-")
    if not text:
        return fallback
    reserved = text.split(".", 1)[0].strip().upper()
    if reserved in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }:
        text = f"_{text}"
    text = text[:120].rstrip(" ._-")
    if len(text.encode("utf-8")) > 180:
        text = text.encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(" ._-")
    return text or fallback


def unique_output_path(
    output_dir: str | Path, stem: str, extension: str, taken: set[str] | None = None,
) -> Path:
    """Collision-safe output path, keeping existing files untouched."""
    folder = Path(output_dir).expanduser()
    base = safe_audio_stem(stem)
    ext = extension if extension.startswith(".") else f".{extension}"
    candidate = folder / f"{base}{ext}"
    index = 2
    while candidate.exists() or (
        taken is not None and candidate.name.casefold() in taken
    ):
        candidate = folder / f"{base} ({index}){ext}"
        index += 1
    if taken is not None:
        taken.add(candidate.name.casefold())
    return candidate


def probe_duration(source: str | Path, ffprobe: str | None = None) -> float | None:
    """Best-effort media duration in seconds via ffprobe."""
    exe = ffprobe or ffprobe_executable()
    if not exe:
        return None
    try:
        completed = subprocess.run(
            [
                exe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(source),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            timeout=15, creationflags=_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        value = float((completed.stdout or "").strip().splitlines()[0])
    except (ValueError, IndexError):
        return None
    return value if value > 0 else None


def build_convert_command(
    source: str | Path,
    output: str | Path,
    audio_format: str = AUDIO_FORMAT_DEFAULT,
    bitrate: int | str | None = None,
    *,
    ffmpeg: str | None = None,
) -> list[str]:
    """Build the ffmpeg command that extracts/converts an audio track."""
    exe = ffmpeg or ffmpeg_executable()
    if not exe:
        raise AudioConversionError(
            "ffmpeg was not found. Install ffmpeg and make sure it is on PATH."
        )
    fmt = format_for(audio_format)
    rate = normalize_bitrate(fmt.key, bitrate)
    command = [
        exe,
        "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-progress", "pipe:1", "-nostats",
        "-i", str(source),
        "-vn", "-map", "0:a:0", "-map_metadata", "0",
        "-c:a", fmt.codec,
    ]
    if not fmt.lossless:
        command.extend(("-b:a", f"{rate}k"))
    command.extend(fmt.extra_args)
    command.append(str(output))
    return command


def _control_flag(control, name: str) -> bool:
    if control is None:
        return False
    try:
        return bool(getattr(control, name))
    except Exception:  # noqa: BLE001
        return False


def _cleanup_output(output: Path) -> None:
    try:
        if output.is_file():
            output.unlink()
    except OSError as exc:
        log.debug("could not remove partial conversion %s: %s", output, exc)


def convert_to_audio(
    source: str | Path,
    output_dir: str | Path,
    audio_format: str = AUDIO_FORMAT_DEFAULT,
    bitrate: int | str | None = None,
    *,
    on_progress: Callable[[float], None] | None = None,
    control=None,
    spawner: Callable[[list[str]], subprocess.Popen] | None = None,
    ffmpeg: str | None = None,
    probe: Callable[[Path], float | None] | None = None,
    output_stem: str | None = None,
    taken: set[str] | None = None,
) -> Path:
    """Convert ``source`` into an audio file inside ``output_dir``.

    Returns the final output path. ``on_progress`` receives a percentage
    (0–100). ``control`` may provide ``cancelled``/``interrupted`` flags plus
    ``attach(process)`` (such as ``DownloadControl``). ``spawner`` lets unit
    tests inject a fake process.
    """
    source_path = Path(source).expanduser()
    if not source_path.is_file():
        raise AudioConversionError(f"Source video not found: {source_path}")
    fmt = format_for(audio_format)
    normalized_format = fmt.key
    rate = normalize_bitrate(fmt.key, bitrate)
    target_dir = Path(output_dir).expanduser()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AudioConversionError(f"Could not create audio folder: {exc}") from exc
    output = unique_output_path(
        target_dir, output_stem or source_path.stem, fmt.extension, taken,
    )
    command = build_convert_command(
        source_path, output, normalized_format, rate, ffmpeg=ffmpeg,
    )
    if _NICE and spawner is None:
        command = [_NICE, "-n", "10", *command]
    duration = None
    if on_progress is not None:
        try:
            duration = (probe or probe_duration)(source_path)
        except Exception:  # noqa: BLE001 - progress must stay best-effort
            duration = None

    if _control_flag(control, "interrupted"):
        raise ConversionInterrupted("Conversion interrupted.")
    if _control_flag(control, "cancelled"):
        raise ConversionCancelled("Conversion cancelled.")

    def report(percent: float) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(99.0, percent)))

    lines: list[str] = []
    last_report = -5.0
    process = None
    try:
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
                popen_kwargs["start_new_session"] = True
            process = subprocess.Popen(command, **popen_kwargs)
        else:
            process = spawner(command)
        if control is not None and hasattr(control, "attach"):
            control.attach(process)
        assert process.stdout is not None
        for raw in process.stdout:
            line = str(raw).strip()
            if not line:
                continue
            seconds: float | None = None
            match = _TIME_US_RE.match(line)
            if match:
                seconds = max(0.0, int(match.group(1)) / 1_000_000.0)
            else:
                clock = _TIME_CLOCK_RE.match(line)
                if clock:
                    seconds = (
                        int(clock.group(1)) * 3600
                        + int(clock.group(2)) * 60
                        + float(clock.group(3))
                    )
            if seconds is not None and duration:
                percent = seconds * 100.0 / duration
                if percent - last_report >= _PROGRESS_STEP or percent < last_report - _PROGRESS_STEP:
                    last_report = percent
                    report(percent)
                continue
            if not line.startswith(("frame=", "fps=", "bitrate=", "total_size=",
                                    "out_time", "dup_frames=", "drop_frames=",
                                    "speed=", "progress=", "stream_")):
                lines.append(line)
        code = process.wait(timeout=_TIMEOUT_S)
        if _control_flag(control, "interrupted"):
            raise ConversionInterrupted("Conversion interrupted.")
        if _control_flag(control, "cancelled"):
            raise ConversionCancelled("Conversion cancelled.")
    except (ConversionCancelled, ConversionInterrupted):
        _cleanup_output(output)
        raise
    except FileNotFoundError as exc:
        _cleanup_output(output)
        raise AudioConversionError("ffmpeg was not found on this system.") from exc
    except subprocess.TimeoutExpired as exc:
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass
        _cleanup_output(output)
        raise AudioConversionError("Timed out while converting audio.") from exc
    except OSError as exc:
        _cleanup_output(output)
        raise AudioConversionError(f"Could not run ffmpeg: {exc}") from exc

    if code != 0 or not output.is_file() or output.stat().st_size <= 0:
        _cleanup_output(output)
        if _control_flag(control, "interrupted"):
            raise ConversionInterrupted("Conversion interrupted.")
        if _control_flag(control, "cancelled"):
            raise ConversionCancelled("Conversion cancelled.")
        matches = [
            line for line in lines
            if _ERROR_LINE_RE.search(line)
            and line.strip().casefold().rstrip("!.") != "conversion failed"
        ]
        detail = matches[-1] if matches else (lines[-1] if lines else "no output")
        raise AudioConversionError(f"ffmpeg could not convert that video: {detail}")

    if on_progress is not None:
        on_progress(100.0)
    return output
