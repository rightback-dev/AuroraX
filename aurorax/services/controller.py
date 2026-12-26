"""PlayerController: the one place where playback decisions are made.

UI panels call *commands* (``play_items``, ``toggle_pause``...). The controller
drives the engine and the queue, then tells subscribers "something changed".
Nothing here imports tkinter, so the whole behaviour is unit-testable.

Call ``pump()`` regularly from the UI thread; it collects engine events
(track ended / error / loaded) and reacts to them.
"""
from __future__ import annotations

import logging
import math
import sqlite3
import threading
import time
from queue import Empty, SimpleQueue
from typing import Callable, Sequence

from aurorax.core.formatting import format_time
from aurorax.core.metadata import clean_stream_title
from aurorax.core.models import (
    MediaItem,
    MediaKind,
    PlaybackStatus,
    RepeatMode,
    ResolvedStream,
    is_resumable,
)
from aurorax.core.play_queue import PlayQueue
from aurorax.engine.base import EngineEventType, MediaEngine
from aurorax.services.now_playing import NowPlaying, NowPlayingService
from aurorax.services.ytdlp import (
    StreamPrefetcher,
    is_youtube_url,
    normalize_youtube_quality,
    resolve_youtube_stream,
)
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings

log = logging.getLogger(__name__)

RESTART_THRESHOLD_S = 3.0  # "previous" restarts the track if we're further in than this


class PlayerController:
    def __init__(
        self,
        engine: MediaEngine,
        settings: Settings,
        history: HistoryStore | None = None,
        queue: PlayQueue | None = None,
        prefetcher: StreamPrefetcher | None = None,
        now_playing: NowPlayingService | None = None,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._history = history
        self.queue = queue or PlayQueue()
        # Resolves the next YouTube stream in the background so starting it
        # does not wait for yt-dlp + the network round-trip.
        quality = normalize_youtube_quality(getattr(settings, "youtube_quality", None))
        self._prefetch = (
            prefetcher if prefetcher is not None else StreamPrefetcher(quality=quality)
        )
        # Optional resolver for live stream now-playing (EPG / station APIs).
        # Lookups always run on a worker thread; results arrive via pump().
        self._now_playing = now_playing
        self._now_results: "SimpleQueue[tuple[int, NowPlaying]]" = SimpleQueue()
        self._now_generation = 0
        self._now_inflight_gen: int | None = None
        self._now_title = ""
        self._now_expires_at = 0.0
        self._shutdown = False
        self._pending_resume: float | None = None
        self._loaded_item: MediaItem | None = None  # item actually loaded in the engine
        self._resume_uri: str | None = None
        self._resume_at: float = 0.0
        self._last_position_save = 0.0
        self._resumed_at: float | None = None
        self._resumed_until = 0.0
        self._listeners: list[Callable[[], None]] = []
        self._status = PlaybackStatus.STOPPED
        self._audio_only = False
        self._audio_only_override = False  # user picked audio-only; sticky while playing
        self._current_has_video = False  # current media known/provisionally has video
        self._stream_title = ""
        self._error: str | None = None
        self._error_streak = 0
        self._using_prefetched = False
        self._youtube_retry_attempted = False
        self._retry_generation = 0
        self._retry_inflight_uri: str | None = None
        self._retry_results: "SimpleQueue[tuple[int, str, ResolvedStream | None, str]]" = SimpleQueue()
        self._sleep_deadline: float | None = None
        self._sleep_shown: int | None = None

        self.queue.repeat = settings.repeat_mode
        if self.queue.repeat is RepeatMode.OFF:
            self.queue.set_shuffle(settings.shuffle)
        # Normalise legacy configs that had both shuffle and loop enabled.
        self._settings.repeat = self.queue.repeat.value
        self._settings.shuffle = self.queue.shuffle
        self._engine.set_volume(settings.volume)
        self._engine.set_mute(settings.muted)

    # ------------------------------------------------------------ observation
    def subscribe(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        """Remove a listener (e.g. a control bar being destroyed)."""
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    @property
    def status(self) -> PlaybackStatus:
        return self._status

    @property
    def current(self) -> MediaItem | None:
        return self.queue.current

    @property
    def audio_only(self) -> bool:
        return self._audio_only

    @property
    def audio_only_override(self) -> bool:
        """True when the user explicitly chose audio-only mode."""
        return self._audio_only_override

    @property
    def can_toggle_audio_only(self) -> bool:
        """Whether the audio-only / return-to-video button can act now."""
        if self._status is PlaybackStatus.STOPPED or self.queue.current is None:
            return False
        # The user can always leave a sticky override (even on an audio or
        # video-less item) so the next queue entry returns to video.
        if self._audio_only_override:
            return True
        current = self.queue.current
        return bool(self._current_has_video and current.kind is not MediaKind.AUDIO)

    @property
    def last_error(self) -> str | None:
        return self._error

    @property
    def resume_notice(self) -> str:
        """Short 'Resumed at 4:55' message shown briefly after a seek."""
        if self._resumed_at is None or time.monotonic() > self._resumed_until:
            return ""
        return f"Resumed at {format_time(self._resumed_at)}"

    @property
    def stream_title(self) -> str:
        """Current song/programme title for a playing stream, if any.

        Prefers live metadata from the engine (ICY title) and falls back to a
        resolved station provider / EPG programme title.
        """
        return self._stream_title or self._now_title

    @property
    def position(self) -> float:
        return 0.0 if self._status is PlaybackStatus.STOPPED else max(0.0, self._engine.position)

    @property
    def duration(self) -> float | None:
        return None if self._status is PlaybackStatus.STOPPED else self._engine.duration

    @property
    def speed(self) -> float:
        return self._settings.playback_speed

    @property
    def volume(self) -> int:
        return self._settings.volume

    @property
    def muted(self) -> bool:
        return self._settings.muted

    @property
    def sleep_remaining(self) -> int | None:
        """Whole seconds left on the sleep timer, or None when it's off."""
        if self._sleep_deadline is None:
            return None
        return max(0, math.ceil(self._sleep_deadline - time.monotonic()))

    # --------------------------------------------------------------- commands
    def set_resume(self, uri: str, position: float) -> None:
        """Seek to ``position`` the next time ``uri`` is started."""
        self._resume_uri = uri or None
        self._resume_at = max(0.0, float(position or 0.0))

    def play_items(self, items: Sequence[MediaItem], start: int = 0) -> None:
        if not items:
            return
        self.queue.load(items, start)
        self._error_streak = 0
        self._pending_resume = None
        self._start(self.queue.current)

    def move_queue_item(self, from_index: int, to_index: int) -> None:
        self.queue.move(from_index, to_index)
        self._notify()

    def remove_queue_item(self, index: int) -> None:
        removed_current = self.queue.current_index == index
        self.queue.remove_at(index)
        if removed_current:
            self.stop()
        else:
            self._notify()

    def play_queue_item(self, index: int) -> None:
        if not (0 <= index < len(self.queue)):
            return
        self.queue.load(self.queue.items, start=index)
        self._error_streak = 0
        self._pending_resume = None
        self._start(self.queue.current)

    def play_current(self) -> None:
        if self.queue.current is not None:
            self._error_streak = 0
            self._start(self.queue.current)

    def toggle_pause(self) -> None:
        if self._status is PlaybackStatus.PLAYING:
            self.pause()
        elif self._status is PlaybackStatus.PAUSED:
            self.resume()
        else:
            self.play_current()

    def pause(self) -> None:
        if self._status is PlaybackStatus.PLAYING:
            self._engine.pause()
            self._set_status(PlaybackStatus.PAUSED)

    def resume(self) -> None:
        if self._status is PlaybackStatus.PAUSED:
            self._engine.resume()
            self._set_status(PlaybackStatus.PLAYING)

    def stop(self) -> None:
        """Stop playback. The queue and repeat/shuffle choices are kept."""
        if self._status is not PlaybackStatus.STOPPED:
            self._maybe_save_position(force=True)
            self._engine.stop()
        self._loaded_item = None
        self._pending_resume = None
        self._resumed_at = None
        self._error = None
        self._stream_title = ""
        self._retry_generation += 1
        self._retry_inflight_uri = None
        self._reset_now_playing()
        self._set_status(PlaybackStatus.STOPPED)

    def toggle_audio_only(self) -> None:
        """Hide/restore the video picture while keeping audio playing."""
        if self._audio_only_override:
            self.set_audio_only(False)
        elif self.can_toggle_audio_only:
            self.set_audio_only(True)

    def set_audio_only(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled:
            if not self.can_toggle_audio_only:
                return
            self._audio_only_override = True
            self._audio_only = True
            self._engine.set_video_enabled(False)
            self._notify()
            return
        if not self._audio_only_override:
            # Audio-only media/streams are already audio-only intrinsically.
            return
        self._audio_only_override = False
        current = self.queue.current
        intrinsic = (
            current is None
            or current.kind is MediaKind.AUDIO
            or not self._current_has_video
        )
        self._audio_only = bool(intrinsic or self._status is PlaybackStatus.STOPPED)
        if self._status is not PlaybackStatus.STOPPED:
            self._engine.set_video_enabled(not self._audio_only)
        self._notify()

    def next_track(self) -> None:
        item = self.queue.next(auto=False)
        if item is not None:
            self._error_streak = 0
            self._start(item)

    def previous_track(self) -> None:
        if self._status is not PlaybackStatus.STOPPED and self.position > RESTART_THRESHOLD_S:
            self._engine.seek_absolute(0.0)
            return
        item = self.queue.previous()
        if item is not None:
            self._error_streak = 0
            self._start(item)

    def seek_fraction(self, fraction: float) -> None:
        duration = self.duration
        if duration:
            self._engine.seek_absolute(max(0.0, min(1.0, fraction)) * duration)

    def seek_by(self, seconds: float) -> None:
        if self._status is not PlaybackStatus.STOPPED:
            self._engine.seek_relative(seconds)

    def set_volume(self, volume: int) -> None:
        volume = max(0, min(100, int(volume)))
        self._settings.volume = volume
        self._engine.set_volume(volume)
        self._notify()

    def toggle_mute(self) -> None:
        self._settings.muted = not self._settings.muted
        self._engine.set_mute(self._settings.muted)
        self._notify()

    def cycle_repeat(self) -> None:
        order = [RepeatMode.OFF, RepeatMode.ALL, RepeatMode.ONE]
        self.set_repeat(order[(order.index(self.queue.repeat) + 1) % len(order)])

    def set_repeat(self, mode: RepeatMode) -> None:
        # Shuffle and loop are mutually exclusive: choosing any loop mode
        # turns shuffle off, and the queue restores sequential order.
        self.queue.repeat = mode
        self._settings.repeat = self.queue.repeat.value
        self._settings.shuffle = self.queue.shuffle
        self._notify()

    def toggle_shuffle(self) -> None:
        self.queue.set_shuffle(not self.queue.shuffle)
        # Enabling shuffle cancels loop for predictable playback.
        self._settings.shuffle = self.queue.shuffle
        self._settings.repeat = self.queue.repeat.value
        self._notify()

    def set_sleep_timer(self, minutes: float) -> None:
        """Stop playback after ``minutes`` (0 cancels the timer)."""
        self._sleep_deadline = time.monotonic() + minutes * 60 if minutes > 0 else None
        self._sleep_shown = None
        self._notify()

    def cancel_sleep_timer(self) -> None:
        self.set_sleep_timer(0)

    def set_speed(self, speed: float) -> None:
        speed = max(0.5, min(2.0, float(speed)))
        self._settings.playback_speed = speed
        setter = getattr(self._engine, "set_speed", None)
        if callable(setter):
            setter(speed)
        self._notify()

    def set_audio_normalize(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._settings.audio_normalize = enabled
        setter = getattr(self._engine, "set_audio_normalize", None)
        if callable(setter):
            setter(enabled)
        self._notify()

    def set_hardware_decoding(self, enabled: bool) -> None:
        """Toggle VAAPI hardware decoding in the engine (persisted in settings)."""
        enabled = bool(enabled)
        self._settings.hardware_decoding = enabled
        setter = getattr(self._engine, "set_hardware_decoding", None)
        if callable(setter):
            setter(enabled)
        self._notify()

    def set_ytdl_quality(self, quality: str) -> None:
        """Change YouTube playback quality (persisted in settings).

        Applies to the prefetcher and mpv's yt-dlp hook. If a YouTube item is
        currently playing, reload it at the new quality and resume where it
        was so the change is immediate.
        """
        quality = normalize_youtube_quality(quality)
        previous = getattr(self._settings, "youtube_quality", None)
        changed = quality != previous
        self._settings.youtube_quality = quality
        setter = getattr(self._engine, "set_ytdl_quality", None)
        if callable(setter):
            setter(quality)
        if not changed:
            self._notify()
            return
        prefetch_setter = getattr(self._prefetch, "set_quality", None)
        if callable(prefetch_setter):
            prefetch_setter(quality)
        self._prefetch.clear()
        current = self.queue.current
        if (
            self._status in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED)
            and self._can_prefetch(current)
        ):
            position = self.position
            self._pending_resume = position if position > 0.25 else None
            self._using_prefetched = False
            self._start(current)
        else:
            self._notify()

    def set_ytdl_enabled(self, enabled: bool) -> None:
        """Toggle mpv's yt-dlp integration for YouTube and similar sites."""
        enabled = bool(enabled)
        self._settings.enable_ytdl = enabled
        setter = getattr(self._engine, "set_ytdl_enabled", None)
        if callable(setter):
            setter(enabled)
        if enabled:
            self._prefetch_next()
        else:
            self._retry_generation += 1
            self._retry_inflight_uri = None
            self._prefetch.clear()
        self._notify()

    # ------------------------------------------------------------------ events
    def pump(self) -> None:
        """Handle engine events. Call from the UI thread every ~100 ms."""
        self._check_sleep()
        self._maybe_save_position()
        for event in self._engine.poll_events():
            if event.type is EngineEventType.LOADED:
                self._error_streak = 0
                self._using_prefetched = False
                available = (
                    event.has_video
                    if event.video_available is None
                    else event.video_available
                )
                selected = event.has_video
                self._current_has_video = bool(available or selected)
                if self._audio_only_override:
                    # A user choice stays sticky across queue items; mpv's
                    # vid=no makes LOADED report no selected video, so never
                    # let that clear the explicit override.
                    if available:
                        self._current_has_video = True
                    if not self._audio_only:
                        self._audio_only = True
                        self._engine.set_video_enabled(False)
                        self._notify()
                elif selected:
                    # A previous radio stream must not keep hiding video forever.
                    if self._audio_only:
                        self._audio_only = False
                        self._notify()
                elif not self._audio_only:
                    self._audio_only = True  # e.g. an internet-radio URL
                    self._engine.set_video_enabled(False)
                    self._notify()
                elif not available and self.queue.current is not None:
                    # Intrinsic audio items stay audio-only; nothing to toggle.
                    self._current_has_video = False
                if self._pending_resume is not None:
                    resume_at = self._pending_resume
                    self._pending_resume = None
                    duration = self.duration
                    if (
                        is_resumable(self.queue.current, duration)
                        and 1.0 < resume_at < duration - 5.0
                    ):
                        self._engine.seek_absolute(resume_at)
                        self._resumed_at = resume_at
                        self._resumed_until = time.monotonic() + 3.0
                        self._notify()
                # Start resolving the next item only once this one is actually
                # playing, so prefetching never competes with the first load.
                self._prefetch_next()
            elif event.type is EngineEventType.ENDED:
                self._on_track_ended()
            elif event.type is EngineEventType.ERROR:
                self._on_error(event.message)
        self._drain_youtube_retry()
        self._sync_stream_title()
        self._drain_now_playing()
        self._maybe_request_now_playing()

    def shutdown(self) -> None:
        self._shutdown = True
        self._retry_generation += 1
        self._retry_inflight_uri = None
        self._maybe_save_position(force=True)
        self._reset_now_playing()
        self.cancel_sleep_timer()
        self._prefetch.close()
        self._engine.shutdown()

    # ---------------------------------------------------------------- internals
    def _check_sleep(self) -> None:
        if self._sleep_deadline is None:
            return
        if self.sleep_remaining == 0:
            self._sleep_deadline = None
            self._sleep_shown = None
            self.stop()
            return
        # The control bar's own tick shows the countdown; no need to notify
        # every subscriber (and repaint the header/list) once per second.
        self._sleep_shown = self.sleep_remaining
    def _can_prefetch(self, item: MediaItem | None) -> bool:
        return bool(item is not None and self._settings.enable_ytdl and is_youtube_url(item.uri))

    def _prefetch_next(self) -> None:
        if not self._settings.enable_ytdl:
            return
        nxt = self.queue.peek_next(auto=True)
        if self._can_prefetch(nxt):
            self._prefetch.prefetch(nxt.uri)

    def _maybe_save_position(self, *, force: bool = False) -> None:
        """Persist the playback position of on-demand items, throttled."""
        if self._history is None or not self._settings.resume_playback:
            return
        item = self._loaded_item
        if item is None or self._status is PlaybackStatus.STOPPED:
            return
        duration = self.duration
        if not is_resumable(item, duration):
            return
        position = self.position
        if position / duration > 0.95:
            try:
                self._history.clear_position(item.uri)
            except sqlite3.Error:
                log.exception("could not clear finished playback position")
            return
        if position < 3.0:
            return
        now = time.monotonic()
        if not force and now - self._last_position_save < 5.0:
            return
        self._last_position_save = now
        try:
            self._history.update_position(item.uri, position, duration)
        except sqlite3.Error:
            log.exception("could not save playback position")

    def _sync_stream_title(self) -> None:
        """Pick up metadata changes reported by the engine for stream items."""
        current = self.queue.current
        title = ""
        if (
            current is not None
            and current.is_stream
            and self._status is not PlaybackStatus.STOPPED
            and self._error is None
        ):
            title = clean_stream_title(getattr(self._engine, "stream_title", ""))
            if title.casefold() == current.title.strip().casefold():
                title = ""
        if title == self._stream_title:
            return
        before = self.stream_title
        self._stream_title = title
        if self.stream_title != before:
            self._notify()

    def _reset_now_playing(self) -> None:
        """Invalidate any in-flight resolver result for the current stream."""
        self._now_generation += 1
        self._now_inflight_gen = None
        self._now_title = ""
        self._now_expires_at = 0.0

    def _maybe_request_now_playing(self) -> None:
        if self._shutdown or self._now_playing is None:
            return
        item = self.queue.current
        if (
            item is None
            or not item.is_stream
            or self._status is PlaybackStatus.STOPPED
            or self._error is not None
        ):
            return
        if self._now_inflight_gen == self._now_generation:
            return
        if time.time() < self._now_expires_at:
            return
        can_resolve = getattr(self._now_playing, "can_resolve", None)
        if callable(can_resolve):
            try:
                if not can_resolve(item):
                    self._now_expires_at = float("inf")
                    return
            except Exception:  # noqa: BLE001 - optional lookup
                return
        generation = self._now_generation
        self._now_inflight_gen = generation
        threading.Thread(
            target=self._lookup_now_playing,
            args=(generation, item),
            name="aurorax-now-playing",
            daemon=True,
        ).start()

    def _lookup_now_playing(self, generation: int, item: MediaItem) -> None:
        result = NowPlaying("", time.time() + 60.0)
        try:
            if self._now_playing is not None:
                resolved = self._now_playing.resolve(item)
                if isinstance(resolved, NowPlaying):
                    result = resolved
        except Exception as exc:  # noqa: BLE001 - decorative metadata only
            log.debug("Now-playing lookup failed for %s: %s", item.title, exc)
        self._now_results.put((generation, result))

    def _drain_now_playing(self) -> None:
        while True:
            try:
                generation, result = self._now_results.get_nowait()
            except Empty:
                break
            if self._now_inflight_gen == generation:
                self._now_inflight_gen = None
            if generation != self._now_generation:
                continue
            item = self.queue.current
            if (
                item is None
                or not item.is_stream
                or self._status is PlaybackStatus.STOPPED
                or self._error is not None
            ):
                continue
            title = clean_stream_title(result.title)
            if title.casefold() == item.title.strip().casefold():
                title = ""
            before = self.stream_title
            self._now_title = title
            expiry = float(result.expires_at or 0.0)
            self._now_expires_at = max(time.time() + 1.0, expiry)
            if self.stream_title != before:
                self._notify()

    def _start(self, item: MediaItem | None) -> None:
        if item is None:
            return
        self._maybe_save_position(force=True)  # flush the outgoing item's position
        self._loaded_item = item
        self._error = None
        self._stream_title = ""
        self._resumed_at = None
        self._youtube_retry_attempted = False
        self._retry_generation += 1
        self._retry_inflight_uri = None
        self._reset_now_playing()
        if self._pending_resume is None:  # preserve an explicit resume (e.g. quality reload)
            if self._resume_uri == item.uri:
                self._pending_resume = self._resume_at if self._resume_at > 1.0 else None
                self._resume_uri = None
            elif self._settings.resume_playback and self._history is not None:
                saved = self._history.position_for(item.uri)
                self._pending_resume = saved if saved > 3.0 else None
        self._current_has_video = item.kind is not MediaKind.AUDIO
        self._audio_only = self._audio_only_override or item.kind is MediaKind.AUDIO
        resolved = self._prefetch.get(item.uri) if self._can_prefetch(item) else None
        if resolved is not None:
            self._using_prefetched = True
            self._engine.load_resolved(item, resolved)
        else:
            self._using_prefetched = False
            self._engine.load(item)
        # load()/load_resolved() pick a default per item kind; re-apply the
        # effective mode so a sticky audio-only choice survives queue loads.
        self._engine.set_video_enabled(not self._audio_only)
        self._record_history(item)
        self._set_status(PlaybackStatus.PLAYING)

    def _on_track_ended(self) -> None:
        finished = self._loaded_item
        if finished is not None and self._history is not None:
            try:
                self._history.clear_position(finished.uri)
            except sqlite3.Error:
                log.exception("could not clear finished playback position")
        item = self.queue.next(auto=True)
        if item is None:
            self._stream_title = ""
            self._reset_now_playing()
            self._set_status(PlaybackStatus.STOPPED)
        else:
            self._start(item)

    def _on_error(self, message: str) -> None:
        self._pending_resume = None
        item = self.queue.current
        if item is not None and self._using_prefetched:
            # Prefetched signed URLs can occasionally fail at open time (e.g.
            # a transient CDN rejection). Fall back once to normal loading so
            # mpv's yt-dlp hook resolves a fresh URL for the same item instead
            # of stopping playback and showing an error dialog.
            self._using_prefetched = False
            # That prefetched attempt already used our direct-resolution retry.
            self._youtube_retry_attempted = True
            self._prefetch.invalidate(item.uri)
            log.info("prefetched stream failed for %s; retrying with fresh lookup", item.title)
            self._error = None
            self._stream_title = ""
            self._reset_now_playing()
            self._current_has_video = item.kind is not MediaKind.AUDIO
            self._audio_only = self._audio_only_override or item.kind is MediaKind.AUDIO
            self._engine.load(item)
            self._engine.set_video_enabled(not self._audio_only)
            self._set_status(PlaybackStatus.PLAYING)
            return
        if (
            item is not None
            and not self._youtube_retry_attempted
            and self._can_prefetch(item)
        ):
            # mpv's yt-dlp hook is a single shot with one YouTube client. If it
            # hits a bot-check or a transient format/CDN failure, resolve a
            # fresh direct stream on a worker thread (with client fallback)
            # and load that instead of stopping playback.
            self._youtube_retry_attempted = True
            self._error = None
            self._stream_title = ""
            self._reset_now_playing()
            self._prefetch.invalidate(item.uri)
            self._begin_youtube_retry(item)
            self._set_status(PlaybackStatus.PLAYING)
            return
        title = item.title if item is not None else "media"
        self._error = f"Can't play '{title}': {message}"
        self._stream_title = ""
        self._reset_now_playing()
        log.warning(self._error)
        if item is not None:
            # A cached stream URL may have expired or been rejected; force a
            # fresh resolution on Retry.
            self._prefetch.invalidate(item.uri)
        # Don't silently scroll through a playlist of dead links: stop and let
        # the UI offer an explicit Retry / Next choice.
        self._set_status(PlaybackStatus.STOPPED)

    def _begin_youtube_retry(self, item: MediaItem) -> None:
        self._retry_generation += 1
        generation = self._retry_generation
        self._retry_inflight_uri = item.uri
        quality = normalize_youtube_quality(getattr(self._settings, "youtube_quality", None))
        log.info("YouTube playback failed for %s; resolving a fresh stream URL", item.title)

        def worker() -> None:
            stream: ResolvedStream | None = None
            error = ""
            try:
                stream = resolve_youtube_stream(
                    item.uri, quality=quality, timeout=25.0,
                )
            except Exception as exc:  # noqa: BLE001 - delivered to UI via pump()
                error = str(exc) or exc.__class__.__name__
            self._retry_results.put((generation, item.uri, stream, error))

        threading.Thread(
            target=worker, name="aurorax-youtube-retry", daemon=True,
        ).start()

    def _drain_youtube_retry(self) -> None:
        while True:
            try:
                generation, uri, stream, error = self._retry_results.get_nowait()
            except Empty:
                return
            if generation != self._retry_generation or uri != self._retry_inflight_uri:
                continue
            self._retry_inflight_uri = None
            item = self.queue.current
            if (
                item is None
                or item.uri != uri
                or self._status is PlaybackStatus.STOPPED
                or self._error is not None
            ):
                continue
            if stream is None:
                self._error = (
                    f"Can't play '{item.title}': "
                    f"{error or 'Could not resolve a YouTube stream.'}"
                )
                self._stream_title = ""
                self._reset_now_playing()
                log.warning(self._error)
                self._prefetch.invalidate(item.uri)
                self._set_status(PlaybackStatus.STOPPED)
                continue
            log.info("retrying %s with a freshly resolved YouTube stream", item.title)
            self._stream_title = ""
            self._reset_now_playing()
            self._current_has_video = item.kind is not MediaKind.AUDIO
            self._audio_only = self._audio_only_override or item.kind is MediaKind.AUDIO
            self._using_prefetched = False
            self._engine.load_resolved(item, stream)
            self._engine.set_video_enabled(not self._audio_only)
            self._set_status(PlaybackStatus.PLAYING)

    def _record_history(self, item: MediaItem) -> None:
        if self._history is None:
            return
        try:
            self._history.record_play(item)
        except sqlite3.Error:
            log.exception("could not record play history")

    def _set_status(self, status: PlaybackStatus) -> None:
        self._status = status
        if status is PlaybackStatus.STOPPED:
            # Audio-only is a playback-session choice: Stop (or the queue
            # finishing / stopping on error) resets it, and it is never saved.
            self._audio_only_override = False
            self._audio_only = False
            self._current_has_video = False
        self._notify()

    def _notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:  # noqa: BLE001 - one bad listener must not break playback
                log.exception("controller listener failed")
