"""Resolve current song/programme titles for live streams.

Two sources complement mpv's own ICY metadata:

* station providers for known broadcasters whose streams do not expose
  changing ICY titles (RTL 102.5 embeds song info as an ID3 JSON payload in
  its HLS segments; Radio Italia publishes an ``onAir`` JSON endpoint;
  Radio Bruno TV/radio publishes song and programme metadata on XDevel's
  public ``meta1`` API);
* XMLTV EPG schedules for TV channels (via :class:`EpgService`).

Everything here is plain network/cache code with no tkinter or mpv imports.
``PlayerController`` calls :meth:`NowPlayingService.resolve` on a background
thread and applies the result on the UI thread.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from aurorax.core.epg import Programme
from aurorax.core.metadata import clean_stream_title, extract_embedded_title
from aurorax.core.models import MediaItem
from aurorax.services.epg import EpgService

log = logging.getLogger(__name__)

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AuroraXPlayer/1.1)"}
_TIMEOUT_S = 8
_MAX_PLAYLIST_BYTES = 512_000
_SEGMENT_PREFIX_BYTES = 128 * 1024  # ID3 songInfo sits at the start of a segment
_STATION_REFRESH_S = 20.0
_STATION_FAILURE_RETRY_S = 30.0
_EPG_RETRY_S = 60.0
_RTL_API_URL = "https://cloud.rtl.it/api-play.rtl.it/media/1.0/live/1/radiovisione/-1/0/"
_RADIOITALIA_URL = "https://www.radioitalia.it/onAir"
_RADIOBRUNO_SONG_URL = "https://meta1.xdevel.com/song/current/radio-bruno"
_RADIOBRUNO_PROGRAM_URL = "https://meta1.xdevel.com/program/current/radio-bruno"

_BRACKETS_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)")
_BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class NowPlaying:
    title: str = ""
    expires_at: float = 0.0


def _http_text(url: str) -> str:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
        data = response.read(_MAX_PLAYLIST_BYTES)
    return data.decode("utf-8", "replace")


def _http_bytes(url: str, limit: int) -> bytes:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
        return response.read(limit)


def _base_title(title: str) -> str:
    cleaned = _BRACKETS_RE.sub(" ", title or "")
    return " ".join(cleaned.casefold().split())


def detect_station(item: MediaItem) -> str | None:
    """Identify supported station providers from the stream URL or title."""
    if not item.is_stream:
        return None
    parsed = urlparse(item.uri)
    host = parsed.netloc.casefold()
    path = parsed.path.casefold()
    title = _base_title(item.title)
    # "Allzic Radio Italia" must not be mistaken for the Italian station, so
    # match Radio Italia's title only at the start of the station name.
    if (
        "radioitalia" in host
        or "radioitalia" in path
        or title == "radio italia"
        or title.startswith("radio italia ")
    ):
        return "radioitalia"
    if (
        "rtl 102.5" in title
        or "rtl1025" in title
        or "radiovisione" in title
        or "rtl-1025" in host
        or "rtl-1025" in path
        or "rtl1025" in host
        or "rtl1025" in path
    ):
        return "rtl"
    if (
        title == "radio bruno"
        or title.startswith("radio bruno ")
        or "radiobruno" in host
        or "radio-bruno" in host
        or "radiobruno" in path
        or "radio-bruno" in path
        # XDevel stream id for Radio Bruno TV; survives playlist renames.
        or "video0s975758" in path
    ):
        return "radiobruno"
    return None


class NowPlayingService:
    def __init__(
        self,
        epg: EpgService | None = None,
        *,
        clock=time.time,
        fetch_text=None,
        fetch_bytes=None,
    ) -> None:
        self._clock = clock
        self._epg = epg if epg is not None else EpgService(clock=clock)
        self._fetch_text = fetch_text or _http_text
        self._fetch_bytes = fetch_bytes or _http_bytes
        self._lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, NowPlaying]] = {}

    # ------------------------------------------------------------------ query
    def can_resolve(self, item: MediaItem) -> bool:
        if not item.is_stream:
            return False
        if detect_station(item) is not None:
            return True
        has_guide = bool((item.guide_url or "").strip())
        return has_guide and bool((item.tvg_id or "").strip() or (item.title or "").strip())

    def resolve(self, item: MediaItem, now: float | None = None) -> NowPlaying:
        if not item.is_stream:
            return NowPlaying("", time.time() + 60.0)
        stamp = self._clock() if now is None else float(now)
        key = (item.uri, item.guide_url or "", item.tvg_id or "", item.title or "")
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached[0] > stamp:
                return cached[1]
        try:
            result = self._resolve_uncached(item, stamp)
        except Exception as exc:  # noqa: BLE001 - metadata is always optional
            log.debug("Now-playing lookup failed for %s: %s", item.title, exc)
            result = NowPlaying("", stamp + _STATION_FAILURE_RETRY_S)
        result = NowPlaying(
            clean_stream_title(result.title), max(stamp + 1.0, result.expires_at),
        )
        with self._lock:
            self._cache[key] = (result.expires_at, result)
            if len(self._cache) > 64:
                oldest = min(self._cache, key=lambda item_key: self._cache[item_key][0])
                self._cache.pop(oldest, None)
        return result

    # -------------------------------------------------------------- internals
    def _resolve_uncached(self, item: MediaItem, stamp: float) -> NowPlaying:
        station = detect_station(item)
        if station == "radioitalia":
            try:
                title = self._radioitalia_title()
            except Exception as exc:  # noqa: BLE001
                log.debug("Radio Italia lookup failed: %s", exc)
                title = ""
            if title:
                return NowPlaying(title, stamp + _STATION_REFRESH_S)
        elif station == "rtl":
            try:
                title = self._rtl_title(item)
            except Exception as exc:  # noqa: BLE001
                log.debug("RTL 102.5 lookup failed: %s", exc)
                title = ""
            if title:
                return NowPlaying(title, stamp + _STATION_REFRESH_S)
        elif station == "radiobruno":
            title = self._radiobruno_title()
            if title:
                return NowPlaying(title, stamp + _STATION_REFRESH_S)

        programme: Programme | None = None
        has_guide = bool((item.guide_url or "").strip())
        if has_guide and ((item.tvg_id or "").strip() or (item.title or "").strip()):
            try:
                programme = self._epg.lookup(item, now=stamp)
            except Exception as exc:  # noqa: BLE001
                log.debug("EPG lookup failed for %s: %s", item.title, exc)
        if programme is not None:
            title = clean_stream_title(programme.display_title)
            if title:
                return NowPlaying(title, max(stamp + 1.0, programme.stop))
        if station is not None:
            return NowPlaying("", stamp + _STATION_FAILURE_RETRY_S)
        return NowPlaying("", stamp + _EPG_RETRY_S)

    def _radioitalia_title(self) -> str:
        payload = json.loads(self._fetch_text(_RADIOITALIA_URL))
        if not isinstance(payload, dict):
            return ""
        artist = clean_stream_title(payload.get("artist"))
        title = clean_stream_title(payload.get("title"))
        if artist and title:
            if artist.casefold() in title.casefold():
                return title
            return clean_stream_title(f"{artist} - {title}")
        return title or artist or clean_stream_title(payload.get("program"))

    def _radiobruno_title(self) -> str:
        """Current song from XDevel's meta API, falling back to the programme."""
        try:
            payload = json.loads(self._fetch_text(_RADIOBRUNO_SONG_URL))
        except Exception as exc:  # noqa: BLE001 - fall through to programme data
            log.debug("Radio Bruno song lookup failed: %s", exc)
            payload = None
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict):
            artist = clean_stream_title(result.get("artist"))
            song = clean_stream_title(result.get("title"))
            if artist and song:
                if artist.casefold() in song.casefold():
                    return song
                return clean_stream_title(f"{artist} - {song}")
            title = song or artist or clean_stream_title(result.get("meta"))
            if title:
                return title
        try:
            payload = json.loads(self._fetch_text(_RADIOBRUNO_PROGRAM_URL))
        except Exception as exc:  # noqa: BLE001 - metadata is optional
            log.debug("Radio Bruno programme lookup failed: %s", exc)
            return ""
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict):
            return clean_stream_title(result.get("title"))
        return ""

    def _rtl_title(self, item: MediaItem) -> str:
        playlist = self._rtl_playlist_url(item)
        if not playlist:
            return ""
        return self._probe_hls_metadata(playlist)

    def _rtl_playlist_url(self, item: MediaItem) -> str:
        path = urlparse(item.uri).path.casefold()
        if path.endswith(".m3u8"):
            return item.uri
        # Shoutcast/mobile fallbacks for the main station: ask RTL's public
        # player endpoint for the current HLS URL and probe that instead.
        if _base_title(item.title) in {"rtl 102.5", "rtl 102.5 tv", "rtl 102.5 radiovisione"}:
            payload = json.loads(self._fetch_text(_RTL_API_URL))
            if isinstance(payload, dict):
                media = payload.get("data", {}).get("mediaInfo", {})
                if isinstance(media, dict):
                    uri = media.get("uri")
                    if isinstance(uri, str) and uri:
                        return uri
        return ""

    def _probe_hls_metadata(self, playlist_url: str) -> str:
        text = self._fetch_text(playlist_url)
        variant = _pick_variant(playlist_url, text)
        if variant is not None:
            playlist_url = variant
            text = self._fetch_text(playlist_url)
        segments = _media_segments(playlist_url, text)
        if not segments:
            return ""
        # The last segment may still be in progress; prefer the previous one.
        target = segments[-2] if len(segments) >= 2 else segments[-1]
        data = self._fetch_bytes(target, _SEGMENT_PREFIX_BYTES)
        return extract_embedded_title(data)


def _pick_variant(playlist_url: str, text: str) -> str | None:
    variants: list[tuple[int, str]] = []
    bandwidth: int | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-STREAM-INF"):
            match = _BANDWIDTH_RE.search(line)
            bandwidth = int(match.group(1)) if match else 0
        elif line.startswith("#"):
            continue
        elif bandwidth is not None:
            variants.append((bandwidth, urljoin(playlist_url, line)))
            bandwidth = None
    if not variants:
        return None
    variants.sort(key=lambda pair: pair[0])
    return variants[0][1]


def _media_segments(playlist_url: str, text: str) -> list[str]:
    segments: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        segments.append(urljoin(playlist_url, line))
    return segments
