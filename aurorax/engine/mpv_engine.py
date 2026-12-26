"""mpv (libmpv) implementation of ``MediaEngine``.

Why it looks like this
----------------------
* mpv calls our callbacks from *its own thread*, and Tkinter is not thread-safe.
  So callbacks only store numbers / push a small event into a thread-safe queue;
  the UI thread collects them with ``poll_events()``.
* Position, duration and pause are cached via property observers, so the UI can
  read them for free instead of asking mpv 6x per second.
* "Track ended" is a real event (reason=EOF). The old code guessed it from
  ``duration - position < 0.1`` in a timer and wiped the playlist when mpv was idle.
"""
from __future__ import annotations

import logging
import os
import posixpath
import queue
from typing import Any
from urllib.parse import urlparse

from aurorax.config import available_memory_mb, libs_dir
from aurorax.core.metadata import extract_stream_title
from aurorax.core.models import MediaItem, MediaKind, ResolvedStream
from aurorax.engine.base import EngineEvent, EngineEventType
from aurorax.services.ytdlp import (
    is_youtube_url,
    normalize_youtube_quality,
    youtube_ytdl_raw_options,
    ytdl_format_for_quality,
    ytdlp_executable,
)

log = logging.getLogger(__name__)

# mpv_end_file_reason values (from libmpv's client.h)
_END_EOF = 0
_END_ERROR = 4

# Default YouTube quality is 720p H.264 (+AAC). Prefer H.264 DASH so VAAPI
# hardware decoding and the GPU can keep up; fall back to a combined/muxed
# format for live streams. Avoid VOD HLS combined streams (itag 95 etc.)
# because ffmpeg gets 403 on their segments in mpv. The user can change this
# in YouTube settings / the YouTube tab (360p, 480p, 720p, 1080p, Best).
_YTDL_FORMAT = ytdl_format_for_quality()

# Direct media / live-stream URLs mpv can open without yt-dlp. Letting the
# yt-dlp hook loose on IPTV HLS links made it try to download the playlist as a
# webpage and report errors (e.g. "youtube-dl failed") instead of playing them.
_DIRECT_STREAM_SUFFIXES = frozenset({
    ".m3u8", ".m3u", ".mpd", ".ts", ".ism", ".isml", ".f4m", ".flv",
    ".mp4", ".mkv", ".webm", ".mov", ".avi",
    ".mp3", ".aac", ".m4a", ".ogg", ".opus", ".flac", ".wav",
})

# Fallback texts if mpv's own log line has not arrived yet (mpv_error codes).
_ERROR_TEXT = {
    -13: "The file or stream could not be opened.",
    -14: "The audio output could not be started.",
    -15: "The video output could not be started.",
    -16: "There is nothing to play in this file.",
    -17: "Unknown or unsupported file format.",
    -18: "This media type is not supported.",
}


class MpvEngineError(RuntimeError):
    """libmpv is missing or could not be started."""


def _prepare_library_search_path() -> None:
    """On Windows, let python-mpv find a libmpv-2.dll placed in ./libs."""
    if os.name != "nt":
        return
    folder = libs_dir()
    if folder.is_dir():
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(folder))


class MpvEngine:
    def __init__(
        self,
        window_id: int | None,
        *,
        volume: int = 80,
        muted: bool = False,
        enable_ytdl: bool = False,
        youtube_quality: str = "720p",
        hardware_decoding: bool = True,
        speed: float = 1.0,
        audio_normalize: bool = False,
        headless: bool = False,
    ) -> None:
        _prepare_library_search_path()
        try:
            import mpv  # imported late so a missing libmpv gives a clear message
        except (ImportError, OSError) as exc:
            raise MpvEngineError(
                "libmpv could not be loaded.\n\n"
                "Linux:   sudo apt install libmpv2   (older systems: libmpv1)\n"
                "macOS:   brew install mpv\n"
                "Windows: put libmpv-2.dll into the 'libs' folder next to the app.\n\n"
                f"Details: {exc}"
            ) from exc

        self.position: float = 0.0
        self.duration: float | None = None
        self.paused: bool = False
        # Current programme/song title reported by a radio/TV stream through
        # its metadata. Updated on mpv's thread (plain string assignment is
        # atomic); the controller reads and cleans it on the UI thread.
        self.stream_title: str = ""
        self._loaded = False
        self._events: "queue.SimpleQueue[EngineEvent]" = queue.SimpleQueue()
        self._last_error_log = ""
        self._ytdl_enabled = bool(enable_ytdl)
        self._ytdl_quality = normalize_youtube_quality(youtube_quality)
        self._current_item: MediaItem | None = None

        threads = max(1, min(4, os.cpu_count() or 2))
        # A 4 GB machine running a browser has very little headroom; keep mpv's
        # demuxer cache modest (32 MB is still ~1-2 minutes of 720p) and shrink
        # it further when RAM is already tight. The old 64 MB + 16 MB back
        # buffer could push the desktop into swap, which breaks audio.
        available = available_memory_mb()
        tight = available is not None and available < 1024
        cache_mb = 16 if tight else 32
        back_mb = 4 if tight else 8
        readahead = 8.0 if tight else 15.0
        options: dict[str, Any] = dict(
            idle=True,
            osc=False,  # hide mpv's own on-screen controls
            input_default_bindings=False,  # our shortcuts live in Tk, not mpv
            input_vo_keyboard=False,
            cursor_autohide="no",  # keep the pointer usable over the video
            ytdl=enable_ytdl,
            ytdl_format=ytdl_format_for_quality(self._ytdl_quality),
            # Pass the same single YouTube client as our direct resolver so
            # yt-dlp does not mix formats from different clients in mpv's EDL.
            ytdl_raw_options=youtube_ytdl_raw_options(),
            volume=max(0, min(100, volume)),
            mute=muted,
            # Keep audio as the clock master and allow dropping late video
            # frames instead of letting sound run ahead of the picture.
            video_sync="audio",
            framedrop="decoder+vo",
            vd_lavc_threads=threads,
            ad_lavc_threads=1,
            # Keep network buffering useful but friendly to a 4 GB machine.
            cache="auto",
            cache_pause="yes",  # wait for data instead of underrunning audio
            demuxer_max_bytes=cache_mb * 1024 * 1024,
            demuxer_max_back_bytes=back_mb * 1024 * 1024,
            demuxer_readahead_secs=readahead,
            # A slightly deeper audio buffer rides out CPU spikes (Firefox
            # opening, background updates) instead of clicking/dropping out.
            audio_buffer=0.5,
            speed=max(0.5, min(2.0, float(speed or 1.0))),
            af="lavfi=[dynaudnorm]" if audio_normalize else "",
        )
        if window_id is not None:
            options["wid"] = str(window_id)
        # Always point mpv's ytdl hook at the newest yt-dlp we can find; the
        # system one may be old enough that YouTube answers 403, which shows up
        # as "No video or audio streams selected". This must be set even when
        # YouTube starts disabled, because the user can enable it at runtime
        # from the YouTube tab (``ytdl=no`` keeps the hook dormant until then).
        ytdl = ytdlp_executable()
        if ytdl and "," not in ytdl and "=" not in ytdl:
            options["script_opts"] = f"ytdl_hook-ytdl_path={ytdl}"
        if headless:  # used by the tests: no window, no sound device
            options.update(vo="null", ao="null")
        else:
            # The plain gpu renderer is lighter than gpu-next on old Intel GPUs;
            # auto-safe uses VAAPI hardware decoding when the driver supports it.
            options.update(
                vo="gpu",
                hwdec="auto-safe" if hardware_decoding else "no",
            )

        try:
            self._mpv = mpv.MPV(log_handler=self._on_log, loglevel="warn", **options)
        except Exception as exc:  # noqa: BLE001 - python-mpv raises several types
            raise MpvEngineError(f"mpv could not be started: {exc}") from exc

        self._mpv.observe_property("time-pos", self._on_time_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("pause", self._on_pause)
        self._mpv.observe_property("metadata", self._on_metadata)
        self._mpv.register_event_callback(self._on_event)
        try:
            self._default_user_agent = self._mpv["user-agent"]
        except Exception:  # noqa: BLE001 - older libmpv may not expose it
            self._default_user_agent = None

    # ---------------------------------------------------------------- commands
    def _reset_for_load(self, item: MediaItem) -> None:
        self._drain_events()  # events of the previous item are stale now
        self.position, self.duration, self.paused = 0.0, None, False
        self.stream_title = ""
        self._last_error_log = ""
        self._loaded = True
        self.set_video_enabled(item.kind is not MediaKind.AUDIO)
        self._mpv.pause = False

    def _set_user_agent(self, value: str | None) -> None:
        if value is None:
            return
        try:
            self._mpv["user-agent"] = value
        except Exception:  # noqa: BLE001 - a UA is only a compatibility hint
            log.debug("could not set mpv user-agent", exc_info=True)

    def _should_use_ytdl(self, item: MediaItem | None) -> bool:
        """True only when mpv's yt-dlp hook is useful for this item."""
        if not self._ytdl_enabled or item is None or not item.is_stream:
            return False
        if is_youtube_url(item.uri):
            return True
        if item.kind is MediaKind.AUDIO:
            return False
        try:
            suffix = posixpath.splitext(urlparse(item.uri).path)[1].lower()
        except ValueError:
            return True
        return suffix not in _DIRECT_STREAM_SUFFIXES

    def load(self, item: MediaItem) -> None:
        self._reset_for_load(item)
        self._current_item = item
        # If the previous item used a prefetched direct stream, restore the
        # default UA and set the yt-dlp hook per item: web pages/YouTube need
        # it, while IPTV/radio direct streams must bypass it.
        self._set_user_agent(self._default_user_agent)
        try:
            self._mpv["ytdl"] = "yes" if self._should_use_ytdl(item) else "no"
        except Exception:  # noqa: BLE001
            log.debug("could not reset mpv ytdl option", exc_info=True)
        self._mpv.play(item.uri)

    def load_resolved(self, item: MediaItem, stream: ResolvedStream) -> None:
        """Play direct video/audio URLs resolved ahead of time by yt-dlp.

        The yt-dlp hook is disabled for this file so mpv fetches the signed
        googlevideo URLs directly instead of resolving the page a second time.
        """
        self._reset_for_load(item)
        self._current_item = item
        self._set_user_agent(stream.user_agent or None)
        options: dict[str, Any] = {"ytdl": "no"}
        if stream.audio_url:
            options["audio-file"] = stream.audio_url
        try:
            self._mpv.loadfile(stream.video_url, mode="replace", **options)
        except Exception:
            log.exception("could not start prefetched stream; falling back")
            self.load(item)

    def pause(self) -> None:
        if self._loaded:
            self._mpv.pause = True

    def resume(self) -> None:
        if self._loaded:
            self._mpv.pause = False

    def stop(self) -> None:
        self._loaded = False
        self._current_item = None
        self.position, self.duration, self.paused = 0.0, None, False
        self.stream_title = ""
        self._mpv.stop()

    def seek_absolute(self, seconds: float) -> None:
        if self._loaded:
            self._mpv.seek(max(0.0, seconds), reference="absolute")

    def seek_relative(self, seconds: float) -> None:
        if self._loaded:
            self._mpv.seek(seconds, reference="relative")

    def set_volume(self, volume: int) -> None:
        self._mpv.volume = max(0, min(100, int(volume)))

    def set_mute(self, muted: bool) -> None:
        self._mpv.mute = bool(muted)

    def set_video_enabled(self, enabled: bool) -> None:
        self._mpv["vid"] = "auto" if enabled else "no"

    def set_speed(self, speed: float) -> None:
        self._mpv.speed = max(0.5, min(2.0, float(speed)))

    def set_audio_normalize(self, enabled: bool) -> None:
        try:
            self._mpv["af"] = "lavfi=[dynaudnorm]" if enabled else ""
        except Exception:  # noqa: BLE001 - older libmpv without dynaudnorm
            log.debug("could not toggle audio normalization", exc_info=True)

    def set_ytdl_enabled(self, enabled: bool) -> None:
        self._ytdl_enabled = bool(enabled)
        if self._mpv is not None:
            self._mpv["ytdl"] = "yes" if self._should_use_ytdl(self._current_item) else "no"

    def set_ytdl_quality(self, quality: str) -> None:
        """Change the yt-dlp quality cap for the next YouTube load."""
        self._ytdl_quality = normalize_youtube_quality(quality)
        if self._mpv is None:
            return
        try:
            self._mpv["ytdl-format"] = ytdl_format_for_quality(self._ytdl_quality)
        except Exception:  # noqa: BLE001 - older libmpv may reject runtime changes
            log.debug("could not change YouTube quality at runtime", exc_info=True)

    def set_hardware_decoding(self, enabled: bool) -> None:
        """Switch mpv between VAAPI auto-safe and software decoding at runtime."""
        if self._mpv is None:
            return
        try:
            self._mpv["hwdec"] = "auto-safe" if enabled else "no"
        except Exception:  # noqa: BLE001 - older libmpv may reject runtime changes
            log.debug("could not change hwdec at runtime", exc_info=True)

    def poll_events(self) -> list[EngineEvent]:
        events: list[EngineEvent] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events

    def shutdown(self) -> None:
        mpv_instance, self._mpv = self._mpv, None
        if mpv_instance is not None:
            try:
                mpv_instance.stop()
            except Exception:  # noqa: BLE001 - stop playback before terminating
                pass
            try:
                mpv_instance["af"] = ""
            except Exception:  # noqa: BLE001 - clear filters before terminating
                pass
            try:
                mpv_instance.terminate()
            except Exception:  # noqa: BLE001
                log.exception("mpv did not shut down cleanly")

    # ------------------------------------------- callbacks (run on mpv's thread)
    def _on_time_pos(self, _name: str, value: float | None) -> None:
        self.position = float(value) if value is not None else 0.0

    def _on_duration(self, _name: str, value: float | None) -> None:
        self.duration = float(value) if value else None

    def _on_pause(self, _name: str, value: bool | None) -> None:
        self.paused = bool(value)

    def _on_metadata(self, _name: str, value: Any) -> None:
        # Runs on mpv's thread; only cache a plain string for the UI to read.
        try:
            self.stream_title = extract_stream_title(value)
        except Exception:  # noqa: BLE001 - metadata must never kill mpv's thread
            log.debug("could not parse stream metadata", exc_info=True)
            self.stream_title = ""

    def _on_log(self, level: str, component: str, message: str) -> None:
        message = message.strip()
        log.debug("mpv[%s/%s] %s", level, component, message)
        if level in ("error", "fatal"):
            self._last_error_log = message

    def _on_event(self, event: Any) -> None:
        try:
            name = event.as_dict().get("event", b"")
            name = name.decode() if isinstance(name, bytes) else str(name)
            if name == "file-loaded":
                self._events.put(EngineEvent(
                    EngineEventType.LOADED,
                    has_video=self._has_real_video(),
                    video_available=self._has_video_track(),
                ))
            elif name == "end-file":
                self._handle_end_file(event)
        except Exception:  # noqa: BLE001 - never let a callback kill mpv's event thread
            log.exception("error while handling an mpv event")

    def _handle_end_file(self, event: Any) -> None:
        reason = event.data.reason
        if reason == _END_EOF:
            self._loaded = False
            self._events.put(EngineEvent(EngineEventType.ENDED))
        elif reason == _END_ERROR:
            self._loaded = False
            code = event.data.error
            message = self._last_error_log or _ERROR_TEXT.get(code, f"mpv could not play this media (code {code}).")
            self._events.put(EngineEvent(EngineEventType.ERROR, message))
        # STOP / QUIT / REDIRECT: caused by us (stop() or load()), so no event.

    def _has_real_video(self) -> bool:
        """True if there is a selected video picture (cover art doesn't count).

        An audio-only load (``vid=no``, e.g. YouTube Music) still lists the
        video track as available but marks it ``selected=False``; that must
        not switch the UI out of audio/artwork mode.
        """
        try:
            tracks = self._mpv.track_list or []
        except Exception:  # noqa: BLE001
            return True
        return any(
            t.get("type") == "video" and not t.get("albumart") and t.get("selected", True)
            for t in tracks
        )

    def _has_video_track(self) -> bool:
        """True if the loaded media contains any real video track.

        Unlike ``_has_real_video`` this stays true while ``vid=no`` hides the
        picture, so an audio-only toggle can know video is available to return
        to (and a genuinely audio-only stream still reports False).
        """
        try:
            tracks = self._mpv.track_list or []
        except Exception:  # noqa: BLE001
            return False
        return any(
            t.get("type") == "video" and not t.get("albumart")
            for t in tracks
        )

    def _drain_events(self) -> None:
        self.poll_events()
