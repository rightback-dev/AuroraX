"""Working playlist persistence, new settings fields and Radio Browser ordering."""
from aurorax.core.models import MediaItem, MediaKind
from aurorax.storage.playlist_state import load_playlist, save_playlist
from aurorax.storage.settings import Settings


def test_save_and_load_working_playlist(tmp_path):
    path = tmp_path / "playlist.json"
    items = [
        MediaItem("/music/one.mp3", "One", MediaKind.AUDIO),
        MediaItem.from_uri(
            "https://tv.example/live", "TV One", logo="https://img.example/logo.png",
            group="News", tvg_id="TVOne.us", guide_url="https://guide.example/us.xml.gz",
            kind=MediaKind.VIDEO,
        ),
    ]
    assert save_playlist(path, items, current_uri=items[1].uri, position=42.5)
    state = load_playlist(path)
    assert state.items == tuple(items)
    assert state.current_uri == items[1].uri
    assert state.position == 42.5


def test_load_playlist_ignores_corrupt_and_partial_data(tmp_path):
    path = tmp_path / "playlist.json"
    assert load_playlist(path).items == ()
    path.write_text("{not json", encoding="utf-8")
    assert load_playlist(path).items == ()
    path.write_text(
        '{"items": [{"uri": "", "title": "bad"}, {"uri": "/ok.mp3", "title": "OK", "kind": "bogus"}, 7],'
        ' "current_uri": "/ok.mp3", "position": "oops"}',
        encoding="utf-8",
    )
    state = load_playlist(path)
    assert len(state.items) == 1
    assert state.items[0].uri == "/ok.mp3"
    assert state.items[0].kind is MediaKind.AUDIO
    assert state.position == 0.0


def test_settings_new_fields_validate():
    data = Settings.from_dict({
        "radio_sort": "bitrate",
        "playback_speed": 1.5,
        "audio_normalize": True,
    })
    assert data.radio_sort == "bitrate"
    assert data.playback_speed == 1.5
    assert data.audio_normalize is True
    bad = Settings.from_dict({
        "radio_sort": "invalid",
        "playback_speed": 9,
        "audio_normalize": "yes",
    })
    assert bad.radio_sort == "clickcount"
    assert bad.playback_speed == 2.0
    assert bad.audio_normalize is False


def test_radio_browser_passes_sort_order(monkeypatch):
    from aurorax.services.radio_browser import RadioBrowser

    browser = RadioBrowser()
    seen = []

    def fake_get(params):
        seen.append(dict(params))
        return []

    monkeypatch.setattr(browser, "_get", fake_get)
    monkeypatch.setattr(browser, "_fallback", lambda query, limit: [])
    browser.search("jazz", "Italy", order="bitrate")
    assert seen[-1]["order"] == "bitrate"
    assert seen[-1]["reverse"] == "true"
    browser.search("jazz", order="name")
    assert seen[-1]["order"] == "name"
    assert seen[-1]["reverse"] == "false"
