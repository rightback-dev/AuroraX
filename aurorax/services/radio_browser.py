"""Community internet-radio directory (Radio Browser API) with an offline fallback.

Pure HTTP client: no tkinter, no playback. Results are ordinary ``MediaItem``s so
the Radio panel can reuse the shared list view and the controller unchanged.
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

from aurorax.core.countries import UnknownCountry, direct_country_code, resolve_country
from aurorax.core.models import MediaItem, MediaKind

log = logging.getLogger(__name__)

_API = "https://de1.api.radio-browser.info/json/stations/search"
_COUNTRIES_API = "https://de1.api.radio-browser.info/json/countries"

# Allowed Radio Browser ordering keys -> (API order, reverse flag)
RADIO_SORTS: dict[str, tuple[str, bool]] = {
    "clickcount": ("clickcount", True),
    "votes": ("votes", True),
    "bitrate": ("bitrate", True),
    "name": ("name", False),
}

# Known-good SomaFM streams, used when the directory can't be reached.
_FALLBACK: tuple[tuple[str, str, str], ...] = (
    ("Groove Salad", "groovesalad", "Chill"),
    ("Secret Agent", "secretagent", "Lounge"),
    ("Indie Pop Rocks", "indiepop", "Indie"),
    ("Drone Zone", "dronezone", "Ambient"),
    ("Beat Blender", "beatblender", "Electronic"),
    ("Lush", "lush", "Chill"),
    ("Bootliquor", "bootliquor", "Americana"),
    ("Illinois Street Lounge", "illstreet", "Lounge"),
    ("Sonic Universe", "sonicuniverse", "Electronic"),
    ("Metal Detector", "metal", "Metal"),
)


class RadioBrowser:
    def __init__(self) -> None:
        self._countries: list[tuple[str, str]] | None = None

    def search(
        self, query: str = "", country: str = "", limit: int = 60,
        order: str = "clickcount",
    ) -> list[MediaItem]:
        api_order, reverse = RADIO_SORTS.get(order, RADIO_SORTS["clickcount"])
        params: dict[str, str | int] = {
            "hidebroken": "true",
            "order": api_order,
            "reverse": "true" if reverse else "false",
            "limit": max(1, min(int(limit), 200)),
        }
        if query.strip():
            params["name"] = query.strip()
        try:
            if country.strip():
                params["countrycode"] = self._resolve_country(country).lower()
            entries = self._get(params)
            items = [item for item in (self._to_item(entry) for entry in entries) if item is not None]
            if items:
                return items
        except UnknownCountry:
            raise
        except Exception as exc:  # noqa: BLE001 - offline is a normal state here
            log.debug("Radio Browser lookup failed: %s", exc)
        return self._fallback(query, limit)

    # ---------------------------------------------------------------- internals
    def _resolve_country(self, country: str) -> str:
        direct = direct_country_code(country)
        if direct:
            return direct
        entries = self._country_entries()
        code = resolve_country(country, entries)
        if code is None:
            raise UnknownCountry(country)
        return code

    def _country_entries(self) -> list[tuple[str, str]]:
        if self._countries is not None:
            return self._countries
        payload = self._get_url(_COUNTRIES_API)
        if not isinstance(payload, list):
            raise ValueError("unexpected response from radio directory")
        entries: list[tuple[str, str]] = []
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            code = str(entry.get("iso_3166_1") or "").strip()
            if name and code:
                entries.append((name, code))
        if not entries:
            raise ValueError("radio directory returned no countries")
        self._countries = entries
        return entries

    def _get(self, params: dict) -> list[dict]:
        url = f"{_API}?{urllib.parse.urlencode(params)}"
        payload = self._get_url(url, max_bytes=2_000_000)
        if not isinstance(payload, list):
            raise ValueError("unexpected response from radio directory")
        return payload

    @staticmethod
    def _get_url(url: str, *, max_bytes: int = 500_000):
        request = urllib.request.Request(url, headers={"User-Agent": "AuroraX-Player/1.1"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read(max_bytes).decode("utf-8", "replace"))

    @staticmethod
    def _to_item(entry: dict) -> MediaItem | None:
        uri = str(entry.get("url_resolved") or entry.get("url") or "").strip()
        if not uri:
            return None
        title = str(entry.get("name") or uri).strip() or uri
        group = str(entry.get("country") or "").strip() or None
        tags = entry.get("tags") or ""
        if tags:
            group = f"{group} · {tags}" if group else str(tags).strip()
        return MediaItem.from_uri(
            uri,
            title,
            logo=str(entry["favicon"]).strip() or None if entry.get("favicon") else None,
            group=group,
            tvg_id=str(entry["stationuuid"]) if entry.get("stationuuid") else None,
            kind=MediaKind.AUDIO,
        )

    @staticmethod
    def _fallback(query: str, limit: int) -> list[MediaItem]:
        needle = query.strip().lower()
        items = [
            MediaItem.from_uri(
                f"https://ice1.somafm.com/{station}-128-mp3",
                title,
                group=group,
                kind=MediaKind.AUDIO,
            )
            for title, station, group in _FALLBACK
        ]
        if needle:
            items = [item for item in items if needle in item.title.lower() or needle in (item.group or "").lower()]
        return items[:limit]
