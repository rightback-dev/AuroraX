import subprocess
import time

import pytest

from aurorax.core.models import MediaKind, ResolvedStream
from aurorax.services import ytdlp
from aurorax.services.ytdlp import (
    YOUTUBE_PLAYER_CLIENTS,
    StreamPrefetcher,
    YtDlpError,
    expand_youtube,
    is_youtube_playlist_url,
    is_youtube_url,
    normalize_youtube_quality,
    resolve_youtube_stream,
    search_youtube,
    search_youtube_playlists,
    youtube_extractor_args,
    youtube_ytdl_args,
    youtube_ytdl_raw_options,
    ytdl_format_for_quality,
)


@pytest.mark.parametrize("quality", ["360p", "480p", "720p", "1080p", "best"])
def test_normalize_quality_accepts_supported_values(quality):
    assert normalize_youtube_quality(quality) == quality


@pytest.mark.parametrize("bad", [None, "", "4k", "720", 720, True])
def test_normalize_quality_falls_back_to_default(bad):
    assert normalize_youtube_quality(bad) == "720p"


def test_youtube_client_helpers_pin_one_client():
    assert YOUTUBE_PLAYER_CLIENTS[0] == "visionos"
    assert youtube_extractor_args() == "youtube:player_client=visionos"
    assert youtube_extractor_args("android_vr") == "youtube:player_client=android_vr"
    assert youtube_ytdl_args("visionos") == [
        "--extractor-args", "youtube:player_client=visionos",
    ]
    assert (
        youtube_ytdl_raw_options()
        == 'extractor-args="youtube:player_client=visionos"'
    )


def test_format_strings_respect_height_caps_and_prefer_h264():
    for quality, height in (("360p", 360), ("480p", 480), ("720p", 720), ("1080p", 1080)):
        fmt = ytdl_format_for_quality(quality)
        assert fmt.startswith(f"bestvideo[height<={height}][vcodec^=avc1]+bestaudio[ext=m4a]/")
        assert f"best[height<={height}][vcodec^=avc1]" in fmt
        assert f"best[height<={height}]/best" in fmt
    best = ytdl_format_for_quality("best")
    assert "height<=" not in best
    assert best.startswith("bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/")
    assert ytdl_format_for_quality() == ytdl_format_for_quality("720p")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/watch?v=abc", True),
        ("https://youtube.com/watch?v=abc", True),
        ("https://m.youtube.com/watch?v=abc", True),
        ("https://music.youtube.com/watch?v=abc", True),
        ("https://youtu.be/abc", True),
        ("https://www.youtube-nocookie.com/embed/abc", True),
        ("https://example.com/watch?v=abc", False),
        ("https://notyoutube.com/watch?v=abc", False),
        ("not a url", False),
    ],
)
def test_is_youtube_url(url, expected):
    assert is_youtube_url(url) is expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/playlist?list=PL123", True),
        ("https://youtube.com/playlist?list=PL123&si=abc", True),
        ("https://www.youtube.com/watch?v=abc&list=PL123", False),
        ("https://www.youtube.com/playlist", False),
        ("https://example.com/playlist?list=PL123", False),
        ("not a url", False),
    ],
)
def test_is_youtube_playlist_url(url, expected):
    assert is_youtube_playlist_url(url) is expected


def install_fake_ytdlp(monkeypatch, stdout="", stderr=""):
    commands = []

    def fake_run(command, timeout):
        commands.append(command)
        return stdout, stderr

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    return commands


SEARCH_PAYLOAD = {
    "entries": [
        {"ie_key": "Youtube", "id": "abc123", "title": "Song A",
         "channel": "Channel A", "duration": 125},
        {"ie_key": "Youtube", "id": "live789", "title": "Live Now",
         "channel": "News", "live_status": "is_live"},
        {"ie_key": "Youtube", "id": "abc123", "title": "Duplicate"},
        {"ie_key": "Youtube", "id": "priv", "title": "[Private video]"},
        {"ie_key": "Youtube", "id": "up1", "title": "Upcoming", "live_status": "is_upcoming"},
        {"ie_key": "YoutubeTab", "id": "chan", "title": "Channel result"},
        {"ie_key": "Youtube", "title": "No id"},
    ],
}


def test_search_youtube_filters_and_formats(monkeypatch):
    import json

    commands = install_fake_ytdlp(monkeypatch, json.dumps(SEARCH_PAYLOAD))
    result = search_youtube("hello world", limit=5)
    assert result.query == "hello world"
    assert len(commands) == 1
    assert commands[0][-1] == "ytsearch5:hello world"
    assert "--flat-playlist" in commands[0]
    assert commands[0][commands[0].index("--extractor-args") + 1] == (
        "youtube:player_client=visionos"
    )

    assert [item.title for item in result.items] == ["Song A", "Live Now"]
    first = result.items[0]
    assert first.uri == "https://www.youtube.com/watch?v=abc123"
    assert first.group == "Channel A · 02:05"
    assert first.logo == "https://i.ytimg.com/vi/abc123/maxresdefault.jpg"
    assert first.kind is MediaKind.UNKNOWN
    second = result.items[1]
    assert second.group == "News · LIVE"


def test_search_youtube_respects_limit(monkeypatch):
    import json

    commands = install_fake_ytdlp(monkeypatch, json.dumps(SEARCH_PAYLOAD))
    result = search_youtube("hello", limit=1)
    assert len(result.items) == 1
    assert commands[0][-1] == "ytsearch1:hello"

    commands = install_fake_ytdlp(monkeypatch, json.dumps(SEARCH_PAYLOAD))
    result = search_youtube("hello", limit=500)
    assert commands[0][-1] == "ytsearch100:hello"
    assert len(result.items) == 2  # only two usable entries exist


def test_search_youtube_music_mode(monkeypatch):
    import json

    commands = install_fake_ytdlp(monkeypatch, json.dumps(SEARCH_PAYLOAD))
    result = search_youtube("jazz", mode="music", limit=5)
    assert commands[0][-1] == "https://music.youtube.com/search?q=jazz"
    assert result.items[0].kind is MediaKind.AUDIO
    assert result.items[0].group == "YouTube Music"


def test_search_youtube_no_results_raises(monkeypatch):
    import json

    install_fake_ytdlp(monkeypatch, json.dumps({"entries": []}))
    with pytest.raises(YtDlpError, match="No YouTube videos were found"):
        search_youtube("nothing")



def test_search_youtube_validates_input(monkeypatch):
    with pytest.raises(YtDlpError, match="Type something"):
        search_youtube("   ")
    with pytest.raises(ValueError):
        search_youtube("query", mode="anime")


def test_expand_youtube_playlist(monkeypatch):
    import json

    payload = {
        "title": "My Playlist",
        "entries": [
            {"id": "one", "title": "First"},
            {"id": "two", "title": "Second", "webpage_url": "https://www.youtube.com/watch?v=two"},
            {"id": "bad", "title": "[Deleted video]"},
            {"id": "chan", "title": "Channel", "webpage_url": "https://www.youtube.com/channel/UC123"},
        ],
    }
    commands = install_fake_ytdlp(monkeypatch, json.dumps(payload))
    result = expand_youtube("https://www.youtube.com/playlist?list=PL1")
    assert result.title == "My Playlist"
    assert [item.title for item in result.items] == ["First", "Second"]
    assert result.items[0].uri == "https://www.youtube.com/watch?v=one"
    assert result.items[0].group == "YouTube · My Playlist"
    assert "--flat-playlist" in commands[0]
    assert commands[0][commands[0].index("--extractor-args") + 1] == (
        "youtube:player_client=visionos"
    )


def test_expand_youtube_single_video_and_empty_playlist(monkeypatch):
    import json

    install_fake_ytdlp(monkeypatch, json.dumps({"id": "abc", "title": "Single"}))
    result = expand_youtube("https://youtu.be/abc")
    assert result.title == "Single"
    assert len(result.items) == 1
    assert result.items[0].uri == "https://www.youtube.com/watch?v=abc"

    install_fake_ytdlp(monkeypatch, json.dumps({"title": "Empty", "entries": []}))
    with pytest.raises(YtDlpError, match="empty or unavailable"):
        expand_youtube("https://www.youtube.com/playlist?list=empty")


def test_resolve_youtube_stream_separate_video_and_audio(monkeypatch):
    import json

    payload = {
        "requested_formats": [
            {"url": "https://media.example/video?expire=2000000000", "vcodec": "avc1", "acodec": "none"},
            {"url": "https://media.example/audio?expire=2000000500", "vcodec": "none",
             "acodec": "mp4a", "http_headers": {"User-Agent": "TestUA"}},
        ],
    }
    commands = install_fake_ytdlp(monkeypatch, json.dumps(payload))
    stream = resolve_youtube_stream("https://youtu.be/abc", quality="480p")
    assert stream.video_url == "https://media.example/video?expire=2000000000"
    assert stream.audio_url == "https://media.example/audio?expire=2000000500"
    assert stream.user_agent == ""
    assert stream.expires_at == 2_000_000_000.0
    command = commands[0]
    assert "--dump-single-json" in command
    assert command[command.index("--extractor-args") + 1] == (
        "youtube:player_client=visionos"
    )
    assert "height<=480" in " ".join(command)


def test_resolve_youtube_stream_combined_and_errors(monkeypatch):
    import json

    combined = {"url": "https://media.example/combined", "vcodec": "avc1", "acodec": "mp4a"}
    install_fake_ytdlp(monkeypatch, json.dumps(combined))
    stream = resolve_youtube_stream("https://youtu.be/abc")
    assert stream.video_url == "https://media.example/combined"
    assert stream.audio_url is None
    assert stream.expires_at > time.time()

    install_fake_ytdlp(monkeypatch, json.dumps({"requested_formats": [
        {"url": "https://media.example/video", "vcodec": "avc1", "acodec": "none"},
    ]}))
    with pytest.raises(YtDlpError, match="video-only"):
        resolve_youtube_stream("https://youtu.be/abc")

    install_fake_ytdlp(monkeypatch, json.dumps({"formats": []}))
    with pytest.raises(YtDlpError, match="Couldn't resolve direct stream URLs"):
        resolve_youtube_stream("https://youtu.be/abc")


def test_resolve_youtube_stream_falls_back_after_bot_check(monkeypatch):
    import json

    combined = {"url": "https://media.example/combined", "vcodec": "avc1", "acodec": "mp4a"}
    calls = []

    def fake_run(command, timeout):
        calls.append(command)
        client = command[command.index("--extractor-args") + 1].split("=", 1)[1]
        assert "," not in client  # each attempt must pin a single player client
        if len(calls) == 1:
            assert client == "visionos"
            return "", "ERROR: [youtube] abc: Sign in to confirm you're not a bot"
        assert client == "android_vr"
        return json.dumps(combined), ""

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    stream = resolve_youtube_stream("https://youtu.be/abc", timeout=25.0)
    assert stream.video_url == "https://media.example/combined"
    assert len(calls) == 2
    # Every retry keeps the same quality selector.
    assert "--format" in calls[0] and "--format" in calls[1]
    assert calls[0][calls[0].index("--format") + 1] == calls[1][calls[1].index("--format") + 1]


def test_resolve_youtube_stream_falls_back_after_unusable_format(monkeypatch):
    import json

    calls = []

    def fake_run(command, timeout):
        calls.append(command)
        if len(calls) == 1:
            return json.dumps({"requested_formats": [{
                "url": "https://media.example/video-only",
                "vcodec": "avc1", "acodec": "none",
            }]}), ""
        return json.dumps({"url": "https://media.example/combined",
                           "vcodec": "avc1", "acodec": "mp4a"}), ""

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    stream = resolve_youtube_stream("https://youtu.be/abc", timeout=25.0)
    assert stream.video_url == "https://media.example/combined"
    assert len(calls) == 2


def test_resolve_youtube_stream_reports_error_after_all_clients(monkeypatch):
    calls = []

    def fake_run(command, timeout):
        calls.append(command)
        return "", "ERROR: [youtube] abc: Sign in to confirm you're not a bot"

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    with pytest.raises(YtDlpError, match="not a bot"):
        resolve_youtube_stream("https://youtu.be/abc", timeout=60.0)
    clients = [
        command[command.index("--extractor-args") + 1].split("=", 1)[1]
        for command in calls
    ]
    assert clients == list(YOUTUBE_PLAYER_CLIENTS)


def test_resolve_youtube_stream_shares_deadline_across_clients(monkeypatch):
    clock = [0.0]
    calls = []

    def fake_run(command, timeout):
        calls.append((command, timeout))
        clock[0] += 22.0
        return "", "ERROR: [youtube] abc: Sign in to confirm you're not a bot"

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    monkeypatch.setattr(ytdlp.time, "monotonic", lambda: clock[0])
    with pytest.raises(YtDlpError, match="not a bot"):
        resolve_youtube_stream("https://youtu.be/abc", timeout=25.0)
    # Only 3 seconds of budget remains, below the minimum needed to start
    # another client extraction.
    assert len(calls) == 1
    assert calls[0][1] == pytest.approx(25.0)


def test_run_ytdlp_nice_prefix_and_errors(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "out\n", "err\n")

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)
    monkeypatch.setattr(ytdlp, "_NICE", "/usr/bin/nice")
    stdout, stderr = ytdlp._run_ytdlp(["yt-dlp", "--version"], timeout=3)
    assert (stdout, stderr) == ("out", "err\n")
    assert calls[0][0] == ["/usr/bin/nice", "-n", "10", "yt-dlp", "--version"]
    assert calls[0][1]["timeout"] == 3

    ytdlp._run_ytdlp(["yt-dlp", "--version"], timeout=3, low_priority=False)
    assert calls[1][0] == ["yt-dlp", "--version"]

    def missing(command, **kwargs):
        raise FileNotFoundError("yt-dlp")

    monkeypatch.setattr(ytdlp.subprocess, "run", missing)
    with pytest.raises(YtDlpError, match="was not found"):
        ytdlp._run_ytdlp(["yt-dlp"], timeout=3)

    def timeout(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 3)

    monkeypatch.setattr(ytdlp.subprocess, "run", timeout)
    with pytest.raises(YtDlpError) as excinfo:
        ytdlp._run_ytdlp(["yt-dlp"], timeout=3)
    assert str(excinfo.value) == "Timed out waiting for yt-dlp."


def test_stream_prefetcher_caches_and_quality_changes(monkeypatch):
    monkeypatch.setattr(ytdlp, "low_memory", lambda threshold=512: False)
    calls = []
    seen_events = []

    def resolver(uri, *, quality=None, timeout=25.0):
        calls.append((uri, quality))
        seen_events.append(uri)
        return ResolvedStream(video_url="https://v.example/" + quality, expires_at=time.time() + 3600)

    prefetcher = StreamPrefetcher(resolver, quality="720p", timeout=1)
    try:
        uri = "https://youtu.be/abc"
        prefetcher.prefetch(uri)
        deadline = time.time() + 3
        stream = None
        while stream is None and time.time() < deadline:
            stream = prefetcher.get(uri)
            time.sleep(0.01)
        assert stream is not None
        assert stream.video_url == "https://v.example/720p"
        assert calls == [(uri, "720p")]

        # Already cached and fresh: no extra resolver work.
        prefetcher.prefetch(uri)
        time.sleep(0.05)
        assert calls == [(uri, "720p")]

        prefetcher.set_quality("480p")
        assert prefetcher.get(uri) is None
        prefetcher.prefetch(uri)
        deadline = time.time() + 3
        stream = None
        while stream is None and time.time() < deadline:
            stream = prefetcher.get(uri)
            time.sleep(0.01)
        assert stream is not None
        assert stream.video_url == "https://v.example/480p"
        assert calls[-1] == (uri, "480p")

        prefetcher.invalidate(uri)
        assert prefetcher.get(uri) is None
        prefetcher.prefetch(uri)
        time.sleep(0.05)
        prefetcher.clear()
        assert prefetcher.get(uri) is None
    finally:
        prefetcher.close()


def test_stream_prefetcher_skips_low_memory(monkeypatch):
    monkeypatch.setattr(ytdlp, "low_memory", lambda threshold=512: True)
    calls = []

    def resolver(uri, *, quality=None, timeout=25.0):
        calls.append(uri)
        return ResolvedStream(video_url="https://v", expires_at=time.time() + 3600)

    prefetcher = StreamPrefetcher(resolver)
    try:
        prefetcher.prefetch("https://youtu.be/abc")
        time.sleep(0.05)
        assert calls == []
        assert prefetcher.get("https://youtu.be/abc") is None

        # Dropping a queued item when memory becomes tight happens at worker run.
        monkeypatch.setattr(ytdlp, "low_memory", lambda threshold=512: False)
        prefetcher.prefetch("https://youtu.be/abc")
        deadline = time.time() + 3
        while prefetcher.get("https://youtu.be/abc") is None and time.time() < deadline:
            time.sleep(0.01)
        assert prefetcher.get("https://youtu.be/abc") is not None
    finally:
        prefetcher.close()


PLAYLIST_SEARCH_PAYLOAD = {
    "entries": [
        {
            "ie_key": "YoutubeTab",
            "_type": "url",
            "id": "PL123",
            "title": "Morning Lo-Fi",
            "channel": "Soul Lo Fi",
            "url": "https://www.youtube.com/playlist?list=PL123",
            "thumbnails": [
                {"url": "https://i.ytimg.com/vi/a/mqdefault.jpg", "width": 320},
                {"url": "https://i.ytimg.com/vi/a/hq720.jpg", "width": 720},
            ],
            "playlist_count": 54,
        },
        {
            "ie_key": "YoutubeTab",
            "_type": "url",
            "id": "PL456",
            "title": "Jazz Covers",
            "channel": "Jazz Channel",
            "url": "https://www.youtube.com/playlist?list=PL456",
            "thumbnails": [{"url": "https://i.ytimg.com/vi/b/mqdefault.jpg", "width": 320}],
        },
        {"ie_key": "YoutubeTab", "_type": "url", "id": "PL123", "title": "Duplicate"},
        {"ie_key": "YoutubeTab", "_type": "url", "id": "PLbad", "title": "[Deleted video]"},
        {"ie_key": "YoutubeTab", "_type": "url", "title": "No id"},
    ],
}


def test_search_youtube_playlists_parses_rows(monkeypatch):
    import json

    commands = install_fake_ytdlp(monkeypatch, json.dumps(PLAYLIST_SEARCH_PAYLOAD))
    result = search_youtube_playlists("lofi", limit=5, fetch_counts=False)
    assert result.query == "lofi"
    assert len(commands) == 1
    command = commands[0]
    assert command[-1].startswith("https://www.youtube.com/results?")
    assert "search_query=lofi" in command[-1]
    assert "sp=EgIQAw%253D%253D" in command[-1] or "sp=EgIQAw%3D%3D" in command[-1]
    assert "--playlist-end" in command
    assert command[command.index("--extractor-args") + 1] == (
        "youtube:player_client=visionos"
    )

    assert [p.title for p in result.playlists] == ["Morning Lo-Fi", "Jazz Covers"]
    first, second = result.playlists
    assert first.uri == "https://www.youtube.com/playlist?list=PL123"
    assert first.channel == "Soul Lo Fi"
    assert first.video_count == 54
    assert first.subtitle() == "Soul Lo Fi · 54 videos"
    assert first.logo == "https://i.ytimg.com/vi/a/maxresdefault.jpg"
    item = first.to_item()
    assert item.uri == first.uri
    assert item.logo == first.logo
    assert item.group == "Soul Lo Fi · 54 videos"
    assert second.video_count is None
    assert second.subtitle() == "Jazz Channel · Playlist"
    assert second.logo == "https://i.ytimg.com/vi/b/maxresdefault.jpg"


def test_thumbnail_url_candidates_prefer_highest_resolution():
    from aurorax.services.ytdlp import (
        thumbnail_url_candidates,
        youtube_thumbnail_urls,
    )

    assert youtube_thumbnail_urls("abc123") == [
        "https://i.ytimg.com/vi/abc123/maxresdefault.jpg",
        "https://i.ytimg.com/vi/abc123/hq720.jpg",
        "https://i.ytimg.com/vi/abc123/sddefault.jpg",
        "https://i.ytimg.com/vi/abc123/hqdefault.jpg",
        "https://i.ytimg.com/vi/abc123/mqdefault.jpg",
    ]
    # Existing cached mqdefault URLs from saved playlists upgrade automatically.
    assert thumbnail_url_candidates(
        "https://i.ytimg.com/vi/abc123/mqdefault.jpg"
    )[0] == "https://i.ytimg.com/vi/abc123/maxresdefault.jpg"
    assert thumbnail_url_candidates("https://example.com/logo.png") == [
        "https://example.com/logo.png"
    ]


def test_search_youtube_playlists_fills_missing_counts(monkeypatch):
    import json

    payload = {
        "entries": [{
            "ie_key": "YoutubeTab",
            "_type": "url",
            "id": "PL456",
            "title": "Jazz Covers",
            "channel": "Jazz Channel",
            "url": "https://www.youtube.com/playlist?list=PL456",
        }],
    }
    calls = []

    def fake_run(command, timeout):
        calls.append(command)
        if "--playlist-end" in command and "1" in command and command[-1].endswith("PL456"):
            return json.dumps({"title": "Jazz Covers", "playlist_count": 12}), ""
        return json.dumps(payload), ""

    monkeypatch.setattr(ytdlp, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(ytdlp, "_run_ytdlp", fake_run)
    result = search_youtube_playlists("jazz", limit=3)
    assert result.playlists[0].video_count == 12
    assert len(calls) == 2
    for command in calls:
        assert command[command.index("--extractor-args") + 1] == (
            "youtube:player_client=visionos"
        )


def test_search_youtube_playlists_errors(monkeypatch):
    import json

    with pytest.raises(YtDlpError, match="Type something"):
        search_youtube_playlists("   ")
    install_fake_ytdlp(monkeypatch, json.dumps({"entries": []}))
    with pytest.raises(YtDlpError, match="No YouTube playlists were found"):
        search_youtube_playlists("nothing", fetch_counts=False)
