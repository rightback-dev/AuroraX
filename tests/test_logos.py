import os
import time

from aurorax import config
from aurorax.services.logos import LogoService


class _FakeTasks:
    """Records submitted work without running it on another thread."""

    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, work, on_done, on_error=None) -> None:
        self.submitted.append((work, on_done, on_error))


def _service(tmp_path, monkeypatch) -> tuple[LogoService, _FakeTasks]:
    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    config.ensure_app_dirs()
    tasks = _FakeTasks()
    return LogoService(tasks), tasks


def _write(path, age_days: float, size: int = 10) -> None:
    path.write_bytes(b"x" * size)
    stamp = time.time() - age_days * 86_400
    os.utime(path, (stamp, stamp))


def test_startup_schedules_cache_pruning(tmp_path, monkeypatch):
    service, tasks = _service(tmp_path, monkeypatch)
    assert tasks.submitted
    work, _on_done, _on_error = tasks.submitted[0]
    assert work == service.prune_cache


def test_prune_removes_expired_logos(tmp_path, monkeypatch):
    service, _tasks = _service(tmp_path, monkeypatch)
    old = service._dir / "old.png"
    fresh = service._dir / "fresh.png"
    _write(old, 90)
    _write(fresh, 1)

    removed, freed = service.prune_cache(max_age_days=60)

    assert (removed, freed) == (1, 10)
    assert not old.exists()
    assert fresh.exists()


def test_prune_keeps_cache_under_size_limit(tmp_path, monkeypatch):
    service, _tasks = _service(tmp_path, monkeypatch)
    oldest = service._dir / "oldest.png"
    middle = service._dir / "middle.png"
    newest = service._dir / "newest.png"
    _write(oldest, 10)
    _write(middle, 5)
    _write(newest, 2)

    # Three 10-byte files against a 15-byte cap: two must go, oldest first.
    removed, freed = service.prune_cache(max_age_days=365, max_bytes=15)

    assert (removed, freed) == (2, 20)
    assert not oldest.exists()
    assert not middle.exists()
    assert newest.exists()


def test_prune_never_touches_files_written_just_now(tmp_path, monkeypatch):
    service, _tasks = _service(tmp_path, monkeypatch)
    hot = service._dir / "hot.png"
    hot.write_bytes(b"x")

    # A download may still be writing this file, so even a zero budget leaves it.
    assert service.prune_cache(max_age_days=0, max_bytes=0) == (0, 0)
    assert hot.exists()


def test_prune_survives_missing_cache_folder(tmp_path, monkeypatch):
    service, _tasks = _service(tmp_path, monkeypatch)
    service._dir = tmp_path / "gone"
    assert service.prune_cache() == (0, 0)


def test_logo_cache_uses_versioned_high_res_key(tmp_path, monkeypatch):
    import hashlib

    service, _tasks = _service(tmp_path, monkeypatch)
    url = "https://example.com/logo.png"
    path = service._path_for(url)
    old_path = service._dir / (
        hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ".png"
    )
    assert service.cache_image_size == 1280
    assert service.cache_version
    assert path != old_path
    assert path.name.endswith(".png")

    monkeypatch.setattr(service, "cache_version", "v4")
    assert service._path_for(url) != path
    monkeypatch.setattr(service, "cache_version", "v3")
    monkeypatch.setattr(service, "cache_image_size", 512)
    assert service._path_for(url) != path


def test_logo_download_keeps_1024px_source_without_upscaling(
    tmp_path, monkeypatch,
):
    import io

    from PIL import Image

    service, _tasks = _service(tmp_path, monkeypatch)
    calls = []

    class _Response:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, limit=-1):
            calls.append(limit)
            return self.payload if limit < 0 else self.payload[:limit]

    def png_bytes(size):
        buffer = io.BytesIO()
        Image.new("RGBA", size, (120, 80, 200, 255)).save(buffer, format="PNG")
        return buffer.getvalue()

    wide = png_bytes((1400, 700))
    monkeypatch.setattr(
        "aurorax.services.logos.urllib.request.urlopen",
        lambda *_a, **_kw: _Response(wide),
    )
    saved = service._download("https://example.com/wide.png")
    assert saved is not None and saved == service._path_for(
        "https://example.com/wide.png"
    )
    with Image.open(saved) as image:
        assert image.size == (1280, 640)
    assert calls[0] == service.cache_download_bytes

    # Small logos stay at their native resolution rather than being enlarged.
    small = png_bytes((320, 180))
    monkeypatch.setattr(
        "aurorax.services.logos.urllib.request.urlopen",
        lambda *_a, **_kw: _Response(small),
    )
    saved_small = service._download("https://example.com/small.png")
    with Image.open(saved_small) as image:
        assert image.size == (320, 180)


def test_logo_download_falls_back_to_high_res_youtube_thumbnail(
    tmp_path, monkeypatch,
):
    import io
    from urllib.error import HTTPError

    from PIL import Image

    service, _tasks = _service(tmp_path, monkeypatch)
    requests = []

    def png_bytes(size):
        buffer = io.BytesIO()
        Image.new("RGBA", size, (80, 140, 210, 255)).save(buffer, format="PNG")
        return buffer.getvalue()

    class _Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, limit=-1):
            return self.payload if limit < 0 else self.payload[:limit]

    placeholder = png_bytes((120, 90))
    fallback = png_bytes((640, 480))

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        requests.append(url)
        if url.endswith("maxresdefault.jpg"):
            raise HTTPError(url, 404, "Not Found", {}, None)
        if url.endswith("hq720.jpg"):
            return _Response(placeholder)
        if url.endswith("sddefault.jpg"):
            return _Response(fallback)
        raise AssertionError(f"unexpected request {url}")

    monkeypatch.setattr(
        "aurorax.services.logos.urllib.request.urlopen", fake_urlopen,
    )
    url = "https://i.ytimg.com/vi/abc123/maxresdefault.jpg"
    saved = service._download(url)
    assert saved is not None and saved == service._path_for(url)
    assert [item.rsplit("/", 1)[-1] for item in requests] == [
        "maxresdefault.jpg", "hq720.jpg", "sddefault.jpg",
    ]
    with Image.open(saved) as image:
        assert image.size == (640, 480)


def test_cached_converted_audio_artwork_and_stage_cover_fit(tmp_path, monkeypatch):
    import io

    from PIL import Image

    from aurorax.core.models import MediaItem
    from aurorax.services.thumbnails import store_thumbnail

    class FakePhoto:
        def __init__(self, image):
            self.image = image

        def width(self):
            return self.image.width

        def height(self):
            return self.image.height

    monkeypatch.setattr(
        "aurorax.services.logos.ImageTk.PhotoImage",
        lambda image: FakePhoto(image),
    )
    service, _tasks = _service(tmp_path, monkeypatch)
    audio = tmp_path / "Clip.mp3"
    audio.write_bytes(b"converted-audio")
    item = MediaItem.from_path(audio)
    assert service.has_artwork(item) is False
    assert service._cached_local_artwork(item) is None

    # Without artwork the stage gets the small square placeholder tile.
    placeholder = service.cover_photo(item, 300, 180, radius=12)
    assert (placeholder.width(), placeholder.height()) == (120, 120)

    buffer = io.BytesIO()
    Image.new("RGBA", (400, 400), (190, 64, 42, 255)).save(
        buffer, format="PNG",
    )
    stored = store_thumbnail(audio.name, buffer.getvalue())
    assert stored is not None
    stored_bytes = stored.read_bytes()
    assert service.has_artwork(item) is True
    assert service._cached_local_artwork(item) == stored

    thumb = service.photo(item, 24)
    assert (thumb.width(), thumb.height()) == (24, 24)

    # Square artwork fits inside the stage without cropping: black side bars
    # fill the remaining space and rounded clipping applies to the stage.
    cover = service.cover_photo(item, 240, 120, radius=20)
    assert (cover.width(), cover.height()) == (240, 120)
    image = cover.image
    assert image.size == (240, 120)
    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((239, 119))[3] == 0
    assert image.getpixel((10, 60)) == (0, 0, 0, 255)
    assert image.getpixel((229, 60)) == (0, 0, 0, 255)
    assert image.getpixel((120, 60)) == (190, 64, 42, 255)
    assert stored.read_bytes() == stored_bytes


def test_stage_cover_fits_whole_widescreen_image_with_black_bars(
    tmp_path, monkeypatch,
):
    from PIL import Image

    class FakePhoto:
        def __init__(self, image):
            self.image = image

        def width(self):
            return self.image.width

        def height(self):
            return self.image.height

    monkeypatch.setattr(
        "aurorax.services.logos.ImageTk.PhotoImage",
        lambda image: FakePhoto(image),
    )
    service, _tasks = _service(tmp_path, monkeypatch)
    wide = tmp_path / "wide.png"
    image = Image.new("RGBA", (1280, 720), (0, 0, 0, 255))
    image.paste((220, 40, 40, 255), (0, 0, 640, 720))
    image.paste((40, 80, 220, 255), (640, 0, 1280, 720))
    image.save(wide)

    # A normal-mode stage is taller than 16:9: the whole thumbnail is shown
    # edge-to-edge horizontally, centred with black bars above and below.
    normal = service._cover_from_file(wide, 520, 448).image
    assert normal.size == (520, 448)
    assert normal.getpixel((260, 0)) == (0, 0, 0, 255)
    assert normal.getpixel((260, 447)) == (0, 0, 0, 255)
    assert normal.getpixel((0, 224))[0] > 180  # left edge still visible
    assert normal.getpixel((519, 224))[2] > 180  # right edge still visible

    # A 16:9 full-screen stage matches the thumbnail, so no bars remain.
    full = service._cover_from_file(wide, 320, 180, radius=0).image
    assert full.size == (320, 180)
    assert full.getpixel((0, 90))[0] > 180
    assert full.getpixel((319, 90))[2] > 180
    assert full.getpixel((80, 0))[0] > 180  # top row is artwork, not a black bar
    assert full.getpixel((240, 0))[2] > 180


def test_native_photo_never_enlarges_small_radio_favicons(tmp_path, monkeypatch):
    from PIL import Image

    from aurorax.core.models import MediaItem, MediaKind

    class FakePhoto:
        def __init__(self, image):
            self.image = image

        def width(self):
            return self.image.width

        def height(self):
            return self.image.height

    monkeypatch.setattr(
        "aurorax.services.logos.ImageTk.PhotoImage",
        lambda image: FakePhoto(image),
    )
    service, _tasks = _service(tmp_path, monkeypatch)
    favicon = tmp_path / "station.png"
    Image.new("RGBA", (48, 48), (220, 60, 60, 255)).save(favicon)
    item = MediaItem.from_uri(
        "https://radio.example/live", "Station", logo=str(favicon),
        kind=MediaKind.AUDIO,
    )

    # The stage is 520x448, but the 48x48 favicon stays at its native pixels,
    # centred on a black backdrop instead of being blown up and blurred.
    photo = service.native_photo(item, 520, 448, radius=12)
    assert (photo.width(), photo.height()) == (520, 448)
    image = photo.image
    assert image.getpixel((0, 0))[3] == 0  # rounded stage corner
    assert image.getpixel((10, 224)) == (0, 0, 0, 255)
    assert image.getpixel((235, 224)) == (0, 0, 0, 255)
    assert image.getpixel((236, 200)) == (220, 60, 60, 255)
    assert image.getpixel((260, 224)) == (220, 60, 60, 255)
    assert image.getpixel((283, 247)) == (220, 60, 60, 255)
    assert image.getpixel((284, 248)) == (0, 0, 0, 255)

    # Cover rendering, by contrast, scales the same favicon up to fill the stage.
    cover = service.cover_photo(item, 520, 448)
    assert cover.image.getpixel((284, 248)) == (220, 60, 60, 255)


def test_native_photo_shrinks_oversized_artwork_without_enlarging(
    tmp_path, monkeypatch,
):
    from PIL import Image

    class FakePhoto:
        def __init__(self, image):
            self.image = image

        def width(self):
            return self.image.width

        def height(self):
            return self.image.height

    monkeypatch.setattr(
        "aurorax.services.logos.ImageTk.PhotoImage",
        lambda image: FakePhoto(image),
    )
    service, _tasks = _service(tmp_path, monkeypatch)
    big = tmp_path / "big.png"
    Image.new("RGBA", (800, 800), (40, 160, 220, 255)).save(big)

    photo = service._native_from_file(big, 300, 200)
    assert (photo.width(), photo.height()) == (300, 200)
    assert photo.image.getpixel((150, 100)) == (40, 160, 220, 255)
    assert photo.image.getpixel((0, 100)) == (0, 0, 0, 255)
