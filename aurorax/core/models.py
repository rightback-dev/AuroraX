"""Plain data types shared by every layer. No tkinter, no mpv, no I/O."""
from __future__ import annotations

import posixpath
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse

from aurorax.config import AUDIO_EXTS, VIDEO_EXTS


class MediaKind(str, Enum):
    AUDIO = "audio"
    VIDEO = "video"
    UNKNOWN = "unknown"  # e.g. an .m3u8 URL: could be TV or radio; decided at load time


class RepeatMode(str, Enum):
    OFF = "off"
    ALL = "all"
    ONE = "one"


class PlaybackStatus(str, Enum):
    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"


def is_stream_uri(value: str) -> bool:
    """True for http(s)/rtmp/rtsp/... URLs. ``file://`` counts as a local file."""
    lowered = value.lower()
    return "://" in lowered and not lowered.startswith("file://")


def kind_for_suffix(suffix: str) -> MediaKind:
    suffix = suffix.lower()
    if suffix in AUDIO_EXTS:
        return MediaKind.AUDIO
    if suffix in VIDEO_EXTS:
        return MediaKind.VIDEO
    return MediaKind.UNKNOWN


def is_resumable(item: "MediaItem | None", duration: float | None) -> bool:
    """True for on-demand media (local files / YouTube VOD), never live streams.

    A finite duration is required (live HLS/radio has none); IPTV channels
    carrying EPG identifiers and internet-radio audio streams are excluded
    explicitly even if a playlist reports a duration.
    """
    if item is None or duration is None:
        return False
    try:
        seconds = float(duration)
    except (TypeError, ValueError):
        return False
    if not 0 < seconds <= 24 * 3600:
        return False
    if item.tvg_id or item.guide_url:
        return False
    if item.kind is MediaKind.AUDIO and item.is_stream:
        return False
    return True


def kind_for_uri(uri: str) -> MediaKind:
    if is_stream_uri(uri):
        suffix = posixpath.splitext(urlparse(uri).path)[1]
    else:
        suffix = Path(uri).suffix
    return kind_for_suffix(suffix)


def is_radio_stream(item: "MediaItem | None") -> bool:
    """True for internet-radio audio streams (including Radio Browser stations).

    Their station logos are favicons, so they are displayed at their native
    resolution instead of being scaled up to fill the player stage.
    """
    return item is not None and item.kind is MediaKind.AUDIO and item.is_stream


@dataclass(frozen=True, slots=True)
class MediaItem:
    """One playable thing: a local file or a stream URL.

    Replaces the bare path strings that used to be passed around. The optional
    fields carry the metadata found in IPTV playlists (#EXTINF attributes).
    """

    uri: str
    title: str
    kind: MediaKind = MediaKind.UNKNOWN
    logo: str | None = None
    group: str | None = None
    tvg_id: str | None = None
    guide_url: str | None = None  # XMLTV EPG guide matched to this channel

    @property
    def is_stream(self) -> bool:
        return is_stream_uri(self.uri)

    @classmethod
    def from_path(cls, path: str | Path, title: str | None = None) -> "MediaItem":
        p = Path(path)
        return cls(uri=str(p), title=title or p.stem, kind=kind_for_suffix(p.suffix))

    @classmethod
    def from_uri(
        cls,
        uri: str,
        title: str | None = None,
        *,
        logo: str | None = None,
        group: str | None = None,
        tvg_id: str | None = None,
        kind: MediaKind | None = None,
        guide_url: str | None = None,
    ) -> "MediaItem":
        if not title:
            title = uri if is_stream_uri(uri) else Path(uri).stem
        return cls(
            uri, title, kind if kind is not None else kind_for_uri(uri),
            logo, group, tvg_id, guide_url,
        )


@dataclass(frozen=True, slots=True)
class ResolvedStream:
    """Direct media URLs resolved ahead of time (e.g. from yt-dlp).

    ``expires_at`` is an epoch timestamp from the provider's signed URL.
    ``audio_url`` is ``None`` when video and audio are one combined stream.
    """

    video_url: str
    audio_url: str | None = None
    expires_at: float = 0.0
    user_agent: str = ""

    def is_fresh(self, now: float, margin: float = 300.0) -> bool:
        return bool(self.video_url) and self.expires_at > now + margin
