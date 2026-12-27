import json

from aurorax.storage.settings import (
    MINI_HEIGHT_DEFAULT,
    MINI_MAX_HEIGHT,
    MINI_MAX_WIDTH,
    MINI_MIN_HEIGHT,
    MINI_MIN_WIDTH,
    MINI_WIDTH_DEFAULT,
    YT_LIMIT_DEFAULT,
    YT_LIMIT_MAX,
    YT_LIMIT_MIN,
    YT_QUALITIES,
    YT_QUALITY_DEFAULT,
    Settings,
    SettingsStore,
    clamp_mini_size,
)


def test_defaults():
    settings = Settings()
    assert settings.volume == 80
    assert settings.youtube_quality == YT_QUALITY_DEFAULT == "720p"
    assert settings.youtube_limit == YT_LIMIT_DEFAULT == 20
    assert settings.youtube_search_mode == "videos"
    assert settings.youtube_last_query == ""
    assert settings.youtube_remember_query is True
    assert settings.enable_ytdl is False
    assert settings.show_audio_art is True
    assert settings.hardware_decoding is True
    assert settings.playlist_import_mode == "append"
    assert settings.theme_mode == "dark"
    assert settings.mini_width == MINI_WIDTH_DEFAULT == 340
    assert settings.mini_height == MINI_HEIGHT_DEFAULT == 230
    assert YT_QUALITIES == ("360p", "480p", "720p", "1080p", "best")
    assert (YT_LIMIT_MIN, YT_LIMIT_MAX) == (1, 100)


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "nested" / "settings.json"
    store = SettingsStore(path)
    assert store.load() == Settings()

    store.settings.volume = 35
    store.settings.muted = True
    store.settings.youtube_quality = "480p"
    store.settings.youtube_limit = 75
    store.settings.youtube_search_mode = "playlists"
    store.settings.youtube_last_query = "lofi beats"
    store.settings.youtube_remember_query = True
    store.settings.theme_mode = "light"
    store.settings.last_folder = "/music/library"
    assert store.save() is True
    assert path.exists()

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema"] == 1
    assert data["youtube_quality"] == "480p"
    assert data["youtube_limit"] == 75
    assert data["theme_mode"] == "light"

    loaded = SettingsStore(path).load()
    assert loaded == store.settings


def test_missing_file_returns_defaults(tmp_path):
    store = SettingsStore(tmp_path / "missing.json")
    assert store.load() == Settings()
    assert not (tmp_path / "missing.json").exists()


def test_invalid_types_fall_back_to_defaults():
    settings = Settings.from_dict({
        "volume": "loud",
        "muted": "yes",
        "enable_ytdl": 1,
        "youtube_limit": "many",
        "youtube_quality": 720,
        "playlist_dir": 123,
        "unknown_key": "ignored",
    })
    defaults = Settings()
    assert settings == defaults


def test_numeric_ranges_are_clamped():
    settings = Settings.from_dict({
        "volume": 999,
        "window_width": 1,
        "window_height": 999_999,
        "seek_step": 0,
        "seek_step_long": -10,
        "overlay_timeout_ms": 1,
        "overlay_opacity": 500,
    })
    assert settings.volume == 100
    assert settings.window_width == 600
    assert settings.window_height == 10_000
    assert settings.seek_step == 1
    assert settings.seek_step_long == 1
    assert settings.overlay_timeout_ms == 800
    assert settings.overlay_opacity == 100

    low = Settings.from_dict({
        "volume": -5,
        "seek_step": -1,
        "seek_step_long": 9999,
        "overlay_timeout_ms": 99999,
        "overlay_opacity": 0,
    })
    assert low.volume == 0
    assert low.seek_step == 1
    assert low.seek_step_long == 600
    assert low.overlay_timeout_ms == 15_000
    assert low.overlay_opacity == 40


def test_mini_player_size_validation_and_clamp():
    from aurorax.storage.settings import MINI_SIZE_PRESETS

    assert (MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT) == (340, 230)
    assert (MINI_MIN_WIDTH, MINI_MIN_HEIGHT) == (340, 230)
    assert (MINI_MAX_WIDTH, MINI_MAX_HEIGHT) == (800, 560)
    assert MINI_SIZE_PRESETS == (
        (340, 230), (480, 320), (640, 420), (800, 560),
    )

    explicit = Settings.from_dict({"mini_width": 512, "mini_height": 384})
    assert (explicit.mini_width, explicit.mini_height) == (512, 384)
    low = Settings.from_dict({"mini_width": 10, "mini_height": -5})
    assert (low.mini_width, low.mini_height) == (MINI_MIN_WIDTH, MINI_MIN_HEIGHT)
    high = Settings.from_dict({"mini_width": 9999, "mini_height": 9999})
    assert (high.mini_width, high.mini_height) == (MINI_MAX_WIDTH, MINI_MAX_HEIGHT)
    bad = Settings.from_dict({"mini_width": "wide", "mini_height": True})
    assert (bad.mini_width, bad.mini_height) == (
        MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT,
    )

    assert clamp_mini_size(512, 384) == (512, 384)
    assert clamp_mini_size(10, 10) == (MINI_MIN_WIDTH, MINI_MIN_HEIGHT)
    assert clamp_mini_size(9999, 9999) == (MINI_MAX_WIDTH, MINI_MAX_HEIGHT)
    assert clamp_mini_size("bad", "bad") == (
        MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT,
    )
    # Screen-aware bounds keep the mini player inside smaller displays but
    # never exceed the modest 800x560 maximum or fall below 340x230.
    assert clamp_mini_size(1280, 900, screen_w=1024, screen_h=768) == (
        MINI_MAX_WIDTH, MINI_MAX_HEIGHT,
    )
    assert clamp_mini_size(1280, 900, screen_w=1920, screen_h=1080) == (
        MINI_MAX_WIDTH, MINI_MAX_HEIGHT,
    )
    assert clamp_mini_size(480, 320, screen_w=2560, screen_h=1440) == (480, 320)
    assert clamp_mini_size(9999, 9999, screen_w=2560, screen_h=1440) == (
        MINI_MAX_WIDTH, MINI_MAX_HEIGHT,
    )
    assert clamp_mini_size(9999, 9999, screen_w=700, screen_h=500) == (
        700, 500,
    )
    assert clamp_mini_size(9999, 9999, screen_w=200, screen_h=100) == (
        MINI_MIN_WIDTH, MINI_MIN_HEIGHT,
    )


def test_youtube_limit_validation():
    assert Settings.from_dict({"youtube_limit": 0}).youtube_limit == 1
    assert Settings.from_dict({"youtube_limit": 1}).youtube_limit == 1
    assert Settings.from_dict({"youtube_limit": 100}).youtube_limit == 100
    assert Settings.from_dict({"youtube_limit": 101}).youtube_limit == 100
    assert Settings.from_dict({"youtube_limit": -50}).youtube_limit == 1
    assert Settings.from_dict({"youtube_limit": True}).youtube_limit == YT_LIMIT_DEFAULT
    assert Settings.from_dict({"youtube_limit": 20.5}).youtube_limit == YT_LIMIT_DEFAULT


def test_youtube_last_query_validation():
    assert Settings.from_dict({"youtube_last_query": "  lofi beats  "}).youtube_last_query == "lofi beats"
    assert Settings.from_dict({"youtube_last_query": "x" * 500}).youtube_last_query == "x" * 200
    assert Settings.from_dict({"youtube_last_query": None}).youtube_last_query == ""
    assert Settings.from_dict({"youtube_last_query": 123}).youtube_last_query == ""
    # Turning off the save-search option drops any previously stored query.
    assert Settings.from_dict({
        "youtube_remember_query": False,
        "youtube_last_query": "lofi beats",
    }).youtube_last_query == ""
    assert Settings.from_dict({"youtube_remember_query": "yes"}).youtube_remember_query is True


def test_youtube_quality_and_mode_validation():
    for quality in YT_QUALITIES:
        assert Settings.from_dict({"youtube_quality": quality}).youtube_quality == quality
    for bad in ("4k", "", None, 720, True):
        assert Settings.from_dict({"youtube_quality": bad}).youtube_quality == "720p"

    for mode in ("videos", "music", "playlists"):
        assert Settings.from_dict({"youtube_search_mode": mode}).youtube_search_mode == mode
    # Legacy "live" category from older versions becomes Playlists.
    assert Settings.from_dict({"youtube_search_mode": "live"}).youtube_search_mode == "playlists"
    for bad in ("anime", "", None, 1):
        assert Settings.from_dict({"youtube_search_mode": bad}).youtube_search_mode == "videos"


def test_download_settings_defaults_and_validation(tmp_path, monkeypatch):
    from pathlib import Path

    from aurorax.storage.settings import Settings

    monkeypatch.delenv("AURORAX_HOME", raising=False)
    defaults = Settings()
    assert defaults.download_dir == ""
    assert defaults.download_quality_mode == "ask"
    assert defaults.effective_download_dir == Path.home() / "Downloads" / "AuroraX"

    custom = Settings.from_dict({
        "download_dir": "~/My Videos",
        "download_quality_mode": "youtube",
    })
    assert custom.download_dir == "~/My Videos"
    assert custom.effective_download_dir == Path.home() / "My Videos"
    assert custom.download_quality_mode == "youtube"
    bad = Settings.from_dict({"download_quality_mode": "nope"})
    assert bad.download_quality_mode == "ask"


def test_default_download_folder_follows_aurorax_home(tmp_path, monkeypatch):
    from aurorax.storage.settings import Settings

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path / "isolated"))
    isolated = Settings()
    assert isolated.effective_download_dir == (
        tmp_path / "isolated" / "Downloads" / "AuroraX"
    )
    # An explicitly configured download folder is still honored.
    custom_dir = tmp_path / "explicit-downloads"
    explicit = Settings.from_dict({"download_dir": str(custom_dir)})
    assert explicit.effective_download_dir == custom_dir


def test_theme_mode_validation():
    for mode in ("dark", "light", "system"):
        assert Settings.from_dict({"theme_mode": mode}).theme_mode == mode
    for bad in ("auto", "Dark-ish", "", None, 1, True):
        assert Settings.from_dict({"theme_mode": bad}).theme_mode == "dark"


def test_repeat_mode_validation():
    for repeat in ("off", "all", "one"):
        assert Settings.from_dict({"repeat": repeat}).repeat == repeat
    assert Settings.from_dict({"repeat": "sometimes"}).repeat == "off"


def test_playlist_import_mode_validation():
    for mode in ("append", "replace"):
        assert Settings.from_dict({"playlist_import_mode": mode}).playlist_import_mode == mode
    for bad in ("overwrite", "", None, 1, True):
        assert Settings.from_dict({"playlist_import_mode": bad}).playlist_import_mode == "append"


def test_corrupt_settings_file_is_quarantined(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ this is not json", encoding="utf-8")
    store = SettingsStore(path)
    assert store.load() == Settings()
    backup = tmp_path / "settings.json.bak"
    assert backup.exists()
    assert backup.read_text(encoding="utf-8") == "{ this is not json"
    assert not path.exists()


def test_non_object_settings_json_is_quarantined(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    store = SettingsStore(path)
    assert store.load() == Settings()
    assert (tmp_path / "settings.json.bak").exists()
