"""Search the public IPTV-org channel repository.

Pure network code (no tkinter, no mpv). The large global index and each
country's M3U are downloaded once per session and cached as ordinary
``MediaItem``s; subsequent filter changes only scan the in-memory list.
"""
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass

from aurorax.core.countries import UnknownCountry, resolve_country
from aurorax.core.models import MediaItem
from aurorax.storage.m3u import parse_m3u_text

log = logging.getLogger(__name__)

_COUNTRIES_API = "https://iptv-org.github.io/api/countries.json"
_INDEX_URL = "https://iptv-org.github.io/iptv/index.m3u"
_COUNTRY_URL = "https://iptv-org.github.io/iptv/countries/{code}.m3u"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AuroraXPlayer/1.1)"}
_TIMEOUT_S = 25.0
_MAX_BYTES = 12_000_000


@dataclass(frozen=True, slots=True)
class IptvSearchResult:
    items: tuple[MediaItem, ...]
    total: int
    source: str  # ISO country code or "all"


class IptvOrg:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[MediaItem, ...]] = {}
        self._countries: list[tuple[str, str]] | None = None

    def search(self, query: str = "", country: str = "", limit: int = 200) -> IptvSearchResult:
        tokens = [token for token in query.casefold().split() if token]
        country_text = country.strip()
        if not tokens and not country_text:
            return IptvSearchResult((), 0, "")

        code: str | None = None
        if country_text:
            entries = self._country_entries()
            code = resolve_country(country_text, entries)
            if code is None:
                raise UnknownCountry(country_text)
            # IPTV-org uses "UK" for the United Kingdom, not ISO "GB".
            if code == "GB" and any(entry_code == "UK" for _name, entry_code in entries):
                code = "UK"

        with self._lock:
            if code:
                key = f"country:{code}"
                cached = self._cache.get(key)
                if cached is None:
                    text = _fetch_country(code)
                    cached = tuple(parse_m3u_text(text).items)
                    self._cache[key] = cached
                source = code
            else:
                key = "index"
                cached = self._cache.get(key)
                if cached is None:
                    text = _fetch_text(_INDEX_URL)
                    cached = tuple(parse_m3u_text(text).items)
                    self._cache[key] = cached
                source = "all"

        if tokens:
            matched = [item for item in cached if _matches(item, tokens)]
        else:
            matched = list(cached)
        total = len(matched)
        capped = max(1, min(int(limit), 500))
        return IptvSearchResult(tuple(matched[:capped]), total, source)

    def _country_entries(self) -> list[tuple[str, str]]:
        with self._lock:
            if self._countries is not None:
                return self._countries
        payload = _fetch_json(_COUNTRIES_API)
        if not isinstance(payload, list):
            raise ValueError("IPTV-org returned unexpected country data")
        entries: list[tuple[str, str]] = []
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            code = str(entry.get("code") or "").strip()
            if name and code:
                entries.append((name, code))
        if not entries:
            raise ValueError("IPTV-org returned no countries")
        with self._lock:
            self._countries = entries
        return entries


def _matches(item: MediaItem, tokens: list[str]) -> bool:
    haystack = f"{item.title} {item.group or ''}".casefold()
    return all(token in haystack for token in tokens)


def _fetch_country(code: str) -> str:
    try:
        return _fetch_text(_COUNTRY_URL.format(code=code.lower()))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UnknownCountry(code) from exc
        raise


def _fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("IPTV-org playlist is unexpectedly large")
    return data.decode("utf-8-sig", "replace")


def _fetch_json(url: str):
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read(1_000_000).decode("utf-8", "replace"))
