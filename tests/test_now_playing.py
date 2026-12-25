"""Station now-playing providers and the combined resolver service."""
from __future__ import annotations

import json

from aurorax.core.epg import Programme
from aurorax.core.models import MediaItem
from aurorax.services.now_playing import NowPlayingService, detect_station


def _syncsafe(value: int) -> bytes:
    return bytes([
        (value >> 21) & 0x7F, (value >> 14) & 0x7F,
        (value >> 7) & 0x7F, value & 0x7F,
    ])


def make_id3_text(text: str) -> bytes:
    payload = b"\x03" + text.encode("utf-8")
    frame = b"TEXT" + _syncsafe(len(payload)) + b"\x00\x00" + payload
    return b"ID3\x04\x00\x00" + _syncsafe(len(frame)) + frame


RTL_SONG = json.dumps({
    "songInfo": {
        "show": {"prg_title": "The Flight"},
        "present": {
            "class": "Music", "mus_art_name": "Annalisa",
            "mus_sng_title": "Ragazza",
        },
    }
})


def test_detect_station_matches_supported_broadcasters():
    rtl_tv = MediaItem.from_uri(
        "https://dd782ed59e2a4e86aabf6fc508674b59.msvdn.net/live/S97044836/tbbP8T1ZRPBL/playlist_video.m3u8",
        "RTL 102.5 TV (1080p)",
    )
    rtl_radio = MediaItem.from_uri(
        "https://streamingv2.shoutcast.com/rtl-1025", "RTL 102.5 [Mobile 48kbps]",
    )
    italia = MediaItem.from_uri("https://stream.example/live", "Radio Italia solomusicaitaliana")
    italia_host = MediaItem.from_uri("https://www.radioitalia.it/live", "Station")
    unrelated = MediaItem.from_uri("https://stream.example/other", "Allzic Radio Italia")
    local = MediaItem(uri="/music/song.mp3", title="RTL 102.5")

    assert detect_station(rtl_tv) == "rtl"
    assert detect_station(rtl_radio) == "rtl"
    assert detect_station(italia) == "radioitalia"
    assert detect_station(italia_host) == "radioitalia"
    assert detect_station(unrelated) is None
    assert detect_station(local) is None


def test_detect_station_ignores_distinct_channels_with_similar_names():
    # These are separate channels in the bundled IPTV list with their own
    # music; attaching the main station's provider would show the wrong song.
    false_positives = [
        MediaItem.from_uri(
            "https://585b674743bbb.streamlock.net/9054/9054/playlist.m3u8",
            "Radio Italia Cina Tv",
        ),
        MediaItem.from_uri(
            "https://radioitalia-samsungitaly.amagi.tv/playlist.m3u8",
            "Radio Italia Trend",
        ),
        MediaItem.from_uri(
            "https://stream.example/radioitalia-trend/live.m3u8",
            "Channel 99",
        ),
        MediaItem.from_uri(
            "https://dd782ed59e2a4e86aabf6fc508674b59.msvdn.net/live/S38122967/2lyQRIAAGgRR/playlist.m3u8",
            "RTL 102.5 Traffic",
        ),
        MediaItem.from_uri(
            "https://streamcdng14-dd782ed59e2a4e86aabf6fc508674b59.msvdn.net/live/S82929343/cAcsSu4Wecc5/chunklist_b5256000.m3u8",
            "RTL 102.5 + Plus",
        ),
        MediaItem.from_uri(
            "https://stream.example/rtl-1025-best/live.m3u8",
            "RTL 102.5 Best",
        ),
    ]
    for item in false_positives:
        assert detect_station(item) is None, item.title

    # Main station identities still resolve from title or URL identity.
    assert detect_station(MediaItem.from_uri(
        "https://stream.example/tv", "RadioItaliaTV",
    )) == "radioitalia"
    assert detect_station(MediaItem.from_uri(
        "https://stream.example/rtl-1025", "Channel 42",
    )) == "rtl"
    assert detect_station(MediaItem.from_uri(
        "https://stream.example/live", "RTL 102.5",
    )) == "rtl"


def test_radioitalia_provider_reads_onair_json_and_caches():
    now = 1_800_000_000.0
    clock = [now]
    calls: list[str] = []

    def fetch_text(url: str) -> str:
        calls.append(url)
        return json.dumps({
            "program": "Francesca Leto e Mauro Marino",
            "title": "L'AMORE NON MI BASTA",
            "artist": "Emma",
        })

    service = NowPlayingService(clock=lambda: clock[0], fetch_text=fetch_text)
    item = MediaItem.from_uri("https://stream.example/live", "Radio Italia")
    assert service.can_resolve(item)
    result = service.resolve(item)
    assert result.title == "Emma - L'AMORE NON MI BASTA"
    assert result.expires_at == now + 20
    assert calls == ["https://www.radioitalia.it/onAir"]

    # Cached until the refresh interval passes.
    clock[0] = now + 10
    assert service.resolve(item).title == "Emma - L'AMORE NON MI BASTA"
    assert len(calls) == 1

    clock[0] = now + 21
    assert service.resolve(item).title == "Emma - L'AMORE NON MI BASTA"
    assert len(calls) == 2


def test_radioitalia_provider_falls_back_to_program_name():
    service = NowPlayingService(
        clock=lambda: 1_800_000_000.0,
        fetch_text=lambda _url: json.dumps({"program": "Musica Italiana"}),
    )
    item = MediaItem.from_uri("https://stream.example/live", "Radio Italia")
    assert service.resolve(item).title == "Musica Italiana"


def test_rtl_probe_follows_hls_playlists_and_parses_embedded_song():
    now = 1_800_000_000.0
    playlist = "https://cdn.example/live/channel/playlist_video.m3u8"
    master = "\n".join([
        "#EXTM3U",
        "#EXT-X-STREAM-INF:BANDWIDTH=3256000",
        "high/chunklist.m3u8",
        "#EXT-X-STREAM-INF:BANDWIDTH=732000",
        "low/chunklist.m3u8",
    ])
    variant = "https://cdn.example/live/channel/low/chunklist.m3u8"
    media = "\n".join([
        "#EXTM3U",
        "#EXTINF:3.0,",
        "seg-1.ts",
        "#EXTINF:3.0,",
        "seg-2.ts",
        "#EXTINF:3.0,",
        "seg-3.ts",
    ])
    segment = "https://cdn.example/live/channel/low/seg-2.ts"
    fetched_text: list[str] = []
    fetched_bytes: list[tuple[str, int]] = []

    def fetch_text(url: str) -> str:
        fetched_text.append(url)
        if url == playlist:
            return master
        if url == variant:
            return media
        raise AssertionError(f"unexpected text fetch: {url}")

    def fetch_bytes(url: str, limit: int) -> bytes:
        fetched_bytes.append((url, limit))
        return make_id3_text(RTL_SONG)

    service = NowPlayingService(
        clock=lambda: now, fetch_text=fetch_text, fetch_bytes=fetch_bytes,
    )
    item = MediaItem.from_uri(playlist, "RTL 102.5 TV (1080p)")
    result = service.resolve(item)
    assert result.title == "Annalisa - Ragazza"
    assert fetched_text == [playlist, variant]
    assert fetched_bytes == [(segment, 128 * 1024)]
    assert result.expires_at == now + 20


def test_rtl_shoutcast_uses_official_hls_when_main_station():
    now = 1_800_000_000.0
    api_url = "https://cloud.rtl.it/api-play.rtl.it/media/1.0/live/1/radiovisione/-1/0/"
    hls = "https://cdn.example/rtl/playlist_audio.m3u8"
    media = "#EXTM3U\n#EXTINF:3,\nseg-1.aac\n#EXTINF:3,\nseg-2.aac\n"
    calls: list[str] = []

    def fetch_text(url: str) -> str:
        calls.append(url)
        if url == api_url:
            return json.dumps({"data": {"mediaInfo": {"uri": hls}}})
        if url == hls:
            return media
        raise AssertionError(f"unexpected text fetch: {url}")

    def fetch_bytes(url: str, limit: int) -> bytes:
        assert url == "https://cdn.example/rtl/seg-1.aac"
        return make_id3_text(RTL_SONG)

    service = NowPlayingService(
        clock=lambda: now, fetch_text=fetch_text, fetch_bytes=fetch_bytes,
    )
    item = MediaItem.from_uri(
        "https://streamingv2.shoutcast.com/rtl-1025", "RTL 102.5 [Mobile 48kbps]",
    )
    assert service.resolve(item).title == "Annalisa - Ragazza"
    assert calls[0] == api_url


class FakeEpg:
    def __init__(self, programme: Programme | None = None) -> None:
        self.programme = programme
        self.calls: list[str] = []

    def lookup(self, item: MediaItem, now: float | None = None) -> Programme | None:
        self.calls.append(item.tvg_id or "")
        return self.programme


def test_service_combines_station_failure_with_epg_and_caches():
    now = 1_800_000_000.0
    guide_url = "https://guide.example/us.xml.gz"
    epg = FakeEpg(Programme(
        channel="CinemaxHits.us@East", start=now - 600, stop=now + 3600,
        title="2012: Doomsday", is_movie=True,
    ))

    def broken_text(url: str) -> str:
        raise OSError("offline")

    service = NowPlayingService(
        epg=epg, clock=lambda: now, fetch_text=broken_text,
        fetch_bytes=lambda _u, _l: b"",
    )
    tv = MediaItem.from_uri(
        "https://tv.example/cinemax", "Cinemax Hits", tvg_id="CinemaxHits.us@East",
        guide_url=guide_url,
    )
    result = service.resolve(tv)
    assert result.title == "2012: Doomsday"
    assert result.expires_at == now + 3600
    assert service.resolve(tv) == result
    assert epg.calls == ["CinemaxHits.us@East"]

    # A station lookup failure still falls back to EPG programme data.
    rtl_tv = MediaItem.from_uri(
        "https://dd782ed59e2a4e86aabf6fc508674b59.msvdn.net/live/S97044836/tbbP8T1ZRPBL/playlist_video.m3u8",
        "RTL 102.5 TV (1080p)", tvg_id="CinemaxHits.us@East", guide_url=guide_url,
    )
    fallback = service.resolve(rtl_tv)
    assert fallback.title == "2012: Doomsday"

    # No guide + no station provider => nothing to resolve.
    plain = MediaItem.from_uri("https://tv.example/plain", "Plain TV")
    assert not service.can_resolve(plain)
    plain_result = service.resolve(plain)
    assert plain_result.title == ""
    assert plain_result.expires_at > now


def test_rtl_provider_failure_falls_back_to_epg():
    now = 1_800_000_000.0
    epg = FakeEpg(Programme(
        channel="RTL1025TV.it", start=now - 600, stop=now + 1800,
        title="The Flight",
    ))
    def offline(_url: str) -> str:
        raise OSError("offline")

    service = NowPlayingService(epg=epg, clock=lambda: now, fetch_text=offline)
    item = MediaItem.from_uri(
        "https://cdn.example/live/playlist.m3u8", "RTL 102.5 TV (1080p)",
        tvg_id="RTL1025TV.it", guide_url="https://guide.example/it.xml.gz",
    )
    assert service.resolve(item).title == "The Flight"


def test_detect_station_matches_radio_bruno_by_title_or_stream_identity():
    by_title = MediaItem.from_uri(
        "https://router.xdevel.com/video0s975758-473/stream/playlist.m3u8",
        "Radio Bruno Tv",
    )
    renamed = MediaItem.from_uri(
        "https://router.xdevel.com/video0s975758-473/stream/playlist.m3u8",
        "Italian Channel 42",
    )
    radio = MediaItem.from_uri("https://stream.example/radiobruno-live", "Radio Bruno")
    unrelated = MediaItem.from_uri("https://stream.example/other", "Allzic Radio Bruno")

    assert detect_station(by_title) == "radiobruno"
    assert detect_station(renamed) == "radiobruno"
    assert detect_station(radio) == "radiobruno"
    assert detect_station(unrelated) is None


def test_radiobruno_provider_uses_current_song_then_programme_fallback():
    now = 1_800_000_000.0
    song_url = "https://meta1.xdevel.com/song/current/radio-bruno"
    program_url = "https://meta1.xdevel.com/program/current/radio-bruno"
    calls: list[str] = []

    def fetch_song(url: str) -> str:
        calls.append(url)
        if url == song_url:
            return json.dumps({
                "success": True,
                "result": {"artist": "NO DOUBT", "title": "IT'S MY LIFE"},
            })
        raise AssertionError(f"unexpected fetch: {url}")

    service = NowPlayingService(clock=lambda: now, fetch_text=fetch_song)
    item = MediaItem.from_uri(
        "https://router.xdevel.com/video0s975758-473/stream/playlist.m3u8",
        "Radio Bruno Tv",
    )
    result = service.resolve(item)
    assert result.title == "NO DOUBT - IT'S MY LIFE"
    assert result.expires_at == now + 20
    assert calls == [song_url]

    # When the song endpoint fails or has no current track, the current
    # programme title is used instead.
    def fetch_program(url: str) -> str:
        calls.append(url)
        if url == song_url:
            raise OSError("song backend down")
        if url == program_url:
            return json.dumps({
                "success": True,
                "result": {"title": "Drive Time", "description": "With ..."},
            })
        raise AssertionError(f"unexpected fetch: {url}")

    fallback = NowPlayingService(clock=lambda: now, fetch_text=fetch_program)
    calls.clear()
    result = fallback.resolve(item)
    assert result.title == "Drive Time"
    assert calls == [song_url, program_url]
