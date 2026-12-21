"""Download, cache and query XMLTV EPG guides for TV channels.

The EPG service runs off the UI thread (PlayerController calls it from a
background worker). Guides are cached under ``<AURORAX_HOME>/data/epg`` so a
restart does not re-download several megabytes, and parsed schedules are kept
in memory for the current time window.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from aurorax import config
from aurorax.core.epg import (
    DEFAULT_WINDOW_AFTER_S,
    DEFAULT_WINDOW_BEFORE_S,
    Programme,
    current_programme,
    lookup_schedule,
    match_channel_id,
    parse_xmltv_document,
)
from aurorax.core.models import MediaItem

log = logging.getLogger(__name__)

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AuroraXPlayer/1.1)"}
_TIMEOUT_S = 30
_MAX_BYTES = 48_000_000  # compressed XMLTV guide; plenty for national guides
DEFAULT_CACHE_TTL_S = 6 * 3600
FAILURE_RETRY_S = 300
EMPTY_RETRY_S = 300

# epgshare01 renames its merged guide files from time to time (US1 -> US2,
# CA1 -> CA2, ...). Remap stale playlist links instead of failing with a 404.
_GUIDE_RENAMES = {
    "epg_ripper_us1.xml.gz": "epg_ripper_US2.xml.gz",
    "epg_ripper_ca1.xml.gz": "epg_ripper_CA2.xml.gz",
    "epg_ripper_sa1.xml.gz": "epg_ripper_SA2.xml.gz",
    "epg_ripper_ph1.xml.gz": "epg_ripper_PH2.xml.gz",
    "epg_ripper_us_locals2.xml.gz": "epg_ripper_US_LOCALS1.xml.gz",
    "epg_ripper_rakuten1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_de1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_en1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_es1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_fr1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_it1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_nl1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
    "epg_ripper_rakuten_pl1.xml.gz": "epg_ripper_RAKUTEN1.xml.gz",
}


def _download_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("EPG guide is unexpectedly large")
    return data


def canonical_guide_url(url: str) -> str:
    """Map known stale epgshare guide filenames to their current names."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parts = urlsplit(cleaned)
    name = parts.path.rsplit("/", 1)[-1]
    replacement = _GUIDE_RENAMES.get(name.casefold())
    if not replacement:
        return cleaned
    path = parts.path[: len(parts.path) - len(name)] + replacement
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


class EpgService:
    def __init__(
        self,
        cache_dir: str | Path | None = None,
        *,
        ttl: float = DEFAULT_CACHE_TTL_S,
        clock=time.time,
        fetch_bytes=None,
    ) -> None:
        self._dir = Path(cache_dir) if cache_dir is not None else (config.data_dir() / "epg")
        self._ttl = float(ttl)
        self._clock = clock
        self._fetch = fetch_bytes or _download_bytes
        self._lock = threading.Lock()
        # guide_url -> (parsed_at, usable_until, schedule, channel_names)
        self._schedules: dict[
            str,
            tuple[
                float,
                float,
                dict[str, tuple[Programme, ...]],
                dict[str, tuple[str, ...]],
            ],
        ] = {}
        self._failed_until: dict[str, float] = {}

    # ------------------------------------------------------------------ query
    def lookup(self, item: MediaItem, now: float | None = None) -> Programme | None:
        """Return the programme airing now for ``item``'s guide/channel id."""
        guide_url = canonical_guide_url(item.guide_url or "")
        tvg_id = (item.tvg_id or "").strip()
        title = (item.title or "").strip()
        if not guide_url or (not tvg_id and not title):
            return None
        stamp = self._clock() if now is None else float(now)
        schedule, channels = self._schedule(guide_url, stamp)
        if not schedule:
            return None
        programmes = lookup_schedule(schedule, tvg_id) if tvg_id else ()
        if not programmes and channels:
            # Playlist ids do not always match the guide (CBC Toronto uses
            # CBCTDT.ca while epgshare lists CBC.Toronto.HD.ca2). Fall back to
            # the guide's display names, which usually match the channel title.
            resolved = match_channel_id(channels, tvg_id, title)
            if resolved and resolved != tvg_id:
                programmes = schedule.get(resolved) or lookup_schedule(schedule, resolved)
        if not programmes:
            return None
        return current_programme(programmes, stamp)

    # -------------------------------------------------------------- internals
    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:24]
        return self._dir / f"{digest}.epg"

    def _load_bytes(self, url: str, stamp: float) -> tuple[bytes, bool]:
        """Return (guide bytes, fresh) where ``fresh`` is False for stale cache fallback."""
        path = self._cache_path(url)
        cached: bytes | None = None
        if path.is_file():
            age = stamp - path.stat().st_mtime
            if 0 <= age <= self._ttl:
                try:
                    return path.read_bytes(), True
                except OSError:
                    pass
            try:
                cached = path.read_bytes()
            except OSError:
                cached = None
        try:
            data = self._fetch(url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError) as exc:
            log.debug("EPG download failed for %s: %s", url, exc)
            if cached is not None:
                return cached, False
            raise
        self._store_cache(path, data, stamp)
        return data, True

    def _store_cache(self, path: Path, data: bytes, stamp: float) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(path.suffix + ".tmp")
            temp.write_bytes(data)
            os.replace(temp, path)
            try:
                os.utime(path, (stamp, stamp))
            except OSError:
                pass
        except OSError:
            log.debug("Could not cache EPG guide at %s", path)

    def _schedule(
        self, url: str, stamp: float,
    ) -> tuple[dict[str, tuple[Programme, ...]], dict[str, tuple[str, ...]]]:
        with self._lock:
            cached = self._schedules.get(url)
            if cached is not None and cached[1] > stamp:
                return cached[2], cached[3]
            if stamp < self._failed_until.get(url, 0.0):
                return {}, {}
            try:
                data, fresh = self._load_bytes(url, stamp)
                schedule, channels = parse_xmltv_document(
                    data,
                    now=stamp,
                    window_before=DEFAULT_WINDOW_BEFORE_S,
                    window_after=DEFAULT_WINDOW_AFTER_S,
                )
            except Exception as exc:  # noqa: BLE001 - EPG must never break playback
                log.debug("Could not load EPG guide %s: %s", url, exc)
                self._failed_until[url] = stamp + FAILURE_RETRY_S
                return {}, {}
            usable_until = stamp + (DEFAULT_WINDOW_AFTER_S if fresh else FAILURE_RETRY_S)
            if not schedule:
                # A wrong/empty guide may just need a retry after the server
                # updates it; do not pin the empty result for 12 hours.
                usable_until = stamp + EMPTY_RETRY_S
            self._schedules[url] = (stamp, usable_until, schedule, channels)
            self._failed_until.pop(url, None)
            if len(self._schedules) > 4:
                oldest = min(self._schedules, key=lambda key: self._schedules[key][0])
                if oldest != url:
                    self._schedules.pop(oldest, None)
            return schedule, channels
