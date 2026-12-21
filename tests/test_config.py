from types import SimpleNamespace

from aurorax import config


def test_aurorax_home_redirects_all_writable_paths(tmp_path, monkeypatch):
    home = tmp_path / "isolated"
    monkeypatch.setenv("AURORAX_HOME", str(home))
    assert config.config_dir() == home / "config"
    assert config.data_dir() == home / "data"
    assert config.log_dir() == home / "logs"

    config.ensure_app_dirs()
    assert (home / "config").is_dir()
    assert (home / "data").is_dir()
    assert (home / "logs").is_dir()


def test_resource_dir_contains_bundled_assets():
    resources = config.resource_dir()
    assert (resources / "icons" / "play.png").is_file()
    assert (resources / "icons" / "app.ico").is_file()
    assert (resources / "gif" / "music.gif").is_file()
    playlist = resources / "playlists" / "freetv.m3u8"
    assert playlist.is_file()
    assert playlist.stat().st_size > 0
    assert (resources / "playlists" / "README.md").is_file()


def test_media_sets_are_centralised():
    assert {".mp3", ".flac", ".m4a"} <= config.AUDIO_EXTS
    assert {".mp4", ".mkv", ".webm"} <= config.VIDEO_EXTS
    assert config.MEDIA_EXTS == config.AUDIO_EXTS | config.VIDEO_EXTS
    assert config.PLAYLIST_EXTS == (".m3u", ".m3u8")
    assert config.AUDIO_EXTS.isdisjoint(config.VIDEO_EXTS)


def test_low_memory_threshold(monkeypatch):
    monkeypatch.setattr(config, "available_memory_mb", lambda: 500)
    assert config.low_memory(768) is True
    assert config.low_memory(300) is False
    assert config.low_memory(501) is True
    assert config.low_memory(500) is False

    monkeypatch.setattr(config, "available_memory_mb", lambda: None)
    assert config.low_memory(768) is False
    assert config.low_memory(1_000_000) is False


def test_available_memory_is_cached(monkeypatch):
    monkeypatch.setattr(config, "_MEMORY_CACHE", None)
    monkeypatch.setattr(config, "time", SimpleNamespace(monotonic=lambda: now[0]))
    readings = iter([2048, 1024, 512])
    calls = []

    def fake_read():
        calls.append(1)
        return next(readings)

    monkeypatch.setattr(config, "_read_available_memory_mb", fake_read)
    now = [100.0]
    assert config.available_memory_mb() == 2048
    now[0] = 101.5
    assert config.available_memory_mb() == 2048
    assert len(calls) == 1
    now[0] = 102.0
    assert config.available_memory_mb() == 1024
    assert len(calls) == 2
    now[0] = 102.5
    assert config.available_memory_mb() == 1024
    assert len(calls) == 2
    now[0] = 105.0
    assert config.available_memory_mb() == 512
    assert len(calls) == 3


def test_available_memory_reading_is_positive_or_unknown():
    value = config._read_available_memory_mb()
    assert value is None or value > 0
