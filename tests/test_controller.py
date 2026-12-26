"""Regression tests for PlayerController using a fake engine.

These pin down the playback decisions that are risky to change: end-file
advancing, errors stopping instead of skipping, repeat/shuffle navigation,
the sleep timer and live YouTube quality reloads.
"""
from __future__ import annotations

import threading
import time

import pytest

from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus, RepeatMode, ResolvedStream
from aurorax.engine.base import EngineEvent, EngineEventType
from aurorax.services.controller import PlayerController
from aurorax.services.now_playing import NowPlaying
from aurorax.services.ytdlp import YtDlpError
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings


class FakeEngine:
    """In-memory MediaEngine: records calls and feeds queued events to pump()."""

    def __init__(self) -> None:
        self.position = 0.0
        self.duration: float | None = 180.0
        self.paused = False
        self.stream_title = ""
        self.events: list[EngineEvent] = []
        self.calls: list[tuple] = []
        self.loads: list[MediaItem] = []
        self.resolved_loads: list[tuple[MediaItem, ResolvedStream]] = []
        self.volume = 100
        self.muted = False
        self.video_enabled = True
        self.ytdl_enabled = False
        self.ytdl_quality = "720p"
        self.hardware_decoding = True

    def queue(self, event_type: EngineEventType, message: str = "", **kwargs) -> None:
        self.events.append(EngineEvent(event_type, message, **kwargs))

    def poll_events(self) -> list[EngineEvent]:
        events, self.events = self.events, []
        return events

    def load(self, item: MediaItem) -> None:
        self.loads.append(item)
        self.position = 0.0
        self.calls.append(("load", item.uri))

    def load_resolved(self, item: MediaItem, stream: ResolvedStream) -> None:
        self.resolved_loads.append((item, stream))
        self.position = 0.0
        self.calls.append(("load_resolved", item.uri))

    def pause(self) -> None:
        self.paused = True
        self.calls.append(("pause",))

    def resume(self) -> None:
        self.paused = False
        self.calls.append(("resume",))

    def stop(self) -> None:
        self.paused = False
        self.calls.append(("stop",))

    def seek_absolute(self, seconds: float) -> None:
        self.position = seconds
        self.calls.append(("seek_absolute", seconds))

    def seek_relative(self, seconds: float) -> None:
        self.position = max(0.0, self.position + seconds)
        self.calls.append(("seek_relative", seconds))

    def set_volume(self, volume: int) -> None:
        self.volume = volume
        self.calls.append(("set_volume", volume))

    def set_mute(self, muted: bool) -> None:
        self.muted = muted
        self.calls.append(("set_mute", muted))

    def set_video_enabled(self, enabled: bool) -> None:
        self.video_enabled = enabled
        self.calls.append(("set_video_enabled", enabled))

    def set_ytdl_enabled(self, enabled: bool) -> None:
        self.ytdl_enabled = enabled
        self.calls.append(("set_ytdl_enabled", enabled))

    def set_ytdl_quality(self, quality: str) -> None:
        self.ytdl_quality = quality
        self.calls.append(("set_ytdl_quality", quality))

    def set_hardware_decoding(self, enabled: bool) -> None:
        self.hardware_decoding = enabled
        self.calls.append(("set_hardware_decoding", enabled))

    def shutdown(self) -> None:
        self.calls.append(("shutdown",))


class FakePrefetcher:
    def __init__(self, cache: dict[str, ResolvedStream] | None = None) -> None:
        self.cache = dict(cache or {})
        self.quality: str | None = None
        self.prefetched: list[str] = []
        self.invalidated: list[str] = []
        self.cleared = 0
        self.closed = False

    def get(self, uri: str) -> ResolvedStream | None:
        return self.cache.get(uri)

    def prefetch(self, uri: str) -> None:
        self.prefetched.append(uri)

    def set_quality(self, quality: str) -> None:
        self.quality = quality

    def invalidate(self, uri: str) -> None:
        self.invalidated.append(uri)
        self.cache.pop(uri, None)

    def clear(self) -> None:
        self.cleared += 1
        self.cache.clear()

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def make_controller():
    created: list[PlayerController] = []

    def factory(settings: Settings | None = None,
                cache: dict[str, ResolvedStream] | None = None,
                now_playing=None):
        engine = FakeEngine()
        prefetcher = FakePrefetcher(cache)
        controller = PlayerController(
            engine, settings or Settings(), prefetcher=prefetcher,
            now_playing=now_playing,
        )
        created.append(controller)
        return controller, engine, prefetcher

    yield factory
    for controller in created:
        controller.shutdown()


def tracks(count: int = 3) -> list[MediaItem]:
    return [
        MediaItem(uri=f"/music/track{index}.mp3", title=f"Track {index}", kind=MediaKind.AUDIO)
        for index in range(1, count + 1)
    ]


def youtube_items(count: int = 2) -> list[MediaItem]:
    return [
        MediaItem.from_uri(
            f"https://www.youtube.com/watch?v=video{index}",
            f"Video {index}", kind=MediaKind.VIDEO,
        )
        for index in range(1, count + 1)
    ]


def test_end_file_advances_queue_and_stops_at_the_end(make_controller):
    controller, engine, _prefetch = make_controller()
    items = tracks(3)
    controller.play_items(items)
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.current.title == "Track 1"

    engine.queue(EngineEventType.LOADED)
    controller.pump()
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current.title == "Track 2"
    assert [item.title for item in engine.loads] == ["Track 1", "Track 2"]

    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current.title == "Track 3"
    assert [item.title for item in engine.loads] == ["Track 1", "Track 2", "Track 3"]

    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.current.title == "Track 3"  # queue is kept, not wiped
    assert len(controller.queue) == 3
    assert len(engine.loads) == 3
    assert ("stop",) not in engine.calls


class FakeNowPlaying:
    def __init__(self, results: list[NowPlaying] | None = None, *, can_resolve: bool = True):
        self.results = list(results or [])
        self.can_resolve_calls: list[str] = []
        self.calls: list[str] = []
        self.enabled = can_resolve

    def can_resolve(self, item: MediaItem) -> bool:
        self.can_resolve_calls.append(item.uri)
        return self.enabled

    def resolve(self, item: MediaItem) -> NowPlaying:
        self.calls.append(item.uri)
        if self.results:
            return self.results.pop(0)
        return NowPlaying("", time.time() + 60)


def _pump_until(controller: PlayerController, predicate, timeout: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        controller.pump()
        if predicate():
            return True
        time.sleep(0.005)
    return False


def test_epg_title_flows_through_controller_and_icy_wins(make_controller):
    service = FakeNowPlaying([
        NowPlaying("2012: Doomsday", time.time() + 300),
        NowPlaying("The Lobster", time.time() + 300),
    ])
    controller, engine, _prefetch = make_controller(now_playing=service)
    tv = MediaItem.from_uri(
        "https://tv.example/cinemax", "Cinemax Hits", tvg_id="CinemaxHits.us@East",
        guide_url="https://guide.example/us.xml.gz",
    )
    changes: list[str] = []
    controller.subscribe(lambda: changes.append(controller.stream_title))
    controller.play_items([tv])
    assert _pump_until(controller, lambda: controller.stream_title == "2012: Doomsday")
    assert service.calls == [tv.uri]
    assert changes[-1] == "2012: Doomsday"

    # Live ICY metadata from the engine takes priority over EPG data.
    engine.stream_title = "Artist - Song"
    controller.pump()
    assert controller.stream_title == "Artist - Song"

    # Metadata repeating the channel name is ignored; the EPG title returns.
    engine.stream_title = "Cinemax Hits"
    controller.pump()
    assert controller.stream_title == "2012: Doomsday"

    # Once the programme expires the controller resolves the next one.
    controller._now_expires_at = 0.0
    assert _pump_until(controller, lambda: controller.stream_title == "The Lobster")
    assert service.calls == [tv.uri, tv.uri]

    controller.stop()
    assert controller.stream_title == ""
    controller.pump()
    assert service.calls == [tv.uri, tv.uri]


def test_stale_now_playing_result_cannot_override_current_stream_or_stop(make_controller):
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    class GatedResolver:
        def can_resolve(self, item: MediaItem) -> bool:
            return item.is_stream

        def resolve(self, item: MediaItem):
            calls.append(item.uri)
            if item.uri.endswith("/a"):
                started.set()
                assert release.wait(2.0)
                return NowPlaying("Late Title A", time.time() + 300)
            return NowPlaying("Live Title B", time.time() + 300)

    service = GatedResolver()
    controller, _engine, _prefetch = make_controller(now_playing=service)
    first = MediaItem.from_uri("https://tv.example/a", "Channel A")
    second = MediaItem.from_uri("https://tv.example/b", "Channel B")
    controller.play_items([first])
    assert _pump_until(controller, lambda: started.is_set())
    assert calls == [first.uri]

    # Switching channel invalidates the in-flight lookup: the stale result for
    # A must never be shown over B.
    controller.play_items([second])
    assert _pump_until(controller, lambda: controller.stream_title == "Live Title B")
    release.set()
    time.sleep(0.05)
    for _ in range(5):
        controller.pump()
        time.sleep(0.005)
    assert controller.stream_title == "Live Title B"
    assert calls == [first.uri, second.uri]

    # Stopping while a lookup is in flight also discards its result.
    started.clear()
    release.clear()
    controller.play_items([first])
    assert _pump_until(controller, lambda: started.is_set())
    controller.stop()
    release.set()
    time.sleep(0.05)
    for _ in range(5):
        controller.pump()
        time.sleep(0.005)
    assert controller.stream_title == ""
    assert calls == [first.uri, second.uri, first.uri]


def test_now_playing_filters_channel_name_skips_local_and_resets_on_error(make_controller):
    service = FakeNowPlaying([NowPlaying("Cinemax Hits", time.time() + 300)])
    controller, engine, _prefetch = make_controller(now_playing=service)
    tv = MediaItem.from_uri(
        "https://tv.example/cinemax", "Cinemax Hits", tvg_id="CinemaxHits.us@East",
        guide_url="https://guide.example/us.xml.gz",
    )
    controller.play_items([tv])
    assert _pump_until(
        controller,
        lambda: service.calls == [tv.uri] and controller._now_expires_at > 0,
    )
    assert controller.stream_title == ""

    # Local files never trigger a resolver call.
    service.results = [NowPlaying("Should Not Appear", time.time() + 300)]
    controller.play_items(tracks(1))
    assert _pump_until(controller, lambda: controller.status is PlaybackStatus.PLAYING)
    controller.pump()
    assert service.calls == [tv.uri]
    assert controller.stream_title == ""

    # A resolved title is cleared and ignored after a playback error.
    service.results = [NowPlaying("The Judge", time.time() + 300)]
    controller.play_items([tv])
    assert _pump_until(controller, lambda: controller.stream_title == "The Judge")
    engine.queue(EngineEventType.ERROR, "HTTP 403")
    controller.pump()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.stream_title == ""
    calls_after_error = list(service.calls)
    for _ in range(3):
        controller.pump()
        time.sleep(0.005)
    assert service.calls == calls_after_error


def test_stream_metadata_title_updates_and_clears(make_controller):
    controller, engine, _prefetch = make_controller()
    radio = MediaItem.from_uri(
        "https://radio.example/stream.mp3", "Radio One", kind=MediaKind.AUDIO,
    )
    changes: list[str] = []
    controller.subscribe(lambda: changes.append(controller.stream_title))
    controller.play_items([radio])
    assert controller.stream_title == ""

    engine.stream_title = "Artist - Song"
    controller.pump()
    assert controller.stream_title == "Artist - Song"
    assert changes[-1] == "Artist - Song"

    # Metadata that merely repeats the station name is not worth showing.
    engine.stream_title = "Radio One"
    controller.pump()
    assert controller.stream_title == ""

    engine.stream_title = "Next Song"
    controller.pump()
    assert controller.stream_title == "Next Song"

    controller.stop()
    assert controller.stream_title == ""

    # Local files ignore stream metadata even if a stream tag lingers.
    engine.stream_title = "Lingering Tag"
    controller.play_items(tracks(1))
    controller.pump()
    assert controller.stream_title == ""


def test_playback_error_stops_without_skipping_dead_links(make_controller):
    controller, engine, prefetch = make_controller()
    items = tracks(2)
    controller.play_items(items)
    engine.queue(EngineEventType.ERROR, "HTTP 404")
    controller.pump()

    assert controller.status is PlaybackStatus.STOPPED
    assert controller.current.title == "Track 1"
    assert controller.last_error == "Can't play 'Track 1': HTTP 404"
    assert [item.title for item in engine.loads] == ["Track 1"]  # never skipped to Track 2
    assert items[0].uri in prefetch.invalidated

    # Retry via the error dialog / Play calls the controller command, not a skip.
    controller.play_current()
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.last_error is None
    assert [item.title for item in engine.loads] == ["Track 1", "Track 1"]


def test_prefetched_stream_falls_back_once_then_stops(make_controller):
    settings = Settings(enable_ytdl=True)
    item = youtube_items(1)[0]
    stream = ResolvedStream(video_url="https://media.example/video", expires_at=time.time() + 3600)
    controller, engine, prefetch = make_controller(settings, {item.uri: stream})
    controller.play_items([item])
    assert len(engine.resolved_loads) == 1
    assert controller.status is PlaybackStatus.PLAYING

    engine.queue(EngineEventType.ERROR, "403 Forbidden")
    controller.pump()
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.last_error is None
    assert engine.loads == [item]  # retried through mpv's normal yt-dlp hook
    assert prefetch.invalidated == [item.uri]

    engine.queue(EngineEventType.ERROR, "403 Forbidden")
    controller.pump()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.last_error == f"Can't play '{item.title}': 403 Forbidden"
    assert len(engine.loads) == 1


def test_youtube_error_retries_with_fresh_direct_stream_once(make_controller, monkeypatch):
    settings = Settings(enable_ytdl=True, youtube_quality="480p")
    item = youtube_items(1)[0]
    stream = ResolvedStream(
        video_url="https://media.example/fresh", expires_at=time.time() + 3600,
    )
    calls = []

    def fake_resolve(uri, *, timeout=25.0, quality=None):
        calls.append((uri, quality, timeout))
        return stream

    monkeypatch.setattr(
        "aurorax.services.controller.resolve_youtube_stream", fake_resolve,
    )
    controller, engine, prefetch = make_controller(settings)
    controller.play_items([item])
    assert engine.loads == [item]
    assert engine.resolved_loads == []

    engine.queue(EngineEventType.ERROR, "[youtube] Sign in to confirm you're not a bot")
    controller.pump()
    assert _pump_until(controller, lambda: bool(engine.resolved_loads))
    assert calls == [(item.uri, "480p", 25.0)]
    assert engine.loads == [item]
    assert engine.resolved_loads == [(item, stream)]
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.last_error is None
    assert prefetch.invalidated == [item.uri]

    # A failure of the freshly resolved stream is not retried a second time.
    engine.queue(EngineEventType.ERROR, "403 Forbidden")
    controller.pump()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.last_error == f"Can't play '{item.title}': 403 Forbidden"
    assert len(calls) == 1
    assert len(engine.resolved_loads) == 1


def test_youtube_error_stops_when_direct_retry_fails(make_controller, monkeypatch):
    settings = Settings(enable_ytdl=True)
    item = youtube_items(1)[0]
    calls = []

    def fake_resolve(uri, *, timeout=25.0, quality=None):
        calls.append((uri, quality, timeout))
        raise YtDlpError("Requested format is not available.")

    monkeypatch.setattr(
        "aurorax.services.controller.resolve_youtube_stream", fake_resolve,
    )
    controller, engine, prefetch = make_controller(settings)
    controller.play_items([item])
    engine.queue(EngineEventType.ERROR, "No video or audio streams selected.")
    controller.pump()
    assert _pump_until(controller, lambda: controller.last_error is not None)
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.last_error == (
        f"Can't play '{item.title}': Requested format is not available."
    )
    assert calls == [(item.uri, "720p", 25.0)]
    assert engine.resolved_loads == []
    # Invalidated when the mpv-hook error starts the retry and again when the
    # fresh resolution fails, so a later Retry/Play never reuses a stale URL.
    assert prefetch.invalidated == [item.uri, item.uri]


def test_youtube_retry_result_is_ignored_after_stop(make_controller, monkeypatch):
    settings = Settings(enable_ytdl=True)
    item = youtube_items(1)[0]
    started = threading.Event()
    release = threading.Event()
    stream = ResolvedStream(
        video_url="https://media.example/fresh", expires_at=time.time() + 3600,
    )

    def fake_resolve(uri, *, timeout=25.0, quality=None):
        started.set()
        assert release.wait(2.0)
        return stream

    monkeypatch.setattr(
        "aurorax.services.controller.resolve_youtube_stream", fake_resolve,
    )
    controller, engine, _prefetch = make_controller(settings)
    controller.play_items([item])
    engine.queue(EngineEventType.ERROR, "403 Forbidden")
    controller.pump()
    assert started.wait(1.0)
    controller.stop()
    release.set()
    for _ in range(20):
        controller.pump()
        time.sleep(0.01)
    assert controller.status is PlaybackStatus.STOPPED
    assert engine.resolved_loads == []


def test_prefetch_next_youtube_item_on_loaded(make_controller):
    settings = Settings(enable_ytdl=True)
    first, second = youtube_items(2)
    controller, engine, prefetch = make_controller(settings)
    controller.play_items([first, second])
    engine.queue(EngineEventType.LOADED)
    controller.pump()
    assert prefetch.prefetched == [second.uri]

    # Turning YouTube support off clears the prefetch cache instead.
    controller.set_ytdl_enabled(False)
    assert prefetch.cleared == 1


def test_repeat_all_wraps_manual_next_and_previous(make_controller):
    controller, engine, _prefetch = make_controller()
    controller.set_repeat(RepeatMode.ALL)
    controller.play_items(tracks(3), start=2)
    assert controller.current.title == "Track 3"

    controller.next_track()
    assert controller.current.title == "Track 1"
    controller.previous_track()
    assert controller.current.title == "Track 3"
    assert engine.position == 0.0


def test_previous_restarts_track_instead_of_skipping_when_deep_in(make_controller):
    controller, engine, _prefetch = make_controller()
    controller.play_items(tracks(3), start=1)
    engine.position = 10.0
    loads_before = len(engine.loads)
    controller.previous_track()
    assert controller.current.title == "Track 2"
    assert len(engine.loads) == loads_before
    assert engine.position == 0.0
    assert ("seek_absolute", 0.0) in engine.calls


def test_repeat_one_repeats_auto_end_but_manual_next_advances(make_controller):
    controller, engine, _prefetch = make_controller()
    controller.set_repeat(RepeatMode.ONE)
    controller.play_items(tracks(2))
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current.title == "Track 1"
    assert [item.title for item in engine.loads] == ["Track 1", "Track 1"]

    controller.next_track()
    assert controller.current.title == "Track 2"


def test_shuffle_and_repeat_are_mutually_exclusive_and_persisted(make_controller):
    controller, _engine, _prefetch = make_controller()
    controller.play_items(tracks(4))
    controller.set_repeat(RepeatMode.ALL)
    assert controller.queue.repeat is RepeatMode.ALL

    controller.toggle_shuffle()
    assert controller.queue.shuffle is True
    assert controller.queue.repeat is RepeatMode.OFF
    assert controller._settings.shuffle is True
    assert controller._settings.repeat == "off"

    controller.cycle_repeat()  # OFF -> ALL, which turns shuffle off again
    assert controller.queue.repeat is RepeatMode.ALL
    assert controller.queue.shuffle is False
    assert controller._settings.repeat == "all"
    assert controller._settings.shuffle is False

    controller.cycle_repeat()
    controller.cycle_repeat()
    assert controller.queue.repeat is RepeatMode.OFF


def test_sleep_timer_stops_playback_when_pump_sees_deadline(make_controller):
    controller, engine, _prefetch = make_controller()
    controller.play_items(tracks(2))
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.sleep_remaining is None

    controller.set_sleep_timer(5)
    assert controller.sleep_remaining is not None
    assert 295 <= controller.sleep_remaining <= 300
    controller.pump()
    assert controller.status is PlaybackStatus.PLAYING

    controller._sleep_deadline = time.monotonic() - 1.0
    controller.pump()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.sleep_remaining is None
    assert ("stop",) in engine.calls

    # Cancelling before the deadline keeps playback running.
    controller.play_current()
    controller.set_sleep_timer(5)
    controller.cancel_sleep_timer()
    assert controller.sleep_remaining is None
    controller.pump()
    assert controller.status is PlaybackStatus.PLAYING


def test_changing_youtube_quality_reloads_current_video_and_resumes(make_controller):
    settings = Settings(enable_ytdl=True, youtube_quality="720p")
    item = youtube_items(1)[0]
    controller, engine, prefetch = make_controller(settings)
    controller.play_items([item])
    assert len(engine.loads) == 1
    engine.position = 42.5

    controller.set_ytdl_quality("1080p")
    assert settings.youtube_quality == "1080p"
    assert engine.ytdl_quality == "1080p"
    assert prefetch.quality == "1080p"
    assert prefetch.cleared == 1
    assert engine.loads == [item, item]
    assert controller.status is PlaybackStatus.PLAYING

    engine.queue(EngineEventType.LOADED)
    controller.pump()
    assert engine.position == 42.5
    assert ("seek_absolute", 42.5) in engine.calls

    # Asking for the quality that is already active does not reload again.
    controller.set_ytdl_quality("1080p")
    assert len(engine.loads) == 2


def test_changing_quality_does_not_reload_local_or_non_youtube_media(make_controller):
    settings = Settings(enable_ytdl=True, youtube_quality="720p")
    controller, engine, prefetch = make_controller(settings)
    local = tracks(1)[0]
    controller.play_items([local])
    engine.position = 30.0

    controller.set_ytdl_quality("480p")
    assert settings.youtube_quality == "480p"
    assert engine.ytdl_quality == "480p"
    assert prefetch.quality == "480p"
    assert prefetch.cleared == 1
    assert engine.loads == [local]
    assert controller.status is PlaybackStatus.PLAYING


def test_hardware_decoding_and_volume_commands_reach_engine(make_controller):
    controller, engine, _prefetch = make_controller()
    controller.set_hardware_decoding(False)
    assert controller._settings.hardware_decoding is False
    assert engine.hardware_decoding is False

    controller.set_volume(150)
    assert controller.volume == 100
    assert engine.volume == 100
    controller.toggle_mute()
    assert controller.muted is True
    assert engine.muted is True


def test_switching_videos_does_not_apply_previous_position(tmp_path):
    engine = FakeEngine()
    history = HistoryStore(tmp_path / "history.db")
    try:
        controller = PlayerController(engine, Settings(), history, prefetcher=object())
        a = MediaItem.from_uri("https://youtu.be/AAAAAAAAAAA", "A", kind=MediaKind.VIDEO)
        b = MediaItem.from_uri("https://youtu.be/BBBBBBBBBBB", "B", kind=MediaKind.VIDEO)
        engine.duration = 2400.0

        controller.play_items([a])
        engine.queue(EngineEventType.LOADED)
        engine.position = 1210.0  # 20:10 of 40:00
        controller._last_position_save = 0.0
        controller.pump()
        assert history.position_for(a.uri) == 1210.0

        controller.play_items([b])
        engine.queue(EngineEventType.LOADED)
        controller.pump()
        assert ("seek_absolute", 1210.0) not in engine.calls
        assert history.position_for(b.uri) == 0.0
        assert history.position_for(a.uri) == 1210.0
    finally:
        history.close()


def test_resume_position_saved_and_restored_for_vod_only(tmp_path):
    engine = FakeEngine()
    history = HistoryStore(tmp_path / "history.db")
    try:
        controller = PlayerController(engine, Settings(), history, prefetcher=object())
        local = MediaItem.from_path("/tmp/episode.mp4", "Episode")
        radio = MediaItem.from_uri(
            "https://radio.example/live", "Radio", kind=MediaKind.AUDIO,
        )

        engine.duration = 600.0
        controller.play_items([local])
        engine.queue(EngineEventType.LOADED)
        engine.position = 295.0
        controller._last_position_save = 0.0
        controller.pump()
        assert history.position_for(local.uri) == 295.0
        controller.stop()

        controller.play_items([local])
        engine.queue(EngineEventType.LOADED)
        controller.pump()
        assert ("seek_absolute", 295.0) in engine.calls
        assert "Resumed at 04:55" == controller.resume_notice

        # Reaching the end clears the saved position.
        engine.queue(EngineEventType.ENDED)
        controller.pump()
        assert history.position_for(local.uri) == 0.0

        # A live stream with no finite duration never resumes.
        engine.calls.clear()
        engine.duration = None
        controller.play_items([radio])
        engine.queue(EngineEventType.LOADED)
        engine.position = 295.0
        controller.pump()
        assert ("seek_absolute", 295.0) not in engine.calls
    finally:
        history.close()


def test_audio_only_override_stays_sticky_across_queue_and_resets_on_stop(make_controller):
    controller, engine, _prefetch = make_controller()
    first, second = youtube_items(2)
    controller.play_items([first, second])
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.audio_only is False
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is True
    assert engine.video_enabled is True

    controller.toggle_audio_only()
    assert controller.audio_only is True
    assert controller.audio_only_override is True
    assert engine.video_enabled is False

    # With vid=no mpv still reports the video track available, but it is not
    # selected: that LOADED event must not clear the user's audio-only choice.
    engine.queue(EngineEventType.LOADED, has_video=False, video_available=True)
    controller.pump()
    assert controller.audio_only is True
    assert controller.audio_only_override is True
    assert controller.can_toggle_audio_only is True
    assert engine.video_enabled is False

    # The next queue entry keeps audio-only during its load and LOADED event.
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current is second
    assert controller.audio_only is True
    assert controller.audio_only_override is True
    assert engine.video_enabled is False
    engine.queue(EngineEventType.LOADED, has_video=False, video_available=True)
    controller.pump()
    assert controller.audio_only is True
    assert controller.audio_only_override is True

    # Toggling back restores the video picture for the current item.
    controller.toggle_audio_only()
    assert controller.audio_only is False
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is True
    assert engine.video_enabled is True

    # Choosing audio-only again and stopping resets the session choice; a
    # later Play starts with video restored (nothing is persisted).
    controller.toggle_audio_only()
    assert controller.audio_only_override is True
    controller.stop()
    assert controller.status is PlaybackStatus.STOPPED
    assert controller.audio_only is False
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is False
    controller.play_current()
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.audio_only is False
    assert controller.audio_only_override is False
    assert engine.video_enabled is True
    assert not hasattr(Settings(), "audio_only")
    assert not hasattr(Settings(), "audio_only_override")


def test_audio_only_intrinsic_audio_and_radio_are_not_user_overrides(make_controller):
    controller, engine, _prefetch = make_controller()
    audio = tracks(1)[0]
    video = youtube_items(1)[0]
    radio = MediaItem.from_uri(
        "https://radio.example/live.m3u8", "Radio One", kind=MediaKind.UNKNOWN,
    )
    controller.play_items([audio, video, radio])

    # Local audio starts audio-only without an override and cannot toggle video.
    assert controller.audio_only is True
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is False
    assert engine.video_enabled is False
    engine.queue(EngineEventType.LOADED, has_video=False, video_available=False)
    controller.pump()
    assert controller.audio_only is True
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is False
    controller.toggle_audio_only()
    controller.set_audio_only(True)
    assert controller.audio_only is True
    assert controller.audio_only_override is False
    assert engine.video_enabled is False

    # Moving to a video restores video automatically.
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current is video
    assert controller.audio_only is False
    assert engine.video_enabled is True
    assert controller.can_toggle_audio_only is True

    # An unknown URL like .m3u8 starts provisionally video-capable; once mpv
    # reports no video tracks it becomes intrinsic audio-only, not an override.
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current is radio
    assert controller.audio_only is False
    assert controller.can_toggle_audio_only is True
    assert engine.video_enabled is True
    engine.queue(EngineEventType.LOADED, has_video=False, video_available=False)
    controller.pump()
    assert controller.audio_only is True
    assert controller.audio_only_override is False
    assert controller.can_toggle_audio_only is False
    assert engine.video_enabled is False


def test_audio_only_override_across_mixed_items_and_quality_reload(make_controller):
    settings = Settings(enable_ytdl=True, youtube_quality="720p")
    item = youtube_items(1)[0]
    controller, engine, _prefetch = make_controller(settings)
    audio = tracks(1)[0]
    controller.play_items([item, audio])
    controller.toggle_audio_only()
    assert controller.audio_only_override is True
    assert engine.video_enabled is False

    # Changing YouTube quality reloads the current video but keeps vid hidden.
    engine.position = 20.0
    controller.set_ytdl_quality("480p")
    assert controller.audio_only_override is True
    assert controller.audio_only is True
    assert engine.video_enabled is False
    assert len(engine.loads) == 2

    # Advancing to an intrinsic audio item keeps the override sticky until
    # the user clears it; clearing it leaves intrinsic audio-only in place.
    engine.queue(EngineEventType.ENDED)
    controller.pump()
    assert controller.current is audio
    assert controller.audio_only_override is True
    assert controller.audio_only is True
    assert controller.can_toggle_audio_only is True
    controller.toggle_audio_only()
    assert controller.audio_only_override is False
    assert controller.audio_only is True  # audio file is still audio-only
    assert controller.can_toggle_audio_only is False
    assert engine.video_enabled is False


def test_audio_only_override_survives_youtube_prefetched_and_direct_retries(
    make_controller, monkeypatch
):
    settings = Settings(enable_ytdl=True)
    item = youtube_items(1)[0]
    stream = ResolvedStream(
        video_url="https://media.example/video", expires_at=time.time() + 3600,
    )

    # Prefetched direct stream failing falls back to mpv's normal loader.
    controller, engine, _prefetch = make_controller(settings, {item.uri: stream})
    controller.play_items([item])
    controller.toggle_audio_only()
    assert len(engine.resolved_loads) == 1
    engine.queue(EngineEventType.ERROR, "403 Forbidden")
    controller.pump()
    assert controller.status is PlaybackStatus.PLAYING
    assert controller.audio_only_override is True
    assert controller.audio_only is True
    assert engine.video_enabled is False
    assert engine.loads == [item]

    # A fresh direct-resolution retry also reapplies the hidden-video choice.
    fresh = ResolvedStream(
        video_url="https://media.example/fresh", expires_at=time.time() + 3600,
    )

    def fake_resolve(uri, *, timeout=25.0, quality=None):
        return fresh

    monkeypatch.setattr(
        "aurorax.services.controller.resolve_youtube_stream", fake_resolve,
    )
    controller2, engine2, _prefetch2 = make_controller(settings)
    controller2.play_items([item])
    controller2.toggle_audio_only()
    engine2.queue(
        EngineEventType.ERROR, "[youtube] Sign in to confirm you're not a bot",
    )
    controller2.pump()
    assert _pump_until(controller2, lambda: bool(engine2.resolved_loads))
    assert controller2.status is PlaybackStatus.PLAYING
    assert controller2.audio_only_override is True
    assert controller2.audio_only is True
    assert engine2.video_enabled is False
