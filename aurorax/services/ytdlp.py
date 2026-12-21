"""Resolve YouTube links/playlists through the external yt-dlp tool.

Pure network/process code: no tkinter, no mpv. The UI calls this from
``TaskRunner`` so a slow playlist lookup never blocks the window.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qs, quote, quote_plus, urlparse

from aurorax.config import low_memory
from aurorax.core.formatting import format_time
from aurorax.core.models import MediaItem, MediaKind, ResolvedStream, is_stream_uri
from aurorax.storage.settings import YT_QUALITIES, YT_QUALITY_DEFAULT

log = logging.getLogger(__name__)

# YouTube quality choices. H.264/AAC is preferred at every cap so hardware
# decoding can keep up; "best" leaves the cap off for high-end machines.
# Keep in sync with mpv's ytdl-format option (mpv_engine imports this helper).
_QUALITY_HEIGHTS = {"360p": 360, "480p": 480, "720p": 720, "1080p": 1080}


def normalize_youtube_quality(value: str | None) -> str:
    """Return a supported quality key, falling back to the safe 720p default."""
    if isinstance(value, str) and value in YT_QUALITIES:
        return value
    return YT_QUALITY_DEFAULT


def ytdl_format_for_quality(quality: str | None = None) -> str:
    """yt-dlp format selector for the requested YouTube quality."""
    quality = normalize_youtube_quality(quality)
    if quality == "best":
        return (
            "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
            "bestvideo+bestaudio/best"
        )
    height = _QUALITY_HEIGHTS[quality]
    return (
        f"bestvideo[height<={height}][vcodec^=avc1]+bestaudio[ext=m4a]/"
        f"best[height<={height}][vcodec^=avc1]/"
        f"best[height<={height}]/best"
    )


YTDL_FORMAT = ytdl_format_for_quality(YT_QUALITY_DEFAULT)
_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
# Running yt-dlp at a lower CPU priority keeps mpv's audio thread fed when the
# user searches while something is playing (or when Firefox is busy).
_NICE = None if os.name == "nt" else shutil.which("nice")


class YtDlpError(RuntimeError):
    """A user-presentable error while reading a YouTube link."""


@dataclass(frozen=True, slots=True)
class YouTubeResult:
    title: str
    items: tuple[MediaItem, ...]


@dataclass(frozen=True, slots=True)
class YouTubeSearchResult:
    query: str
    items: tuple[MediaItem, ...]


_INVALID_TITLES = frozenset({
    "[private video]", "[deleted video]", "[unavailable video]",
})
_SEARCH_LIMIT_MAX = 100


def is_youtube_url(value: str) -> bool:
    try:
        host = (urlparse(value.strip()).hostname or "").lower()
    except ValueError:
        return False
    return (
        host == "youtu.be"
        or host == "youtube.com"
        or host.endswith(".youtube.com")
        or host == "youtube-nocookie.com"
        or host.endswith(".youtube-nocookie.com")
    )


def ytdlp_executable() -> str | None:
    """Best yt-dlp command available to this app.

    Prefer the copy installed next to the running Python (the project's venv),
    because a system-wide yt-dlp on PATH is often years older and its YouTube
    URLs can be rejected with HTTP 403.
    """
    from pathlib import Path

    suffix = ".exe" if sys.platform.startswith("win") else ""
    beside_python = Path(sys.executable).with_name(f"yt-dlp{suffix}")
    if beside_python.is_file():
        return str(beside_python)
    return shutil.which("yt-dlp") or shutil.which("youtube-dl")


def ytdlp_command() -> list[str] | None:
    """Return a command that runs yt-dlp (venv copy first, then PATH, then module)."""
    executable = ytdlp_executable()
    if executable:
        return [executable]
    try:
        available = importlib.util.find_spec("yt_dlp") is not None
    except (ImportError, ValueError):
        available = False
    if not available:
        return None
    return [sys.executable, "-m", "yt_dlp"]


def _error_message(stderr: str, fallback: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in reversed(lines):
        if "ERROR:" in line:
            return line.split("ERROR:", 1)[1].strip()
    return lines[-1] if lines else fallback


def _run_ytdlp(
    command: list[str], timeout: float, *, low_priority: bool = True,
) -> tuple[str, str]:
    if low_priority and _NICE:
        command = [_NICE, "-n", "10", *command]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_CREATIONFLAGS,
        )
    except FileNotFoundError as exc:
        raise YtDlpError("yt-dlp was not found on this system.") from exc
    except subprocess.TimeoutExpired as exc:
        raise YtDlpError("Timed out waiting for yt-dlp.") from exc
    except OSError as exc:
        raise YtDlpError(f"Could not run yt-dlp: {exc}") from exc
    return (completed.stdout or "").strip(), completed.stderr or ""


def _parse_json_payload(stdout: str, stderr: str, fallback: str) -> dict:
    if not stdout:
        raise YtDlpError(_error_message(stderr, fallback))
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        # Be forgiving if a helper printed a log line before the JSON object.
        start = stdout.find("{")
        try:
            payload = json.loads(stdout[start:]) if start >= 0 else None
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        raise YtDlpError(_error_message(stderr, "yt-dlp returned unreadable data."))
    return payload


def _video_url(entry: dict) -> str | None:
    candidate = entry.get("webpage_url") or entry.get("url") or ""
    if isinstance(candidate, str) and is_stream_uri(candidate):
        return candidate
    video_id = entry.get("id")
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def _thumbnail_url(entry: dict) -> str | None:
    """A small, stable thumbnail for list rows and the now-playing card."""
    video_id = entry.get("id")
    if isinstance(video_id, str) and video_id.strip():
        return f"https://i.ytimg.com/vi/{quote(video_id.strip(), safe='')}/mqdefault.jpg"
    thumbnails = entry.get("thumbnails")
    if isinstance(thumbnails, list):
        for thumb in reversed(thumbnails):
            if isinstance(thumb, dict):
                url = thumb.get("url")
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    return url
    return None


def _canonical_video_url(entry: dict) -> str | None:
    """Always use www.youtube.com/watch?v=ID so Music/Video links share history."""
    raw = str(entry.get("webpage_url") or entry.get("url") or "")
    try:
        parsed = urlparse(raw)
    except ValueError:
        parsed = None
    if parsed is not None:
        path = parsed.path.rstrip("/")
        if path.endswith("/playlist") or path.startswith(("/browse", "/channel", "/@")):
            return None
    video_id = entry.get("id")
    if isinstance(video_id, str) and video_id.strip():
        return f"https://www.youtube.com/watch?v={quote(video_id.strip(), safe='')}"
    return _video_url(entry)


def _entry_title(entry: dict) -> str:
    title = str(entry.get("title") or "").strip()
    if not title or title.lower() in _INVALID_TITLES:
        return ""
    return title


def expand_youtube(url: str, *, timeout: float = 40.0) -> YouTubeResult:
    """Expand a YouTube video, playlist or channel listing into individual items.

    ``--flat-playlist`` returns metadata without resolving every video's stream
    URLs, keeping the lookup fast and light on slow machines.
    """
    base = ytdlp_command()
    if base is None:
        raise YtDlpError(
            "yt-dlp was not found. Install yt-dlp (and turn it on in Settings) "
            "to play YouTube links."
        )
    command = [
        *base,
        "--flat-playlist",
        "--dump-single-json",
        "--no-warnings",
        "--ignore-errors",
        "--skip-download",
        "--no-progress",
        "--socket-timeout", "15",
        url.strip(),
    ]
    stdout, stderr = _run_ytdlp(command, timeout)
    payload = _parse_json_payload(stdout, stderr, "yt-dlp returned no playlist data.")

    playlist_title = str(payload.get("title") or "").strip()
    raw_entries = payload.get("entries")
    is_playlist = isinstance(raw_entries, list)
    entries = raw_entries if is_playlist else [payload]
    if is_playlist and not entries:
        raise YtDlpError("That YouTube playlist is empty or unavailable.")

    group = f"YouTube · {playlist_title}" if is_playlist and playlist_title else "YouTube"
    items: list[MediaItem] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = _entry_title(entry)
        if not title:
            continue
        video_url = _canonical_video_url(entry)
        if video_url is None:
            continue
        items.append(
            MediaItem.from_uri(
                video_url, title, logo=_thumbnail_url(entry), group=group,
            )
        )
    if not items:
        raise YtDlpError(_error_message(stderr, "No playable videos were found in that link."))
    if not is_playlist:
        playlist_title = items[0].title
    return YouTubeResult(playlist_title or "YouTube", tuple(items))


def search_youtube(
    query: str,
    *,
    mode: str = "videos",
    limit: int = 20,
    timeout: float = 35.0,
) -> YouTubeSearchResult:
    """Search YouTube directly for videos, music or live streams.

    ``mode`` is ``"videos"`` (standard YouTube search), ``"music"`` (YouTube
    Music search, played audio-only) or ``"live"`` (only currently-live
    streams). Uses ``--flat-playlist`` so results arrive without resolving each
    video's stream URLs; mpv/yt-dlp resolves the chosen item at playback time.
    """
    query = " ".join((query or "").split())
    if not query:
        raise YtDlpError("Type something to search YouTube for.")
    if mode not in {"videos", "music", "live"}:
        raise ValueError(f"unknown YouTube search mode: {mode!r}")
    base = ytdlp_command()
    if base is None:
        raise YtDlpError(
            "yt-dlp was not found. Install yt-dlp to search and play YouTube."
        )
    limit = max(1, min(_SEARCH_LIMIT_MAX, int(limit)))
    common = [
        *base,
        "--flat-playlist",
        "--dump-single-json",
        "--no-warnings",
        "--ignore-errors",
        "--skip-download",
        "--no-progress",
        "--socket-timeout", "15",
    ]
    if mode == "music":
        target = "https://music.youtube.com/search?q=" + quote_plus(query)
        command = [*common, target]
    else:
        fetch_limit = min(50, limit * 2) if mode == "live" else limit
        command = [*common, f"ytsearch{fetch_limit}:{query}"]
    stdout, stderr = _run_ytdlp(command, timeout)
    payload = _parse_json_payload(stdout, stderr, "YouTube returned no search data.")

    raw_entries = payload.get("entries")
    entries = raw_entries if isinstance(raw_entries, list) else [payload]
    items: list[MediaItem] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        extractor = entry.get("ie_key") or entry.get("extractor_key")
        if extractor not in (None, "Youtube"):
            continue  # skip channels, playlists, albums and mixes
        if entry.get("_type") not in (None, "url"):
            continue
        live_status = str(entry.get("live_status") or "")
        if live_status == "is_upcoming":
            continue
        if mode == "live" and live_status != "is_live":
            continue
        title = _entry_title(entry)
        if not title:
            continue
        video_url = _canonical_video_url(entry)
        if video_url is None or video_url in seen:
            continue
        seen.add(video_url)
        channel = str(entry.get("channel") or entry.get("uploader") or "").strip()
        duration = entry.get("duration")
        if mode == "music":
            group = "YouTube Music"
            kind = MediaKind.AUDIO
        else:
            if live_status == "is_live":
                tag = "LIVE"
            elif isinstance(duration, (int, float)) and duration > 0:
                tag = format_time(duration)
            else:
                tag = ""
            group = " · ".join(part for part in (channel, tag) if part) or "YouTube"
            kind = MediaKind.UNKNOWN
        items.append(
            MediaItem.from_uri(
                video_url, title, logo=_thumbnail_url(entry), group=group, kind=kind,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        fallback = {
            "videos": f"No YouTube videos were found for “{query}”.",
            "music": f"No songs were found on YouTube Music for “{query}”.",
            "live": f"No live YouTube streams were found for “{query}”.",
        }[mode]
        message = _error_message(stderr, fallback) if stderr.strip() else fallback
        raise YtDlpError(message)
    return YouTubeSearchResult(query=query, items=tuple(items))


# ------------------------------------------------------- direct stream lookup
_EXPIRY_KEYS = ("expire", "expires", "exp", "expiry")
_DEFAULT_STREAM_TTL = 1800.0
_STREAM_EXPIRY_MARGIN = 300.0


def _expiry_from_url(url: str) -> float | None:
    try:
        query = parse_qs(urlparse(url).query)
    except ValueError:
        return None
    for key in _EXPIRY_KEYS:
        for raw in query.get(key, ()):
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            # Older providers sometimes send milliseconds.
            if value > 1e12:
                value /= 1000.0
            if value > 0:
                return value
    return None


def _direct_url(entry: dict) -> str | None:
    url = entry.get("url")
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url
    return None


def resolve_youtube_stream(
    url: str, *, timeout: float = 25.0, quality: str | None = None,
) -> ResolvedStream:
    """Resolve a YouTube video to direct video/audio URLs (for prefetching)."""
    base = ytdlp_command()
    if base is None:
        raise YtDlpError("yt-dlp was not found on this system.")
    command = [
        *base,
        "--no-warnings",
        "--no-playlist",
        "--skip-download",
        "--no-progress",
        "--socket-timeout", "15",
        "--format", ytdl_format_for_quality(quality),
        "-J",
        url.strip(),
    ]
    stdout, stderr = _run_ytdlp(command, timeout)
    payload = _parse_json_payload(stdout, stderr, "yt-dlp returned no stream data.")

    raw_formats = payload.get("requested_formats")
    if isinstance(raw_formats, list) and raw_formats:
        entries = [entry for entry in raw_formats if isinstance(entry, dict)]
    else:
        entries = [payload]

    direct = [entry for entry in entries if _direct_url(entry) is not None]
    if not direct:
        raise YtDlpError("Couldn't resolve direct stream URLs for that video.")

    video_entry: dict | None = None
    audio_entry: dict | None = None
    combined: dict | None = None
    for entry in direct:
        vcodec = str(entry.get("vcodec") or "none")
        acodec = str(entry.get("acodec") or "none")
        has_video = vcodec != "none"
        has_audio = acodec != "none"
        if has_video and has_audio:
            combined = entry
            break
        if has_video and video_entry is None:
            video_entry = entry
        elif has_audio and audio_entry is None:
            audio_entry = entry
    if combined is not None:
        video_entry, audio_entry = combined, None
    elif video_entry is None and audio_entry is not None:
        # Audio-only result.
        video_entry, audio_entry = audio_entry, None
    elif video_entry is None:
        video_entry = direct[0]
        if len(direct) > 1 and audio_entry is None:
            audio_entry = direct[1]
    elif audio_entry is None:
        acodec = str(video_entry.get("acodec") or "none")
        if acodec == "none" and len(direct) > 1:
            audio_entry = direct[1]
        elif acodec == "none":
            # A video-only stream would play silently; let mpv's full ytdl
            # hook resolve a complete selection instead.
            raise YtDlpError("Only a video-only stream was resolved.")

    video_url = _direct_url(video_entry) if video_entry else None
    audio_url = _direct_url(audio_entry) if audio_entry else None
    if not video_url:
        raise YtDlpError("Couldn't resolve a direct stream URL for that video.")

    expiries = [value for value in (
        _expiry_from_url(video_url), _expiry_from_url(audio_url) if audio_url else None
    ) if value is not None]
    expires_at = min(expiries) if expiries else time.time() + _DEFAULT_STREAM_TTL

    headers = video_entry.get("http_headers") if video_entry else None
    if not isinstance(headers, dict):
        headers = payload.get("http_headers") if isinstance(payload.get("http_headers"), dict) else {}
    user_agent = str(headers.get("User-Agent") or headers.get("user-agent") or "").strip()

    return ResolvedStream(
        video_url=video_url,
        audio_url=audio_url,
        expires_at=expires_at,
        user_agent=user_agent,
    )


class StreamPrefetcher:
    """Background resolver + small expiry-aware cache of resolved streams.

    One worker thread resolves YouTube items ahead of playback; results are
    stored here and read on the UI thread when the next track starts. Expired
    entries are ignored so mpv's normal yt-dlp hook can resolve a fresh URL.
    """

    def __init__(
        self,
        resolver: Callable[..., ResolvedStream] | None = None,
        *,
        quality: str | None = None,
        timeout: float = 25.0,
        margin: float = _STREAM_EXPIRY_MARGIN,
        max_cache: int = 16,
        max_queue: int = 2,
    ) -> None:
        self._resolver = resolver or resolve_youtube_stream
        self._quality = normalize_youtube_quality(quality)
        self._timeout = timeout
        self._margin = margin
        self._max_cache = max(1, max_cache)
        self._max_queue = max(1, max_queue)
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._cache: dict[str, ResolvedStream] = {}
        self._pending: deque[str] = deque()
        self._pending_set: set[str] = set()
        self._worker: threading.Thread | None = None
        self._closed = False

    def get(self, uri: str) -> ResolvedStream | None:
        now = time.time()
        with self._lock:
            stream = self._cache.get(uri)
            if stream is None:
                return None
            if stream.is_fresh(now, self._margin):
                return stream
            self._cache.pop(uri, None)
            return None

    def prefetch(self, uri: str) -> None:
        uri = (uri or "").strip()
        if not uri:
            return
        # Prefetching spawns yt-dlp (tens of MB, bursty CPU). Skipping it when
        # RAM is already tight is much better than making playback swap.
        if low_memory(768):
            log.debug("skipping stream prefetch while memory is low")
            return
        now = time.time()
        with self._condition:
            if self._closed:
                return
            cached = self._cache.get(uri)
            if cached is not None and cached.is_fresh(now, self._margin):
                return
            if uri in self._pending_set:
                return
            while len(self._pending) >= self._max_queue:
                dropped = self._pending.popleft()
                self._pending_set.discard(dropped)
            self._pending.append(uri)
            self._pending_set.add(uri)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run, name="aurorax-stream-prefetch", daemon=True,
                )
                self._worker.start()
            self._condition.notify()

    def set_quality(self, quality: str | None) -> None:
        """Use a new quality for future resolves and drop cached streams."""
        quality = normalize_youtube_quality(quality)
        with self._condition:
            self._quality = quality
            self._cache.clear()

    def invalidate(self, uri: str) -> None:
        with self._lock:
            self._cache.pop(uri, None)

    def clear(self) -> None:
        with self._condition:
            self._cache.clear()
            self._pending.clear()
            self._pending_set.clear()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._pending.clear()
            self._pending_set.clear()
            self._condition.notify_all()

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._pending and not self._closed:
                    self._condition.wait()
                if self._closed:
                    return
                uri = self._pending.popleft()
                self._pending_set.discard(uri)
                quality = self._quality
            if low_memory(768):
                log.debug("dropping queued prefetch while memory is low")
                continue
            try:
                try:
                    stream = self._resolver(uri, quality=quality, timeout=self._timeout)
                except TypeError:
                    # Custom resolver in tests/embedding may only take timeout.
                    stream = self._resolver(uri, timeout=self._timeout)
            except Exception as exc:  # noqa: BLE001 - fallback to mpv's own lookup
                log.debug("stream prefetch failed for %s: %s", uri, exc)
                stream = None
            if stream is None:
                continue
            now = time.time()
            if not stream.is_fresh(now, self._margin):
                continue
            with self._condition:
                if self._closed:
                    return
                self._cache[uri] = stream
                while len(self._cache) > self._max_cache:
                    self._cache.pop(next(iter(self._cache)))
