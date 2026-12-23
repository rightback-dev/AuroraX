"""Persist the working playlist so it survives a restart.

Stored as plain JSON in the per-user data folder. Corrupt or partial files are
ignored field-by-field rather than crashing startup.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from aurorax.core.models import MediaItem, MediaKind
from aurorax.storage.fileio import atomic_write_text

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_MAX_ITEMS = 5000


@dataclass(frozen=True, slots=True)
class PlaylistState:
    items: tuple[MediaItem, ...] = ()
    current_uri: str = ""
    position: float = 0.0


def _clean_item(entry) -> MediaItem | None:
    if not isinstance(entry, dict):
        return None
    uri = str(entry.get("uri") or "").strip()
    if not uri:
        return None
    title = str(entry.get("title") or "").strip() or uri
    kind_raw = str(entry.get("kind") or "").strip()
    try:
        kind = MediaKind(kind_raw)
    except ValueError:
        kind = None
    return MediaItem.from_uri(
        uri, title,
        logo=str(entry["logo"]) if entry.get("logo") else None,
        group=str(entry["group"]) if entry.get("group") else None,
        tvg_id=str(entry["tvg_id"]) if entry.get("tvg_id") else None,
        guide_url=str(entry["guide_url"]) if entry.get("guide_url") else None,
        kind=kind,
    )


def load_playlist(path: str | Path) -> PlaylistState:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return PlaylistState()
    if not isinstance(data, dict):
        return PlaylistState()
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        return PlaylistState()
    items = tuple(
        item for raw in raw_items[:_MAX_ITEMS]
        if (item := _clean_item(raw)) is not None
    )
    position = data.get("position", 0.0)
    try:
        position = max(0.0, float(position))
    except (TypeError, ValueError):
        position = 0.0
    return PlaylistState(
        items=items,
        current_uri=str(data.get("current_uri") or ""),
        position=position,
    )


def save_playlist(
    path: str | Path, items, current_uri: str = "", position: float = 0.0,
) -> bool:
    payload = {
        "schema": SCHEMA_VERSION,
        "items": [
            {
                "uri": item.uri, "title": item.title, "kind": item.kind.value,
                "logo": item.logo, "group": item.group,
                "tvg_id": item.tvg_id, "guide_url": item.guide_url,
            }
            for item in list(items)[:_MAX_ITEMS]
        ],
        "current_uri": current_uri or "",
        "position": max(0.0, float(position or 0.0)),
    }
    try:
        atomic_write_text(path, json.dumps(payload, indent=1) + "\n")
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.warning("Could not save working playlist: %s", exc)
        return False
