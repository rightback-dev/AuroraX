"""Pure helpers for turning player metadata into a now-playing title.

Radio streams usually publish the current song as an ICY ``icy-title`` tag
(also seen as ``StreamTitle``); some TV/HLS streams expose a programme title
in ``title``. The helpers here normalise that data so the engine and controller
never have to care which key a given stream used.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlparse

_MAX_TITLE_LEN = 160
_PLACEHOLDERS = frozenset({"", "unknown", "n/a", "none", "-"})

_YT_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
})


def resume_key(uri: str) -> str:
    """Canonical identity for remembering playback position.

    YouTube links pointing at the same video (``youtu.be/ID``,
    ``youtube.com/watch?v=ID``, ``/embed/ID``, ``/shorts/ID``) share one resume
    point; every other URI is returned trimmed as-is.
    """
    value = (uri or "").strip()
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return value
    video_id = ""
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/", 1)[0]
    elif host in _YT_HOSTS or host.endswith(".youtube.com"):
        parts = parsed.path.split("/")
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) >= 3 and parts[1] in ("embed", "shorts", "live", "v"):
            video_id = parts[2]
    return f"youtube:{video_id}" if video_id else value


def _to_text(value: Any) -> str:
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - metadata must never break playback
            return ""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _tilde_metadata_title(text: str) -> str:
    """Decode Radio 105-style tilde-delimited ICY metadata.

    Their streams send ``Title~Artist~~Year~ISRC~Seconds~Start~End~Station~…``
    in ``icy-title``. Showing the raw tag (or searching for it) is unreadable;
    the first two fields carry the actual song. Empty leading fields (e.g. the
    Trap feed) mean no song is currently published.
    """
    parts = [part.strip(" -–—|") for part in text.split("~")]
    title = parts[0] if parts else ""
    artist = parts[1] if len(parts) > 1 else ""
    if artist and title:
        if artist.casefold() in title.casefold():
            return title
        return f"{artist} - {title}"
    return title or artist


def clean_stream_title(value: Any) -> str:
    """Normalise one metadata string, or return ``""`` for noise/placeholders."""
    text = _to_text(value)
    # Drop null bytes and turn other control characters into spaces so a
    # malformed ICY tag cannot break Tk rendering.
    text = "".join(ch if ord(ch) >= 32 else " " for ch in text)
    text = " ".join(text.split()).strip(" -–—|")
    if text.count("~") >= 5:
        text = _tilde_metadata_title(text)
    if text.casefold() in _PLACEHOLDERS:
        return ""
    return text[:_MAX_TITLE_LEN].rstrip()


def track_search_query(
    stream_title: str = "",
    item_title: str = "",
    *,
    is_audio: bool = False,
) -> str:
    """Build a YouTube search query for the currently playing track.

    Live stream metadata (ICY ``Artist - Song`` / ``Song - Artist``, station
    song providers or EPG programme metadata) is used for both radio and TV
    streams, so a music channel such as RTL 102.5 can be searched while it is
    playing. When there is no live metadata, only audio playback falls back to
    its item title; video/TV channel names are never mistaken for a song.
    """
    live = clean_stream_title(stream_title)
    if live:
        return live
    if not is_audio:
        return ""
    return clean_stream_title(item_title)


def extract_stream_title(metadata: Any) -> str:
    """Return the best current programme/song title from mpv's metadata dict."""
    if not isinstance(metadata, dict):
        return ""
    fields: dict[str, str] = {}
    for key, value in metadata.items():
        name = _to_text(key).strip().casefold()
        text = clean_stream_title(value)
        if name and text:
            fields[name] = text

    # ICY/Shoutcast tags carry the full "Artist - Song" line already.
    for key in ("icy-title", "icy_title", "streamtitle", "stream_title"):
        candidate = fields.get(key)
        if candidate:
            return candidate

    artist = fields.get("artist", "")
    title = fields.get("title", "")
    if artist and title:
        if artist.casefold() in title.casefold():
            return title
        return clean_stream_title(f"{artist} - {title}")
    for key in ("title", "program-title", "programme-title", "epg-title", "media-title"):
        candidate = fields.get(key)
        if candidate:
            return candidate
    return artist


# --------------------------------------------------------------------------
# Embedded stream metadata (RTL 102.5 puts a JSON ``songInfo`` object in an
# ID3 TEXT frame at the start of each HLS segment; some streams wrap it in
# MPEG-TS packets). Parsing this here keeps the network probe in services/.
# --------------------------------------------------------------------------
def _syncsafe_int(raw: bytes) -> int:
    if len(raw) != 4:
        return 0
    return (
        ((raw[0] & 0x7F) << 21)
        | ((raw[1] & 0x7F) << 14)
        | ((raw[2] & 0x7F) << 7)
        | (raw[3] & 0x7F)
    )


def _decode_id3_text(payload: bytes) -> str:
    if not payload:
        return ""
    encoding = payload[0]
    raw = payload[1:]
    try:
        if encoding == 0:
            text = raw.decode("latin-1", "replace")
        elif encoding == 1:
            text = raw.decode("utf-16", "replace")
        elif encoding == 2:
            text = raw.decode("utf-16-be", "replace")
        else:
            text = raw.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - malformed tags are ignored
        return ""
    return text.replace("\x00", " ").strip()


def _id3_text_frames(data: bytes) -> list[str]:
    """Extract text-frame payloads from every ID3v2 tag found in ``data``."""
    results: list[str] = []
    pos = 0
    while True:
        index = data.find(b"ID3", pos)
        if index < 0 or index + 10 > len(data):
            break
        pos = index + 3
        version = data[index + 3]
        if version not in (2, 3, 4) or data[index + 4] == 0xFF:
            continue
        flags = data[index + 5]
        size = _syncsafe_int(data[index + 6:index + 10])
        if size <= 0 or index + 10 + size > len(data):
            continue
        body = data[index + 10:index + 10 + size]
        cursor = 0
        if flags & 0x40 and len(body) >= 4:  # extended header
            if version == 4:
                cursor += _syncsafe_int(body[:4])
            else:
                cursor += int.from_bytes(body[:4], "big") + 4
        while cursor + 10 <= len(body):
            frame_id = body[cursor:cursor + 4]
            if frame_id == b"\x00\x00\x00\x00" or not frame_id.strip(b"\x00"):
                break
            if version == 4:
                frame_size = _syncsafe_int(body[cursor + 4:cursor + 8])
            else:
                frame_size = int.from_bytes(body[cursor + 4:cursor + 8], "big")
            if frame_size <= 0 or cursor + 10 + frame_size > len(body):
                break
            if frame_id in (b"TEXT", b"TXXX"):
                text = _decode_id3_text(body[cursor + 10:cursor + 10 + frame_size])
                if text:
                    results.append(text)
            cursor += 10 + frame_size
    return results


def _ts_payload(data: bytes) -> bytes:
    """Reassemble PES payload from 188-byte MPEG-TS packets (best effort)."""
    if len(data) < 188 or data[0] != 0x47:
        return b""
    if len(data) >= 376 and data[188] != 0x47:
        return b""
    out = bytearray()
    for offset in range(0, len(data) - 187, 188):
        packet = data[offset:offset + 188]
        if packet[0] != 0x47:
            break
        adaptation = (packet[3] >> 4) & 0x03
        cursor = 4
        if adaptation in (2, 3):
            if cursor >= 188:
                continue
            cursor += 1 + packet[cursor]
        if adaptation in (1, 3) and cursor < 188:
            out.extend(packet[cursor:])
    return bytes(out)


def _title_from_song_info(payload: str) -> str:
    start = payload.find("{")
    if start < 0:
        return ""
    try:
        data = json.loads(payload[start:])
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    song_info = data.get("songInfo", data)
    if not isinstance(song_info, dict):
        return ""
    present = song_info.get("present")
    if isinstance(present, dict):
        category = _to_text(present.get("class")).casefold()
        artist = clean_stream_title(present.get("mus_art_name") or present.get("artist"))
        song = clean_stream_title(present.get("mus_sng_title") or present.get("title"))
        if song and (not category or category == "music"):
            if artist and artist.casefold() not in song.casefold():
                return clean_stream_title(f"{artist} - {song}")
            return song
        if song and artist and category not in ("commercial", "advert", "advertising"):
            return clean_stream_title(f"{artist} - {song}")
    show = song_info.get("show")
    if isinstance(show, dict):
        programme = clean_stream_title(show.get("program") or show.get("prg_title"))
        if programme:
            return programme
    # Generic {artist, title} payloads from other station embeds.
    artist = clean_stream_title(song_info.get("artist"))
    song = clean_stream_title(song_info.get("title"))
    if artist and song and artist.casefold() not in song.casefold():
        return clean_stream_title(f"{artist} - {song}")
    return song or artist


def extract_embedded_title(data: bytes) -> str:
    """Return song/programme info embedded in an HLS segment's ID3 TEXT frame.

    Handles raw ID3-prefixed AAC segments as well as MPEG-TS segments whose
    PES packets carry the ID3 tag. Returns ``""`` when nothing useful is found.
    """
    if not data:
        return ""
    candidates = [data]
    payload = _ts_payload(data)
    if payload and payload != data:
        candidates.append(payload)
    for candidate in candidates:
        for text in _id3_text_frames(candidate):
            if "songInfo" in text or text.lstrip().startswith("{"):
                title = _title_from_song_info(text)
                if title:
                    return title
    return ""
