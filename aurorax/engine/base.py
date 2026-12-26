"""The contract between the app and whatever actually plays media.

The controller only talks to this interface, so it can be tested with a fake
engine, and a different backend (e.g. libVLC) could be dropped in later.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from aurorax.core.models import MediaItem, ResolvedStream


class EngineEventType(Enum):
    LOADED = "loaded"  # the file/stream opened and playback started
    ENDED = "ended"  # reached the natural end (NOT fired for stop() or load())
    ERROR = "error"  # could not open / decode


@dataclass(frozen=True)
class EngineEvent:
    type: EngineEventType
    message: str = ""
    has_video: bool = True  # only meaningful for LOADED; selected real video
    # True when the media contains a real video track even if the engine is
    # currently hiding it (e.g. user-selected audio-only mode sets vid=no, so
    # the track exists but is not selected). ``None`` means unknown/legacy and
    # callers fall back to ``has_video``.
    video_available: bool | None = None


class MediaEngine(Protocol):
    position: float  # seconds; 0.0 when idle
    duration: float | None  # None = unknown or live
    paused: bool

    def load(self, item: MediaItem) -> None: ...
    def load_resolved(self, item: MediaItem, stream: "ResolvedStream") -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def stop(self) -> None: ...
    def seek_absolute(self, seconds: float) -> None: ...
    def seek_relative(self, seconds: float) -> None: ...
    def set_volume(self, volume: int) -> None: ...
    def set_mute(self, muted: bool) -> None: ...
    def set_video_enabled(self, enabled: bool) -> None: ...
    def set_ytdl_enabled(self, enabled: bool) -> None: ...
    def poll_events(self) -> list[EngineEvent]: ...
    def shutdown(self) -> None: ...
