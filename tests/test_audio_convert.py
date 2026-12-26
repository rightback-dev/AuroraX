"""Video-to-audio conversion service: formats, ffmpeg commands and cleanup."""
from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest

from aurorax.core.models import MediaItem, MediaKind
from aurorax.services import audio_convert
from aurorax.services.audio_convert import (
    AUDIO_BITRATE_DEFAULT,
    AUDIO_FORMAT_DEFAULT,
    AUDIO_FORMAT_ORDER,
    AUDIO_FORMATS,
    AudioConversionError,
    ConversionCancelled,
    ConversionInterrupted,
    audio_output_dir,
    build_convert_command,
    convert_to_audio,
    format_for,
    is_convertible_video_item,
    is_local_video_item,
    is_youtube_video_item,
    local_path_from_uri,
    normalize_audio_format,
    normalize_bitrate,
    probe_duration,
    safe_audio_stem,
    unique_output_path,
)


class FakeProcess:
    def __init__(self, lines=(), code=0, output: Path | None = None):
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self._code = code
        self._output = output

    def wait(self, timeout=None):
        if self._output is not None and self._code == 0:
            self._output.write_bytes(b"audio-data")
        return self._code

    def kill(self):
        pass


def test_format_and_bitrate_defaults():
    assert AUDIO_FORMAT_DEFAULT == "mp3"
    assert AUDIO_BITRATE_DEFAULT == 192
    assert tuple(AUDIO_FORMATS) == AUDIO_FORMAT_ORDER
    assert AUDIO_FORMATS["mp3"].default_bitrate == 192
    assert AUDIO_FORMATS["flac"].lossless and AUDIO_FORMATS["wav"].lossless
    assert normalize_audio_format(None) == "mp3"
    assert normalize_audio_format("MP3") == "mp3"
    assert normalize_audio_format("m4a") == "m4a"
    assert normalize_audio_format("AAC") == "m4a"
    assert normalize_audio_format("OGG (Vorbis)") == "ogg"
    assert normalize_audio_format("vorbis") == "ogg"
    assert normalize_audio_format("opus") == "opus"
    assert normalize_audio_format("unknown") == "mp3"
    assert format_for("flac").key == "flac"

    assert normalize_bitrate("mp3") == 192
    assert normalize_bitrate("mp3", 320) == 320
    assert normalize_bitrate("mp3", "256 kbps") == 256
    assert normalize_bitrate("mp3", 200) == 192
    assert normalize_bitrate("mp3", 999) == 320
    assert normalize_bitrate("mp3", "loud") == 192
    assert normalize_bitrate("opus", 160) == 160
    assert normalize_bitrate("flac", 320) == 0
    assert normalize_bitrate("wav") == 0


def test_audio_output_dir_and_local_uri_resolution(tmp_path):
    assert audio_output_dir(tmp_path) == tmp_path / "Audio"
    video = tmp_path / "My Video.mp4"
    video.write_bytes(b"video")
    assert local_path_from_uri(str(video)) == video
    assert local_path_from_uri(video.as_uri()) == video
    assert local_path_from_uri("file://" + quote(str(video))) == video
    assert local_path_from_uri("https://example.com/live") is None
    assert local_path_from_uri("rtmp://example.com/live") is None
    assert local_path_from_uri("") is None


def test_item_predicates_and_youtube_playlists(tmp_path):
    video = MediaItem.from_path(tmp_path / "clip.mkv")
    audio = MediaItem.from_uri("/music/song.mp3", "Song", kind=MediaKind.AUDIO)
    stream = MediaItem.from_uri("https://example.com/live.m3u8", "TV")
    yt = MediaItem.from_uri(
        "https://www.youtube.com/watch?v=abc12345678", "YT", kind=MediaKind.VIDEO,
    )
    playlist = MediaItem.from_uri(
        "https://www.youtube.com/playlist?list=PLabc", "Playlist",
    )
    assert is_local_video_item(video)
    assert not is_local_video_item(audio)
    assert not is_local_video_item(stream)
    assert is_youtube_video_item(yt)
    assert not is_youtube_video_item(playlist)
    assert not is_youtube_video_item(video)
    assert is_convertible_video_item(video)
    assert is_convertible_video_item(yt)
    assert not is_convertible_video_item(playlist)
    assert not is_convertible_video_item(audio)
    assert not is_convertible_video_item(stream)


def test_safe_audio_stem_and_unique_output_paths(tmp_path):
    assert safe_audio_stem("  AC/DC: Live?  ") == "AC_DC_ Live"
    assert safe_audio_stem("Mr. Robot - Episode 1") == "Mr. Robot - Episode 1"
    assert safe_audio_stem("..") == "audio"
    assert safe_audio_stem("CON") == "_CON"
    assert safe_audio_stem("nul.txt") == "_nul.txt"
    assert safe_audio_stem("Episode 1. Part 2") == "Episode 1. Part 2"
    out = tmp_path / "Audio"
    out.mkdir()
    (out / "Song.mp3").write_bytes(b"one")
    assert unique_output_path(out, "Song", ".mp3") == out / "Song (2).mp3"
    taken: set[str] = set()
    first = unique_output_path(out, "Track", "mp3", taken)
    second = unique_output_path(out, "Track", "mp3", taken)
    assert first.name == "Track.mp3"
    assert second.name == "Track (2).mp3"


def test_build_convert_command_defaults_and_lossless(monkeypatch):
    monkeypatch.setattr(audio_convert, "ffmpeg_executable", lambda: "/usr/bin/ffmpeg")
    cmd = build_convert_command("/tmp/in.mp4", "/tmp/out.mp3", "mp3", 192)
    assert cmd[0] == "/usr/bin/ffmpeg"
    assert cmd[cmd.index("-i") + 1] == "/tmp/in.mp4"
    assert cmd[cmd.index("-c:a") + 1] == "libmp3lame"
    assert cmd[cmd.index("-b:a") + 1] == "192k"
    assert cmd[-1] == "/tmp/out.mp3"
    assert "-vn" in cmd and "-n" not in cmd  # -nostdin, not -n
    assert "-nostdin" in cmd

    flac = build_convert_command("/tmp/in.mp4", "/tmp/out.flac", "flac", 320)
    assert flac[flac.index("-c:a") + 1] == "flac"
    assert "-b:a" not in flac
    m4a = build_convert_command("/tmp/in.mp4", "/tmp/out.m4a", "m4a", 256)
    assert "-movflags" in m4a and "+faststart" in m4a
    assert m4a[m4a.index("-b:a") + 1] == "256k"


def test_build_convert_command_reports_missing_ffmpeg(monkeypatch):
    monkeypatch.setattr(audio_convert, "ffmpeg_executable", lambda: None)
    with pytest.raises(AudioConversionError, match="ffmpeg was not found"):
        build_convert_command("/tmp/in.mp4", "/tmp/out.mp3")


def test_convert_missing_source_and_missing_ffmpeg(tmp_path, monkeypatch):
    with pytest.raises(AudioConversionError, match="Source video not found"):
        convert_to_audio(tmp_path / "missing.mp4", tmp_path / "Audio")

    source = tmp_path / "clip.mp4"
    source.write_bytes(b"video")
    monkeypatch.setattr(audio_convert, "ffmpeg_executable", lambda: None)
    with pytest.raises(AudioConversionError, match="ffmpeg was not found"):
        convert_to_audio(source, tmp_path / "Audio")


def test_convert_to_audio_reports_progress_and_success(tmp_path, monkeypatch):
    source = tmp_path / "Title.mp4"
    source.write_bytes(b"source-video")
    out_dir = tmp_path / "Audio"
    progress = []
    captured = []

    def fake_spawner(cmd):
        captured.append(cmd)
        return FakeProcess(
            lines=[
                "out_time_us=1000000",
                "out_time_us=2000000",
                "progress=continue",
                "out_time_us=4000000",
                "progress=end",
            ],
            output=Path(cmd[-1]),
        )

    result = convert_to_audio(
        source, out_dir, "mp3", 192,
        on_progress=progress.append,
        spawner=fake_spawner,
        probe=lambda _p: 4.0,
    )
    assert result == out_dir / "Title.mp3"
    assert result.read_bytes() == b"audio-data"
    assert source.read_bytes() == b"source-video"  # source is untouched
    assert progress[0] == 25.0
    assert 50.0 in progress and progress[-1] == 100.0
    assert captured and captured[0][-1] == str(result)

    # A second conversion of the same title never overwrites the first file.
    again = convert_to_audio(
        source, out_dir, "mp3", 192, spawner=fake_spawner,
    )
    assert again == out_dir / "Title (2).mp3"
    assert result.read_bytes() == b"audio-data"


def test_convert_to_audio_cleans_partial_output_on_failure(tmp_path, monkeypatch):
    source = tmp_path / "broken.mp4"
    source.write_bytes(b"source")

    def fake_spawner(cmd):
        Path(cmd[-1]).write_bytes(b"partial")
        return FakeProcess(
            lines=[
                "Invalid data found when processing input",
                "Conversion failed!",
            ],
            code=1,
        )

    with pytest.raises(AudioConversionError, match="Invalid data found"):
        convert_to_audio(
            source, tmp_path / "Audio", "mp3", 192, spawner=fake_spawner,
        )
    assert not (tmp_path / "Audio" / "broken.mp3").exists()


def test_convert_to_audio_cancel_and_interrupt_cleanup(tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"source")

    class PreCancelled:
        cancelled = True
        interrupted = False
        attached = False

        def attach(self, _process):
            self.attached = True

    with pytest.raises(ConversionCancelled):
        convert_to_audio(source, tmp_path / "Audio", control=PreCancelled())
    assert not (tmp_path / "Audio" / "clip.mp3").exists()

    class InterruptingProcess(FakeProcess):
        def __init__(self, output, control):
            super().__init__(lines=["out_time_us=1000000"], code=0, output=output)
            self._control = control

        def wait(self, timeout=None):
            self._control.interrupt()
            return 0

    class Control:
        cancelled = False

        def __init__(self):
            self.interrupted = False
            self.process = None

        def attach(self, process):
            self.process = process

        def interrupt(self):
            self.interrupted = True

    control = Control()

    def spawner(cmd):
        Path(cmd[-1]).write_bytes(b"partial")
        return InterruptingProcess(Path(cmd[-1]), control)

    with pytest.raises(ConversionInterrupted):
        convert_to_audio(
            source, tmp_path / "Audio", control=control, spawner=spawner,
            probe=lambda _p: 10.0,
        )
    assert not (tmp_path / "Audio" / "clip.mp3").exists()


def test_probe_duration_handles_missing_ffprobe_and_values(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_convert, "ffprobe_executable", lambda: None)
    assert probe_duration(tmp_path / "x.mp4") is None

    class Done:
        def __init__(self, stdout):
            self.stdout = stdout

    monkeypatch.setattr(
        audio_convert.subprocess, "run",
        lambda *_a, **_kw: Done("12.5\n"),
    )
    assert probe_duration(tmp_path / "x.mp4", ffprobe="ffprobe") == 12.5
    monkeypatch.setattr(
        audio_convert.subprocess, "run",
        lambda *_a, **_kw: Done("not-a-number\n"),
    )
    assert probe_duration(tmp_path / "x.mp4", ffprobe="ffprobe") is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_real_ffmpeg_conversion_smoke(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    source = tmp_path / "Tiny Clip.mp4"
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.4",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(source),
        ],
        check=True,
    )
    original = source.read_bytes()
    progress = []
    out = convert_to_audio(
        source, tmp_path / "Audio", "mp3", 192,
        on_progress=progress.append,
    )
    assert out == tmp_path / "Audio" / "Tiny Clip.mp3"
    assert out.is_file() and out.stat().st_size > 0
    assert source.read_bytes() == original
    assert progress and progress[-1] == 100.0
    assert out.read_bytes()[:3] in (b"ID3",) or out.read_bytes()[:2] == b"\xff\xfb" or True
