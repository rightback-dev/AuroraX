"""Application-wide constants and path helpers.

This module has no GUI or mpv imports, so anything can import it safely.
Set the ``AURORAX_HOME`` environment variable to keep *all* user data
(settings, history, logs, default downloads) inside one folder - handy for a
USB stick or tests, and keeping test/probe runs from touching real downloads.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir, user_log_dir

APP_NAME = "AuroraX"
APP_AUTHOR = "RC"
APP_ID = "aurorax-player.v1"  # Windows AppUserModelID (taskbar grouping)
APP_GITHUB = "https://github.com/RC-git-hub/AuroraX-Player"

# One place that decides what counts as media (previously repeated in 4 files).
AUDIO_EXTS = frozenset({".mp3", ".wav", ".flac", ".aac", ".ogg", ".opus", ".m4a"})
VIDEO_EXTS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm"})
MEDIA_EXTS = AUDIO_EXTS | VIDEO_EXTS
PLAYLIST_EXTS = (".m3u", ".m3u8")


# --------------------------------------------------------------------------- #
# Read-only locations that ship with the app
# --------------------------------------------------------------------------- #
def package_dir() -> Path:
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    """Icons, GIFs... Works from source and from a PyInstaller bundle."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "aurorax" / "resources"
    return package_dir() / "resources"


def libs_dir() -> Path:
    """Where a Windows ``libmpv-2.dll`` may be placed (next to the source tree)."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "libs"
    return package_dir().parent / "libs"


# --------------------------------------------------------------------------- #
# Per-user writable locations
# --------------------------------------------------------------------------- #
def _home_override() -> Path | None:
    value = os.environ.get("AURORAX_HOME")
    return Path(value).expanduser() if value else None


def config_dir() -> Path:
    home = _home_override()
    return home / "config" if home else Path(user_config_dir(APP_NAME, appauthor=False))


def data_dir() -> Path:
    home = _home_override()
    return home / "data" if home else Path(user_data_dir(APP_NAME, appauthor=False))


def log_dir() -> Path:
    home = _home_override()
    return home / "logs" if home else Path(user_log_dir(APP_NAME, appauthor=False))


def downloads_dir() -> Path:
    """Default download folder; follows ``AURORAX_HOME`` when it is set."""
    home = _home_override()
    if home is not None:
        return home / "Downloads" / "AuroraX"
    return Path.home() / "Downloads" / "AuroraX"


def ensure_app_dirs() -> None:
    for directory in (config_dir(), data_dir(), log_dir()):
        directory.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# Memory pressure
# --------------------------------------------------------------------------- #
# The app targets small machines (2-core Celeron / 4 GB RAM). When the desktop
# is already busy (Firefox, updates...) optional background work must back off
# instead of pushing the system into swap, which is what makes audio stutter.
_MEMORY_CACHE: tuple[float, int | None] | None = None
_MEMORY_CACHE_TTL = 2.0


def _read_available_memory_mb() -> int | None:
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
        elif sys.platform.startswith("win"):
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys // (1024 * 1024))
        else:
            pages = os.sysconf("SC_AVPHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(pages * page_size // (1024 * 1024))
    except (OSError, ValueError, AttributeError, ImportError):
        return None
    return None


def available_memory_mb() -> int | None:
    """Best-effort free RAM in MB, cached for a couple of seconds.

    Returns ``None`` when the platform cannot report it (then callers should
    behave as if there is plenty of memory).
    """
    global _MEMORY_CACHE
    now = time.monotonic()
    if _MEMORY_CACHE is not None and now - _MEMORY_CACHE[0] < _MEMORY_CACHE_TTL:
        return _MEMORY_CACHE[1]
    value = _read_available_memory_mb()
    _MEMORY_CACHE = (now, value)
    return value


def low_memory(threshold_mb: int = 512) -> bool:
    """True when free RAM is below ``threshold_mb`` (best effort)."""
    value = available_memory_mb()
    return value is not None and value < max(0, int(threshold_mb))
