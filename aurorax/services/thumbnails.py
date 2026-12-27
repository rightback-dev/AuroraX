"""Artwork thumbnails for converted audio files.

Converting a video to audio produces a new file without any embedded artwork.
A small cached image named after the output filename keeps the source video's
frame (or YouTube thumbnail) available to the Downloads list, other lists and
the player stage. Source videos are only read, never modified.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PIL import Image

from aurorax import config

log = logging.getLogger(__name__)

_CACHE_SUBDIR = "thumbnails"
_MAX_PX = 1024
_EXTRACT_TIMEOUT_S = 20.0
_CREATIONFLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if sys.platform.startswith("win")
    else 0
)
try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow 9.0
    _LANCZOS = Image.LANCZOS


def cache_dir() -> Path:
    """Folder holding cached thumbnails for converted audio outputs."""
    return config.data_dir() / _CACHE_SUBDIR


def _cache_path(filename: str | Path) -> Path:
    name = Path(str(filename)).name.strip().casefold()
    digest = hashlib.sha1(name.encode("utf-8", "surrogatepass")).hexdigest()[:24]
    return cache_dir() / f"{digest}.png"


def cached_thumbnail(filename: str | Path) -> Path | None:
    """Return the cached thumbnail for an output filename, if one exists."""
    path = _cache_path(filename)
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def cached_thumbnail_uri(filename: str | Path) -> str | None:
    """String path suitable for ``MediaItem.logo``, or ``None``."""
    path = cached_thumbnail(filename)
    return str(path) if path is not None else None


def store_thumbnail(filename: str | Path, data: bytes | Path) -> Path | None:
    """Validate, downscale and cache a thumbnail for ``filename``.

    ``data`` may be raw image bytes or an image file path. The cache write is
    atomic and failures are swallowed: a decorative thumbnail must never fail
    an otherwise successful conversion.
    """
    if not data:
        return None
    try:
        raw_bytes = Path(data).read_bytes() if isinstance(data, Path) else bytes(data)
    except OSError:
        return None
    if not raw_bytes:
        return None
    target = _cache_path(filename)
    tmp = target.with_name(
        f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        with Image.open(io.BytesIO(raw_bytes)) as raw:
            image = raw.convert("RGBA")
        image.thumbnail((_MAX_PX, _MAX_PX), _LANCZOS)
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(tmp, format="PNG")
        os.replace(tmp, target)
        return target
    except Exception as exc:  # noqa: BLE001 - best-effort decorative cache
        log.debug("could not cache converted-audio thumbnail: %s", exc)
        try:
            tmp.unlink()
        except OSError:
            pass
        return None


def rename_thumbnail(old_filename: str | Path, new_filename: str | Path) -> bool:
    """Move a cached thumbnail when its converted audio file is renamed."""
    source = cached_thumbnail(old_filename)
    if source is None:
        return False
    target = _cache_path(new_filename)
    if source == target:
        return True
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        return True
    except OSError as exc:
        log.debug("could not rename thumbnail cache %s: %s", source, exc)
        return False


def remove_thumbnail(filename: str | Path) -> None:
    """Drop the cached thumbnail for a deleted audio file."""
    path = cached_thumbnail(filename)
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def extract_video_thumbnail_bytes(
    source: str | Path,
    *,
    ffmpeg: str | None = None,
    timeout: float = _EXTRACT_TIMEOUT_S,
) -> bytes | None:
    """Extract a representative video frame as PNG bytes using ffmpeg.

    The source video is opened read-only and left untouched. Returns ``None``
    when ffmpeg is unavailable or the input has no decodable video frame.
    """
    try:
        source_path = Path(source).expanduser()
        if not source_path.is_file():
            return None
    except OSError:
        return None
    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="aurorax-frame-") as temp_dir:
            frame = Path(temp_dir) / "frame.png"
            command = [
                executable,
                "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-ss", "0", "-i", str(source_path),
                "-map", "0:v:0", "-frames:v", "1",
                "-vf", "scale='min(1024,iw)':-2",
                str(frame),
            ]
            subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(1.0, float(timeout)),
                creationflags=_CREATIONFLAGS,
                check=False,
            )
            if not frame.is_file() or frame.stat().st_size <= 0:
                return None
            return frame.read_bytes()
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("could not extract thumbnail from %s: %s", source_path, exc)
        return None


def source_thumbnail_bytes(
    item,
    *,
    ffmpeg: str | None = None,
    fetch_youtube=None,
) -> bytes | None:
    """Best-effort artwork bytes for a conversion source item.

    Preserves an existing local logo image when the item carries one, fetches
    the YouTube thumbnail for YouTube results, and extracts the first video
    frame for local videos.
    """
    if item is None:
        return None
    logo = str(getattr(item, "logo", "") or "").strip()
    if logo:
        try:
            logo_path = Path(logo).expanduser()
            if logo_path.is_file():
                data = logo_path.read_bytes()
                if data:
                    return data
        except OSError:
            pass
    from aurorax.services.audio_convert import (
        is_youtube_video_item,
        local_path_from_uri,
    )

    if is_youtube_video_item(item):
        if fetch_youtube is None:
            from aurorax.services.downloads import fetch_thumbnail as fetch_youtube
        try:
            data = fetch_youtube(str(item.uri))
        except Exception:  # noqa: BLE001 - decorative only
            data = None
        if data:
            return data
    source = local_path_from_uri(str(getattr(item, "uri", "")))
    if source is not None:
        return extract_video_thumbnail_bytes(source, ffmpeg=ffmpeg)
    return None
