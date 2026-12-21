"""Reading and writing M3U / M3U8 playlists.

The old parser threw away every ``#`` line, so titles, logos and groups from
IPTV lists were lost. This one keeps them, tells you what it skipped and why,
and resolves relative paths against the playlist's own folder.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from aurorax.core.models import MediaItem, is_stream_uri
from aurorax.storage.fileio import atomic_write_text, read_text_lenient

_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')
_EXTINF_RE = re.compile(r"^#EXTINF:\s*(-?\d+(?:\.\d+)?)\s*(.*)$", re.IGNORECASE)
_GUIDE_SPLIT_RE = re.compile(r"[\s,]+")
_TVG_COUNTRY_RE = re.compile(r"\.([A-Za-z]{2})(?:@|$)")


@dataclass
class ParseResult:
    items: list[MediaItem] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (entry, reason)
    guide_urls: list[str] = field(default_factory=list)  # XMLTV EPG URLs from #EXTM3U

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)


# --------------------------------------------------------------------- reading
def parse_m3u_text(text: str, base_dir: Path | None = None) -> ParseResult:
    result = ParseResult()
    title: str | None = None
    attrs: dict[str, str] = {}
    group_hint: str | None = None

    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue

        if line.startswith("#"):
            upper = line.upper()
            if upper.startswith("#EXTM3U"):
                _collect_guide_urls(line, result.guide_urls)
                continue
            match = _EXTINF_RE.match(line)
            if match:
                rest = match.group(2)
                attrs = dict(_ATTR_RE.findall(rest))
                remainder = _ATTR_RE.sub("", rest)
                title = remainder.split(",", 1)[1].strip() if "," in remainder else remainder.strip()
            elif upper.startswith("#EXTGRP:"):
                group_hint = line.split(":", 1)[1].strip() or None
            continue  # every other tag (#EXTVLCOPT, ...) is ignored

        uri = _resolve_entry(line, base_dir)
        if uri is None:
            result.skipped.append((line, "file not found"))
        else:
            tvg_id = attrs.get("tvg-id") or None
            is_stream = is_stream_uri(uri)
            guide_url = (
                match_guide_url(result.guide_urls, tvg_id) if is_stream else None
            )
            result.items.append(
                MediaItem.from_uri(
                    uri,
                    title or None,
                    logo=attrs.get("tvg-logo") or None,
                    group=attrs.get("group-title") or group_hint,
                    tvg_id=tvg_id,
                    guide_url=guide_url,
                )
            )
        title, attrs, group_hint = None, {}, None
    return result


def _collect_guide_urls(header: str, target: list[str]) -> None:
    """Read ``x-tvg-url`` / ``url-tvg`` guide links from an ``#EXTM3U`` line."""
    for key, value in _ATTR_RE.findall(header):
        if key.casefold() not in ("x-tvg-url", "url-tvg"):
            continue
        for candidate in _GUIDE_SPLIT_RE.split(value.strip()):
            url = candidate.strip().strip('"\'')
            if url and url not in target:
                target.append(url)


def match_guide_url(guide_urls: Sequence[str], tvg_id: str | None) -> str | None:
    """Pick the most likely XMLTV guide URL for a channel.

    A playlist with a single global guide (e.g. IPTV-org) uses it for every
    stream. Playlists carrying many regional guides are matched by the
    channel's ``tvg-id`` country suffix (``.it``, ``.us``, ...).
    """
    urls = [url for url in guide_urls if url]
    if not urls:
        return None
    if len(urls) == 1:
        return urls[0]
    if not tvg_id:
        return None
    match = _TVG_COUNTRY_RE.search(tvg_id.strip())
    if not match:
        return None
    code = match.group(1).casefold()
    if code == "gb":
        code = "uk"
    for url in urls:
        stem = urlparse(url).path.rsplit("/", 1)[-1].casefold()
        tokens = re.findall(r"[a-z0-9]+", stem)
        for token in tokens:
            token_match = re.fullmatch(r"([a-z]{2})(?:\d+)?", token)
            if token_match and token_match.group(1) == code:
                return url
    return None


def parse_m3u_file(path: str | Path) -> ParseResult:
    path = Path(path)
    return parse_m3u_text(read_text_lenient(path), base_dir=path.parent)


def _resolve_entry(entry: str, base_dir: Path | None) -> str | None:
    """Return a playable URI, or None if it points at a file that doesn't exist."""
    if is_stream_uri(entry):
        return entry
    if entry.lower().startswith("file://"):
        path = Path(url2pathname(unquote(urlparse(entry).path)))
    else:
        path = Path(entry.replace("\\", "/"))
        if not path.is_absolute() and base_dir is not None:
            path = base_dir / path
    try:
        return str(path.resolve()) if path.is_file() else None
    except OSError:
        return None


# --------------------------------------------------------------------- writing
def serialize_m3u(items: Iterable[MediaItem], base_dir: Path | None = None) -> str:
    item_list = list(items)
    guides: list[str] = []
    for item in item_list:
        url = (item.guide_url or "").strip()
        if url and url not in guides:
            guides.append(url)
    header = "#EXTM3U"
    if guides:
        header += f' x-tvg-url="{",".join(guides)}"'
    lines = [header]
    lines.extend(_entry_lines(item_list, base_dir))
    return "\n".join(lines) + "\n"


def write_m3u(path: str | Path, items: Sequence[MediaItem]) -> None:
    path = Path(path)
    atomic_write_text(path, serialize_m3u(items, path.parent))


def append_items(path: str | Path, items: Sequence[MediaItem]) -> None:
    """Add entries to an existing playlist (or start one), keeping what's there."""
    path = Path(path)
    existing = read_text_lenient(path) if path.exists() else ""
    if not existing.strip():
        existing = "#EXTM3U\n"
    elif not existing.endswith("\n"):
        existing += "\n"
    addition = "\n".join(_entry_lines(items, path.parent)) + "\n"
    atomic_write_text(path, existing + addition)


def _entry_lines(items: Iterable[MediaItem], base_dir: Path | None) -> list[str]:
    lines: list[str] = []
    for item in items:
        attrs = ""
        for key, value in (("tvg-id", item.tvg_id), ("tvg-logo", item.logo), ("group-title", item.group)):
            if value:
                attrs += f' {key}="{value.replace(chr(34), chr(39))}"'
        title = " ".join(item.title.split()) or item.uri
        lines.append(f"#EXTINF:-1{attrs},{title}")
        lines.append(_entry_for(item, base_dir))
    return lines


def _entry_for(item: MediaItem, base_dir: Path | None) -> str:
    """Streams stay as they are; local files become relative when possible."""
    if item.is_stream:
        return item.uri
    absolute = os.path.abspath(item.uri)
    if base_dir is not None:
        try:
            return Path(os.path.relpath(absolute, base_dir)).as_posix()
        except ValueError:  # different drive on Windows
            pass
    return Path(absolute).as_posix()
