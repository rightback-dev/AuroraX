"""User settings, stored as JSON in the per-user config folder.

Bad or missing values never crash the app: unknown keys are dropped, wrong types
and out-of-range numbers fall back to defaults, and a corrupt file is moved
aside (``settings.json.bak``) instead of being overwritten silently.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from aurorax import config
from aurorax.core.download_sort import DOWNLOAD_SORT_DEFAULT, normalize_download_sort
from aurorax.core.models import RepeatMode
from aurorax.storage.fileio import atomic_write_text

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_LIMITS = {
    "volume": (0, 100),
    "seek_step": (1, 120),
    "seek_step_long": (1, 600),
    "window_width": (600, 10_000),
    "window_height": (400, 10_000),
    "overlay_timeout_ms": (800, 15_000),
    "overlay_opacity": (40, 100),
    "mini_width": (340, 800),
    "mini_height": (230, 560),
}
YT_LIMIT_MIN = 1
YT_LIMIT_MAX = 100
YT_LIMIT_DEFAULT = 20
YT_QUALITIES = ("360p", "480p", "720p", "1080p", "best")
YT_QUALITY_DEFAULT = "720p"
_YT_MODES = ("videos", "music", "playlists")
_RADIO_SORTS = ("clickcount", "votes", "bitrate", "name")
_DOWNLOAD_QUALITY_MODES = ("ask", "youtube")
PLAYLIST_IMPORT_MODES = ("append", "replace")
THEME_MODES = ("dark", "light", "system")
MINI_WIDTH_DEFAULT = 340
MINI_HEIGHT_DEFAULT = 230
MINI_MIN_WIDTH = 340
MINI_MIN_HEIGHT = 230
MINI_MAX_WIDTH = 800
MINI_MAX_HEIGHT = 560
MINI_SIZE_PRESETS = (
    (MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT),
    (480, 320),
    (640, 420),
    (MINI_MAX_WIDTH, MINI_MAX_HEIGHT),
)


def clamp_mini_size(width, height, *, screen_w: int | None = None,
                    screen_h: int | None = None) -> tuple[int, int]:
    """Clamp a mini-player size to sensible, screen-aware bounds."""
    try:
        w = int(width)
    except (TypeError, ValueError):
        w = MINI_WIDTH_DEFAULT
    try:
        h = int(height)
    except (TypeError, ValueError):
        h = MINI_HEIGHT_DEFAULT
    max_w = MINI_MAX_WIDTH if screen_w is None else max(MINI_MIN_WIDTH, min(MINI_MAX_WIDTH, int(screen_w)))
    max_h = MINI_MAX_HEIGHT if screen_h is None else max(MINI_MIN_HEIGHT, min(MINI_MAX_HEIGHT, int(screen_h)))
    return (
        max(MINI_MIN_WIDTH, min(max_w, w)),
        max(MINI_MIN_HEIGHT, min(max_h, h)),
    )


@dataclass
class Settings:
    volume: int = 80
    muted: bool = False
    repeat: str = RepeatMode.OFF.value
    shuffle: bool = False
    last_folder: str = ""
    playlist_dir: str = ""
    iptv_playlist: str = ""  # local .m3u/.m3u8 loaded by the TV tab
    scan_subfolders: bool = False
    confirm_exit: bool = True
    confirm_clear_queue: bool = True  # ask before wiping the playlist
    playlist_import_mode: str = "append"  # adding/dropping a playlist: append or replace
    enable_ytdl: bool = False  # let mpv use yt-dlp (YouTube/Twitch links)
    youtube_limit: int = YT_LIMIT_DEFAULT  # default results per YouTube search (1-100)
    youtube_search_mode: str = "videos"  # default YouTube category
    youtube_last_query: str = ""  # remembered between runs
    youtube_remember_query: bool = True  # restore the last YouTube search on launch
    youtube_quality: str = YT_QUALITY_DEFAULT  # YouTube playback quality: 360p..1080p / best
    radio_sort: str = "clickcount"  # Radio Browser ordering: clickcount/votes/bitrate/name
    download_dir: str = ""  # empty -> ~/Downloads/AuroraX
    download_sort: str = DOWNLOAD_SORT_DEFAULT  # custom/newest/oldest/name/folder/size
    download_quality_mode: str = "ask"  # "ask" every time, or reuse youtube_quality
    resume_playback: bool = True  # remember position in local files / YouTube videos
    playback_speed: float = 1.0  # mpv playback speed (0.5x - 2.0x)
    audio_normalize: bool = False  # mpv dynaudnorm filter
    seek_step: int = 5
    seek_step_long: int = 10
    hardware_decoding: bool = True  # mpv hwdec=auto-safe
    show_audio_art: bool = True  # animated artwork for audio-only media
    always_on_top: bool = False
    start_maximized: bool = False
    remember_window_size: bool = True
    overlay_timeout_ms: int = 2600  # fullscreen controls auto-hide delay
    overlay_opacity: int = 90  # fullscreen controls opacity percentage
    window_width: int = 1000
    window_height: int = 600
    mini_width: int = MINI_WIDTH_DEFAULT
    mini_height: int = MINI_HEIGHT_DEFAULT
    theme_mode: str = "dark"  # dark, light or follow the system appearance

    @property
    def repeat_mode(self) -> RepeatMode:
        return RepeatMode(self.repeat)

    @property
    def effective_download_dir(self) -> Path:
        """Folder where downloaded videos are saved (defaults to ~/Downloads/AuroraX).

        With ``AURORAX_HOME`` set, the default lives inside that isolated home so
        tests and probes never clean up or write into the real Downloads folder.
        """
        if self.download_dir.strip():
            return Path(self.download_dir.strip()).expanduser()
        return config.downloads_dir()

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        defaults = cls()
        clean: dict = {}
        for f in fields(cls):
            default = getattr(defaults, f.name)
            value = data.get(f.name, default)
            if isinstance(default, bool):
                valid = isinstance(value, bool)
            elif isinstance(default, int):
                valid = isinstance(value, int) and not isinstance(value, bool)
            elif isinstance(default, float):
                valid = isinstance(value, (int, float)) and not isinstance(value, bool)
                if valid:
                    value = float(value)
            else:
                valid = isinstance(value, type(default))
            if not valid:
                value = default
            if f.name in _LIMITS:
                low, high = _LIMITS[f.name]
                value = max(low, min(high, value))
            clean[f.name] = value
        if clean["repeat"] not in {mode.value for mode in RepeatMode}:
            clean["repeat"] = defaults.repeat
        clean["youtube_limit"] = max(YT_LIMIT_MIN, min(YT_LIMIT_MAX, clean["youtube_limit"]))
        if clean["youtube_search_mode"] == "live":  # legacy Live mode became Playlists
            clean["youtube_search_mode"] = "playlists"
        if clean["youtube_search_mode"] not in _YT_MODES:
            clean["youtube_search_mode"] = defaults.youtube_search_mode
        if clean["youtube_quality"] not in YT_QUALITIES:
            clean["youtube_quality"] = defaults.youtube_quality
        if clean["theme_mode"] not in THEME_MODES:
            clean["theme_mode"] = defaults.theme_mode
        if clean["radio_sort"] not in _RADIO_SORTS:
            clean["radio_sort"] = defaults.radio_sort
        if clean["download_quality_mode"] not in _DOWNLOAD_QUALITY_MODES:
            clean["download_quality_mode"] = defaults.download_quality_mode
        if clean["playlist_import_mode"] not in PLAYLIST_IMPORT_MODES:
            clean["playlist_import_mode"] = defaults.playlist_import_mode
        clean["download_dir"] = clean["download_dir"].strip()[:400]
        clean["download_sort"] = normalize_download_sort(clean["download_sort"])
        clean["playback_speed"] = max(0.5, min(2.0, clean["playback_speed"]))
        clean["youtube_last_query"] = clean["youtube_last_query"].strip()[:200]
        if not clean["youtube_remember_query"]:
            clean["youtube_last_query"] = ""
        return cls(**clean)

    def to_dict(self) -> dict:
        return {"schema": SCHEMA_VERSION, **asdict(self)}


class SettingsStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.settings = Settings()

    def load(self) -> Settings:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.settings
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("Could not read settings (%s); using defaults", exc)
            return self.settings
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("settings root must be an object")
        except ValueError as exc:
            self._quarantine(exc)
            return self.settings
        self.settings = Settings.from_dict(data)
        return self.settings

    def save(self) -> bool:
        try:
            atomic_write_text(self.path, json.dumps(self.settings.to_dict(), indent=2) + "\n")
            return True
        except OSError as exc:
            log.error("Could not save settings: %s", exc)
            return False

    def _quarantine(self, reason: Exception) -> None:
        backup = self.path.with_suffix(self.path.suffix + ".bak")
        log.warning("Settings file is corrupt (%s); moved to %s", reason, backup)
        try:
            os.replace(self.path, backup)
        except OSError:
            pass
