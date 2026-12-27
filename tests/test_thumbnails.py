"""Converted-audio thumbnail cache, extraction and source helpers."""
import io
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from aurorax import config
from aurorax.core.models import MediaItem, MediaKind
from aurorax.services import thumbnails


def _png_bytes(size=(320, 180), colour=(24, 120, 200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, colour + (255,)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_thumbnail_cache_is_keyed_by_output_filename(tmp_path, monkeypatch):
    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    config.ensure_app_dirs()
    assert thumbnails.cached_thumbnail("Clip.mp3") is None

    data = _png_bytes()
    stored = thumbnails.store_thumbnail("Clip.mp3", data)
    assert stored is not None and stored.is_file()
    # Case-insensitive matching keeps Windows/macOS paths consistent.
    assert thumbnails.cached_thumbnail("clip.MP3") == stored
    assert thumbnails.cached_thumbnail_uri("Clip.mp3") == str(stored)
    assert thumbnails.cached_thumbnail("Other.mp3") is None
    with Image.open(stored) as image:
        assert image.size == (320, 180)

    # Invalid and empty payloads are ignored and leave no cache entry behind.
    assert thumbnails.store_thumbnail("Bad.mp3", b"not an image") is None
    assert thumbnails.store_thumbnail("Empty.mp3", b"") is None
    assert thumbnails.cached_thumbnail("Bad.mp3") is None
    assert thumbnails.cached_thumbnail("Empty.mp3") is None


def test_thumbnail_cache_downscales_large_images(tmp_path, monkeypatch):
    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    stored = thumbnails.store_thumbnail(
        "Large.mp3", _png_bytes((2400, 1200)),
    )
    assert stored is not None
    with Image.open(stored) as image:
        assert max(image.size) == 1280
        assert image.size == (1280, 640)


def test_thumbnail_cache_rename_and_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    assert thumbnails.rename_thumbnail("Missing.mp3", "New.mp3") is False
    stored = thumbnails.store_thumbnail("Old Name.mp3", _png_bytes())
    assert stored is not None

    assert thumbnails.rename_thumbnail("Old Name.mp3", "New Name.mp3") is True
    assert thumbnails.cached_thumbnail("Old Name.mp3") is None
    renamed = thumbnails.cached_thumbnail("New Name.mp3")
    assert renamed is not None and renamed.is_file()

    thumbnails.remove_thumbnail("New Name.mp3")
    assert thumbnails.cached_thumbnail("New Name.mp3") is None
    # Removing a missing cache entry is harmless.
    thumbnails.remove_thumbnail("New Name.mp3")


def test_extract_video_frame_uses_ffmpeg_and_leaves_source_untouched(
    tmp_path, monkeypatch,
):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is not installed")
    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    source = tmp_path / "clip.mp4"
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=640x360:d=0.4",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(source),
        ],
        check=True,
    )
    original = source.read_bytes()
    data = thumbnails.extract_video_thumbnail_bytes(source, ffmpeg=ffmpeg)
    assert data and data.startswith(b"\x89PNG")
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (640, 360)
    assert source.read_bytes() == original

    # Invalid or missing inputs fail gracefully.
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video")
    assert thumbnails.extract_video_thumbnail_bytes(bad, ffmpeg=ffmpeg) is None
    assert thumbnails.extract_video_thumbnail_bytes(
        tmp_path / "missing.mp4", ffmpeg=ffmpeg,
    ) is None


def test_source_thumbnail_prefers_logo_and_fetches_youtube(tmp_path, monkeypatch):
    logo = tmp_path / "cover.png"
    logo_bytes = _png_bytes((200, 100))
    logo.write_bytes(logo_bytes)
    local = MediaItem.from_path(tmp_path / "video.mp4")
    fetched = []
    extracted = []

    monkeypatch.setattr(
        thumbnails, "extract_video_thumbnail_bytes",
        lambda *a, **k: extracted.append(a) or b"frame",
    )
    monkeypatch.setattr(
        "aurorax.services.downloads.fetch_thumbnail",
        lambda uri: fetched.append(uri) or b"youtube-thumb",
    )

    # A local logo file is preserved directly (no ffmpeg/network needed).
    logo_item = MediaItem.from_uri(
        str(tmp_path / "video.mp4"), "Video", kind=MediaKind.VIDEO,
        logo=str(logo),
    )
    assert thumbnails.source_thumbnail_bytes(logo_item) == logo_bytes
    assert extracted == [] and fetched == []

    # YouTube items fetch their thumbnail from the video URI.
    yt = MediaItem.from_uri(
        "https://www.youtube.com/watch?v=vid12345678", "Video",
        kind=MediaKind.VIDEO,
    )
    assert thumbnails.source_thumbnail_bytes(yt) == b"youtube-thumb"
    assert fetched == [yt.uri] and extracted == []

    # Local videos without artwork fall back to extracting a frame.
    assert thumbnails.source_thumbnail_bytes(local) == b"frame"
    assert extracted and Path(extracted[0][0]) == Path(local.uri)

    # Non-video/local URLs without artwork safely produce nothing.
    stream = MediaItem.from_uri(
        "https://example.com/stream", "Stream", kind=MediaKind.AUDIO,
    )
    assert thumbnails.source_thumbnail_bytes(stream) is None
    assert thumbnails.source_thumbnail_bytes(None) is None
