"""Pure XMLTV parsing and on-air programme selection.

TV channels advertise their schedule through XMLTV guides (usually gzip'd).
This module turns that XML into lightweight ``Programme`` records and answers
"what is on this channel right now?" without any I/O or network code.

Parsing uses a small purpose-built XMLTV scanner instead of building a DOM:
guides can be 50-100 MB decompressed, and television listings only need a few
tags (programme attributes, title, sub-title, category).  Channel identifiers
are also normalised so playlist ids like ``Rete4.it`` match guide ids such as
``Rete.4.it`` and display names cover channels whose ids changed upstream.
"""
from __future__ import annotations

import calendar
import gzip
import html
import io
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

log = logging.getLogger(__name__)

DEFAULT_WINDOW_BEFORE_S = 2 * 3600  # keep what started up to 2 h ago
DEFAULT_WINDOW_AFTER_S = 12 * 3600  # and what starts within the next 12 h
MAX_TITLE_LEN = 160

_TIME_RE = re.compile(r"^(\d{12,14})(?:\s*([+-])(\d{2}):?(\d{2}))?$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MOVIE_CATEGORIES = frozenset({
    "movie", "movies", "film", "films", "cinema", "feature film", "tv movie",
})
_ENCLOSED_MARK_RE = re.compile(r"[\u2460-\u24ff]")
_QUALITY_TOKENS = frozenset({"hd", "sd", "fhd", "uhd", "hq", "dtt"})
_ALIAS_SUFFIXES = ("television", "italian", "italia", "italy", "tv")
_GENERIC_TITLE_TOKENS = frozenset({
    "tv", "television", "channel", "network", "news", "live", "stream",
})

_TITLE_TAG_RE = re.compile(rb"<title(?:\s[^>]*)?>(.*?)</title>", re.S)
_SUBTITLE_TAG_RE = re.compile(
    rb"<(?:[A-Za-z0-9_.-]+:)?sub-?title(?:\s[^>]*)?>(.*?)</(?:[A-Za-z0-9_.-]+:)?sub-?title>",
    re.S,
)
_CATEGORY_TAG_RE = re.compile(
    rb"<(?:[A-Za-z0-9_.-]+:)?category(?:\s[^>]*)?>(.*?)</(?:[A-Za-z0-9_.-]+:)?category>",
    re.S,
)
_CHANNEL_TAG_RE = re.compile(rb"<channel\b([^>]*)>(.*?)</channel>", re.S)
_DISPLAY_NAME_TAG_RE = re.compile(
    rb"<display-name(?:\s[^>]*)?>(.*?)</display-name>", re.S,
)


@dataclass(frozen=True, slots=True)
class Programme:
    channel: str
    start: float  # epoch seconds (UTC)
    stop: float
    title: str
    subtitle: str = ""
    category: str = ""
    is_movie: bool = False

    @property
    def display_title(self) -> str:
        title = _clean(self.title)
        subtitle = _clean(self.subtitle)
        if subtitle and subtitle.casefold() not in title.casefold():
            return _clamp(f"{title} - {subtitle}")
        return _clamp(title)


def _clean(value: object) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if text and not text.isprintable():
        text = _CONTROL_RE.sub(" ", text)
    return text


def _clamp(text: str, limit: int = MAX_TITLE_LEN) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@lru_cache(maxsize=16384)
def parse_xmltv_time(value: str | None) -> float | None:
    """Parse an XMLTV timestamp (``YYYYMMDDHHMMSS +HHMM``) into epoch seconds."""
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = _TIME_RE.match(text)
    if not match:
        return None
    digits, sign, tz_hours, tz_minutes = match.groups()
    if len(digits) == 12:
        digits += "00"
    try:
        year = int(digits[0:4])
        month = int(digits[4:6])
        day = int(digits[6:8])
        hour = int(digits[8:10])
        minute = int(digits[10:12])
        second = int(digits[12:14])
        # Validate calendar fields without constructing a timezone-aware object.
        datetime(year, month, day)
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            return None
        seconds = calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0))
        if sign is not None:
            offset = int(tz_hours) * 3600 + int(tz_minutes) * 60
            seconds += -offset if sign == "+" else offset
        return float(seconds)
    except (ValueError, OverflowError):
        return None


MAX_XML_BYTES = 192_000_000  # decompressed XMLTV guard (large merged guides ~40 MB)


def _xml_bytes(data: bytes | str) -> bytes:
    if isinstance(data, str):
        return data.encode("utf-8")
    if data[:2] == b"\x1f\x8b":
        # Decompress in one go: streaming gzip through a parser is several
        # times slower for large XMLTV files.
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            raw = stream.read(MAX_XML_BYTES + 1)
        if len(raw) > MAX_XML_BYTES:
            raise ValueError("XMLTV guide is unexpectedly large")
        return raw
    return data


def _fold(value: str) -> str:
    """Case-fold and strip accents/markers so names compare reliably."""
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()


def _text_from_xml(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    cdata_start = text.find("<![CDATA[")
    if cdata_start != -1:
        cdata_end = text.find("]]>", cdata_start + 9)
        if cdata_end != -1:
            text = (
                text[:cdata_start]
                + text[cdata_start + 9 : cdata_end]
                + text[cdata_end + 3 :]
            )
    if "<" in text:
        text = re.sub(r"<[^>]+>", " ", text)
    if "&" in text:
        text = html.unescape(text)
    return text


def _attr_value(attrs: bytes, name: bytes) -> str | None:
    """Read one XML attribute from a tag's attribute bytes."""
    # Fast path for the double-quoted, space-separated attributes used by
    # virtually every XMLTV guide; fall back to the general parser below.
    marker = b" " + name + b'="'
    fast = attrs.find(marker)
    if fast < 0 and attrs.startswith(name + b'="'):
        fast = -1
        start = len(name) + 2
    elif fast >= 0:
        start = fast + len(marker)
    else:
        start = -1
    if start >= 0:
        end = attrs.find(b'"', start)
        if end >= 0:
            text = attrs[start:end].decode("utf-8", "replace")
            if "&" in text:
                text = html.unescape(text)
            return text
    key = name + b"="
    start = 0
    while True:
        index = attrs.find(key, start)
        if index < 0:
            return None
        if index == 0 or attrs[index - 1] in b" \t\r\n":
            break
        start = index + len(key)
    pos = index + len(key)
    while pos < len(attrs) and attrs[pos] in b" \t\r\n":
        pos += 1
    if pos >= len(attrs):
        return None
    quote = attrs[pos : pos + 1]
    if quote in (b'"', b"'"):
        end = attrs.find(quote, pos + 1)
        if end < 0:
            return None
        raw = attrs[pos + 1 : end]
    else:
        end = pos
        while end < len(attrs) and attrs[end] not in b" \t\r\n":
            end += 1
        raw = attrs[pos:end]
    text = raw.decode("utf-8", "replace")
    if "&" in text:
        text = html.unescape(text)
    return text


def _channel_tokens(value: str) -> list[str]:
    folded = _fold(_ENCLOSED_MARK_RE.sub(" ", str(value or "")))
    folded = folded.split("@", 1)[0]
    tokens = [token for token in re.findall(r"[a-z0-9+]+", folded) if token]
    tokens = [token for token in tokens if token not in _QUALITY_TOKENS]
    if tokens and re.fullmatch(r"[a-z]{2}\d+", tokens[-1]):
        # epgshare renames guide files US1 -> US2 and changes the id suffix
        # from ".us" to ".us2"; treat both as the same country marker.
        tokens[-1] = tokens[-1][:2]
    return tokens


@lru_cache(maxsize=8192)
def _channel_keys(value: str) -> tuple[frozenset[str], str]:
    tokens = _channel_tokens(value)
    if not tokens:
        return frozenset(), ""
    primary = "".join(tokens)
    keys = {primary}
    if len(tokens) > 1 and re.fullmatch(r"[a-z]{2}", tokens[-1]):
        body, country = tokens[:-1], tokens[-1]
    else:
        body, country = tokens, ""
    alias: list[str] = []
    for token in body:
        if token in _ALIAS_SUFFIXES:
            # "Giallo.TV.it" and "Giallo.it" are the same channel.
            continue
        for suffix in _ALIAS_SUFFIXES:
            if token.endswith(suffix) and len(token) > len(suffix):
                token = token[: -len(suffix)]
                break
        if token:
            alias.append(token)
    alias_key = "".join(alias) + country if alias else ""
    if alias_key:
        keys.add(alias_key)
    return frozenset(keys), primary


def channel_primary_key(value: str) -> str:
    """The main normalised key (without alias-suffix stripping)."""
    return _channel_keys(str(value or ""))[1]


def channel_match_keys(value: str) -> frozenset[str]:
    """Canonical keys used to match playlist ids with XMLTV channel ids."""
    return _channel_keys(str(value or ""))[0]


@lru_cache(maxsize=8192)
def _title_tokens(value: str) -> tuple[str, ...]:
    cleaned = _ENCLOSED_MARK_RE.sub(" ", str(value or ""))
    tokens = [token for token in re.findall(r"[a-z0-9]+", _fold(cleaned))]
    return tuple(token for token in tokens if token not in _QUALITY_TOKENS)


def _title_score(wanted: tuple[str, ...], candidate: tuple[str, ...]) -> int | None:
    if not wanted or not candidate:
        return None
    if wanted == candidate:
        return 0
    if len(wanted) <= len(candidate):
        shorter, longer = wanted, candidate
    else:
        shorter, longer = candidate, wanted
    if longer[: len(shorter)] != shorter:
        return None
    short_len = sum(len(token) for token in shorter)
    if short_len < 3:
        return None
    # A single short token ("rai", "tv") is too generic to identify a channel
    # by prefix; only accept prefix matches that carry enough context.
    if len(shorter) == 1 and len(shorter[0]) < 4:
        return None
    return (len(longer) - len(shorter)) * 10 + (
        sum(len(token) for token in longer) - short_len
    )


def _channel_set(channel_ids: set[str] | None) -> tuple[frozenset[str], frozenset[str]] | None:
    if channel_ids is None:
        return None
    exact: set[str] = set()
    keys: set[str] = set()
    for channel in channel_ids:
        cleaned = str(channel).strip()
        if not cleaned:
            continue
        exact.add(cleaned.casefold())
        base = cleaned.split("@", 1)[0].strip().casefold()
        if base:
            exact.add(base)
        keys.update(channel_match_keys(cleaned))
    return frozenset(exact), frozenset(keys)


def _channel_matcher(channel_ids: set[str] | None):
    wanted = _channel_set(channel_ids)
    if wanted is None:
        return None
    wanted_exact, wanted_keys = wanted
    cache: dict[str, bool] = {}

    def matches(channel: str) -> bool:
        cached = cache.get(channel)
        if cached is not None:
            return cached
        folded = channel.strip().casefold()
        if folded in wanted_exact or folded.split("@", 1)[0] in wanted_exact:
            result = True
        else:
            result = bool(channel_match_keys(channel) & wanted_keys)
        cache[channel] = result
        return result

    return matches


def _scan_programmes(
    xml: bytes,
    found: dict[str, dict[tuple[float, float, str], Programme]],
    channel_ids: set[str] | None,
    lower: float | None,
    upper: float | None,
) -> None:
    matcher = _channel_matcher(channel_ids)
    open_tag = b"<programme"
    close_tag = b"</programme>"
    pos = 0
    xml_len = len(xml)
    while True:
        start = xml.find(open_tag, pos)
        if start < 0:
            return
        after = start + len(open_tag)
        if after >= xml_len or xml[after : after + 1] not in b" \t\r\n>":
            pos = after
            continue
        tag_end = xml.find(b">", after)
        if tag_end < 0:
            return
        if xml[tag_end - 1 : tag_end] == b"/":
            pos = tag_end + 1
            continue
        block_end = xml.find(close_tag, tag_end + 1)
        if block_end < 0:
            return
        attrs = xml[after:tag_end]
        channel = (_attr_value(attrs, b"channel") or "").strip()
        if channel and (matcher is None or matcher(channel)):
            start_value = parse_xmltv_time(_attr_value(attrs, b"start"))
            stop_value = parse_xmltv_time(_attr_value(attrs, b"stop"))
            if (
                start_value is not None
                and stop_value is not None
                and stop_value > start_value
                and not (lower is not None and stop_value < lower)
                and not (upper is not None and start_value > upper)
            ):
                inner = xml[tag_end + 1 : block_end]
                title_match = _TITLE_TAG_RE.search(inner)
                title = _clean(_text_from_xml(title_match.group(1))) if title_match else ""
                if title:
                    subtitle_match = _SUBTITLE_TAG_RE.search(inner)
                    subtitle = (
                        _clean(_text_from_xml(subtitle_match.group(1)))
                        if subtitle_match else ""
                    )
                    categories = [
                        _clean(_text_from_xml(raw))
                        for raw in _CATEGORY_TAG_RE.findall(inner)
                    ]
                    categories = [category for category in categories if category]
                    category = categories[0] if categories else ""
                    is_movie = any(
                        item.casefold() in _MOVIE_CATEGORIES for item in categories
                    )
                    programme = Programme(
                        channel=channel,
                        start=start_value,
                        stop=stop_value,
                        title=title,
                        subtitle=subtitle,
                        category=category,
                        is_movie=is_movie,
                    )
                    per_channel = found.setdefault(channel, {})
                    key = (programme.start, programme.stop, programme.title)
                    if key not in per_channel:
                        per_channel[key] = programme
        pos = block_end + len(close_tag)


def _finalize_schedule(
    found: dict[str, dict[tuple[float, float, str], Programme]],
) -> dict[str, tuple[Programme, ...]]:
    return {
        channel: tuple(sorted(entries.values(), key=lambda p: (p.start, p.stop)))
        for channel, entries in found.items()
    }


def parse_xmltv(
    data: bytes | str,
    *,
    channel_ids: set[str] | None = None,
    now: float | None = None,
    window_before: float = DEFAULT_WINDOW_BEFORE_S,
    window_after: float = DEFAULT_WINDOW_AFTER_S,
) -> dict[str, tuple[Programme, ...]]:
    """Parse XMLTV data into ``channel -> programmes`` sorted by start time.

    Only programmes overlapping ``[now - window_before, now + window_after]``
    are retained so a large multi-country guide stays inexpensive in memory.
    ``now=None`` disables time filtering. Malformed XML yields an empty result
    rather than raising; EPG data is optional decoration, never playback data.
    """
    lower = None if now is None else now - window_before
    upper = None if now is None else now + window_after
    found: dict[str, dict[tuple[float, float, str], Programme]] = {}
    try:
        raw = _xml_bytes(data)
        _scan_programmes(raw, found, channel_ids, lower, upper)
    except Exception as exc:  # noqa: BLE001 - EPG data is optional decoration
        log.debug("Could not parse XMLTV guide: %s", exc)
        return {}
    return _finalize_schedule(found)


def _scan_channels(raw: bytes) -> dict[str, tuple[str, ...]]:
    channels: dict[str, tuple[str, ...]] = {}
    for match in _CHANNEL_TAG_RE.finditer(raw):
        channel_id = (_attr_value(match.group(1), b"id") or "").strip()
        if not channel_id:
            continue
        names = [
            _clean(_text_from_xml(value))
            for value in _DISPLAY_NAME_TAG_RE.findall(match.group(2))
        ]
        names = [name for name in names if name]
        if channel_id in channels:
            existing = list(channels[channel_id])
            for name in names:
                if name not in existing:
                    existing.append(name)
            names = existing
        channels[channel_id] = tuple(names)
    return channels


def parse_xmltv_channels(data: bytes | str) -> dict[str, tuple[str, ...]]:
    """Return ``channel id -> display names`` from an XMLTV guide."""
    try:
        return _scan_channels(_xml_bytes(data))
    except Exception as exc:  # noqa: BLE001 - optional EPG decoration
        log.debug("Could not read XMLTV channels: %s", exc)
        return {}


def parse_xmltv_document(
    data: bytes | str,
    *,
    now: float | None = None,
    window_before: float = DEFAULT_WINDOW_BEFORE_S,
    window_after: float = DEFAULT_WINDOW_AFTER_S,
) -> tuple[dict[str, tuple[Programme, ...]], dict[str, tuple[str, ...]]]:
    """Parse schedules and channel names in one decompression pass."""
    lower = None if now is None else now - window_before
    upper = None if now is None else now + window_after
    found: dict[str, dict[tuple[float, float, str], Programme]] = {}
    try:
        raw = _xml_bytes(data)
    except Exception as exc:  # noqa: BLE001 - EPG data is optional decoration
        log.debug("Could not open XMLTV guide: %s", exc)
        return {}, {}
    try:
        channels = _scan_channels(raw)
    except Exception as exc:  # noqa: BLE001
        log.debug("Could not read XMLTV channels: %s", exc)
        channels = {}
    try:
        _scan_programmes(raw, found, None, lower, upper)
    except Exception as exc:  # noqa: BLE001
        log.debug("Could not parse XMLTV guide: %s", exc)
        return {}, channels
    return _finalize_schedule(found), channels


def match_channel_id(
    channels: dict[str, tuple[str, ...]],
    channel_id: str | None,
    title: str | None = None,
) -> str | None:
    """Resolve a playlist channel id/title to an XMLTV channel id."""
    cleaned = (channel_id or "").strip()
    if not channels:
        return cleaned or None
    if cleaned:
        if cleaned in channels:
            return cleaned
        folded = cleaned.casefold()
        for guide_id in channels:
            if guide_id.casefold() == folded:
                return guide_id
        wanted_keys = channel_match_keys(cleaned)
        if wanted_keys:
            wanted_primary = channel_primary_key(cleaned)
            matches: list[tuple[tuple[int, int, int, str], str]] = []
            for guide_id in channels:
                if channel_match_keys(guide_id) & wanted_keys:
                    key = (
                        0 if channel_primary_key(guide_id) == wanted_primary else 1,
                        1 if "+" in guide_id else 0,
                        len(guide_id),
                        guide_id,
                    )
                    matches.append((key, guide_id))
            if matches:
                return min(matches)[1]

    wanted_title = _title_tokens(title or "")
    if not wanted_title:
        return cleaned or None

    def best_match(drop_generic: bool) -> tuple[tuple[int, int, int, str], str] | None:
        target = wanted_title
        if drop_generic:
            target = tuple(
                token for token in wanted_title if token not in _GENERIC_TITLE_TOKENS
            )
            if not target:
                return None
        best: tuple[tuple[int, int, int, str], str] | None = None
        for guide_id, names in channels.items():
            candidates = names or (guide_id.replace(".", " "),)
            for name in candidates:
                tokens = _title_tokens(name)
                if drop_generic:
                    tokens = tuple(
                        token for token in tokens if token not in _GENERIC_TITLE_TOKENS
                    )
                score = _title_score(target, tokens)
                if score is None:
                    continue
                key = (score, 1 if "+" in guide_id else 0, len(guide_id), guide_id)
                if best is None or key < best[0]:
                    best = (key, guide_id)
        return best

    match = best_match(drop_generic=False)
    if match is None:
        match = best_match(drop_generic=True)
    if match is not None:
        return match[1]
    return cleaned or None


def lookup_schedule(
    schedule: dict[str, tuple[Programme, ...]], channel_id: str | None,
) -> tuple[Programme, ...]:
    """Find a channel's programmes, tolerating feed-id variations."""
    if not schedule or not channel_id:
        return ()
    candidates = [channel_id.strip()]
    base = channel_id.split("@", 1)[0].strip()
    if base and base not in candidates:
        candidates.append(base)
    for candidate in candidates:
        programmes = schedule.get(candidate)
        if programmes:
            return programmes
    folded = {candidate.casefold() for candidate in candidates}
    for key, programmes in schedule.items():
        if key.strip().casefold() in folded:
            return programmes
    base_folded = base.casefold()
    if base_folded:
        for key, programmes in schedule.items():
            if key.split("@", 1)[0].strip().casefold() == base_folded:
                return programmes
    wanted_keys: set[str] = set()
    wanted_primary: set[str] = set()
    for candidate in candidates:
        wanted_keys.update(channel_match_keys(candidate))
        primary = channel_primary_key(candidate)
        if primary:
            wanted_primary.add(primary)
    if wanted_keys:
        matches: list[tuple[tuple[int, int, int, str], tuple[Programme, ...]]] = []
        for key, programmes in schedule.items():
            if channel_match_keys(key) & wanted_keys:
                rank = (
                    0 if channel_primary_key(key) in wanted_primary else 1,
                    1 if "+" in key else 0,
                    len(key),
                    key,
                )
                matches.append((rank, programmes))
        if matches:
            return min(matches, key=lambda pair: pair[0])[1]
    return ()


def current_programme(
    programmes: tuple[Programme, ...] | list[Programme], now: float | None = None,
) -> Programme | None:
    """Return the programme airing at ``now`` (latest start wins on overlaps)."""
    stamp = time.time() if now is None else now
    active: Programme | None = None
    for programme in programmes:
        if programme.start <= stamp < programme.stop:
            if active is None or programme.start >= active.start:
                active = programme
    return active


def next_programme(
    programmes: tuple[Programme, ...] | list[Programme], now: float | None = None,
) -> Programme | None:
    """Return the earliest programme starting at or after ``now``."""
    stamp = time.time() if now is None else now
    upcoming = [programme for programme in programmes if programme.start >= stamp]
    if not upcoming:
        return None
    return min(upcoming, key=lambda programme: programme.start)
