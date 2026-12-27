import pytest

from aurorax.core.formatting import episode_sort_key, format_time, natural_key
from aurorax.core.models import (
    MediaItem,
    MediaKind,
    ResolvedStream,
    is_radio_stream,
    is_resumable,
    is_stream_uri,
    kind_for_suffix,
    kind_for_uri,
)


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("http://example.com/stream", True),
        ("https://example.com/live.m3u8", True),
        ("HTTPS://EXAMPLE.COM/a.mp3", True),
        ("rtsp://camera/feed", True),
        ("file:///tmp/song.mp3", False),
        ("/tmp/song.mp3", False),
        ("relative/song.mp3", False),
    ],
)
def test_is_stream_uri(uri, expected):
    assert is_stream_uri(uri) is expected


@pytest.mark.parametrize(
    ("suffix", "expected"),
    [
        (".mp3", MediaKind.AUDIO),
        (".FLAC", MediaKind.AUDIO),
        (".mp4", MediaKind.VIDEO),
        (".MKV", MediaKind.VIDEO),
        (".m3u8", MediaKind.UNKNOWN),
        ("", MediaKind.UNKNOWN),
    ],
)
def test_kind_for_suffix(suffix, expected):
    assert kind_for_suffix(suffix) is expected


def test_kind_for_uri_uses_url_path_for_streams(tmp_path):
    assert kind_for_uri("https://example.com/audio/song.mp3?token=abc") is MediaKind.AUDIO
    assert kind_for_uri("https://example.com/video/clip.MP4") is MediaKind.VIDEO
    assert kind_for_uri("https://example.com/live/channel.m3u8") is MediaKind.UNKNOWN
    song = tmp_path / "track.flac"
    assert kind_for_uri(str(song)) is MediaKind.AUDIO


def test_media_item_from_path(tmp_path):
    path = tmp_path / "My Song.mp3"
    item = MediaItem.from_path(path)
    assert item.uri == str(path)
    assert item.title == "My Song"
    assert item.kind is MediaKind.AUDIO
    assert not item.is_stream

    titled = MediaItem.from_path(path, title="Custom")
    assert titled.title == "Custom"


def test_media_item_from_uri_defaults_and_metadata(tmp_path):
    stream = MediaItem.from_uri("https://radio.example/live", logo="https://img/logo.png",
                                group="News", tvg_id="ch1")
    assert stream.title == "https://radio.example/live"
    assert stream.kind is MediaKind.UNKNOWN
    assert stream.logo == "https://img/logo.png"
    assert stream.group == "News"
    assert stream.tvg_id == "ch1"
    assert stream.is_stream

    local = tmp_path / "clip.mp4"
    local_item = MediaItem.from_uri(str(local))
    assert local_item.title == "clip"
    assert local_item.kind is MediaKind.VIDEO
    assert not local_item.is_stream

    forced = MediaItem.from_uri("https://example.com/item", title="Track", kind=MediaKind.AUDIO)
    assert forced.title == "Track"
    assert forced.kind is MediaKind.AUDIO


def test_resolved_stream_freshness():
    stream = ResolvedStream(video_url="https://v.example/video", expires_at=1000.0)
    assert stream.is_fresh(now=0.0, margin=300.0)
    assert not stream.is_fresh(now=700.0, margin=300.0)  # exactly on the margin
    assert not stream.is_fresh(now=800.0, margin=300.0)
    assert not ResolvedStream(video_url="", expires_at=9999.0).is_fresh(now=0.0)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (None, "00:00"),
        (-5, "00:00"),
        (0, "00:00"),
        (75.9, "01:15"),
        (3599, "59:59"),
        (3600, "1:00:00"),
        (3723, "1:02:03"),
        (360000, "100:00:00"),
    ],
)
def test_format_time(seconds, expected):
    assert format_time(seconds) == expected


@pytest.mark.parametrize("duration,expected", [
    (None, False), (0, False), (-5, False), (90000, False), (600, True),
])
def test_is_resumable_requires_finite_duration(duration, expected):
    local = MediaItem.from_path("/videos/episode.mp4", "Episode")
    assert is_resumable(local, duration) is expected
    assert is_resumable(None, 600) is False


def test_is_resumable_excludes_live_tv_and_radio():
    iptv = MediaItem.from_uri(
        "https://tv.example/live.m3u8", "CNN", tvg_id="CNN.us",
        guide_url="https://guide.example/us.xml.gz",
    )
    radio = MediaItem.from_uri("https://radio.example/live", "Radio", kind=MediaKind.AUDIO)
    youtube = MediaItem.from_uri(
        "https://youtu.be/mfOFfE5viNU", "Video", kind=MediaKind.VIDEO,
    )
    assert is_resumable(iptv, 3600) is False
    assert is_resumable(radio, 3600) is False
    assert is_resumable(youtube, 900) is True


def test_is_radio_stream_matches_audio_streams_only():
    station = MediaItem.from_uri(
        "https://ice1.somafm.com/groovesalad-128-mp3", "Groove Salad",
        logo="https://example.com/favicon.png", kind=MediaKind.AUDIO,
    )
    local_audio = MediaItem.from_path("/music/song.mp3", "Song")
    tv = MediaItem.from_uri("https://tv.example/live.m3u8", "CNN")
    assert is_radio_stream(station) is True
    assert is_radio_stream(local_audio) is False
    assert is_radio_stream(tv) is False
    assert is_radio_stream(None) is False


def test_natural_key_orders_numbers_numerically():
    names = ["track10.mp3", "Track2.mp3", "track1.mp3", "track02.mp3"]
    assert sorted(names, key=natural_key) == [
        "track1.mp3", "Track2.mp3", "track02.mp3", "track10.mp3",
    ]
    assert sorted(["b", "A", "c"], key=natural_key) == ["A", "b", "c"]


def test_episode_sort_key_parses_compact_and_youtube_title_styles():
    assert episode_sort_key("S02E30 - The Lost Lapras [abc].mp4") == (2, 30)
    assert episode_sort_key("show.s2e03.mkv") == (2, 3)
    assert episode_sort_key(
        "The Misty Mermaid ｜ POKÉMON FULL EPISODE 6 ｜ Season 2 [id].mp4"
    ) == (2, 6)
    assert episode_sort_key("Title | EPISODE 10 | Season 2 [id].mp4") == (2, 10)
    assert episode_sort_key("Title | FULL EPISODE 37 | Season 2 [id].mp4") == (2, 37)
    assert episode_sort_key("Episode 12 - Title.mp4") == (0, 12)
    assert episode_sort_key("track10.mp3") is None
    assert episode_sort_key("Season 2 Trailer.mp4") is None
