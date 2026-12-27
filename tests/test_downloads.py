"""YouTube download command construction and streaming download handling."""
import io

import pytest

from aurorax.services.downloads import (
    DownloadCancelled,
    DownloadControl,
    DownloadInterrupted,
    build_download_command,
    clear_incomplete_downloads,
    download_youtube,
    incomplete_dir,
    safe_folder_name,
)
from aurorax.services.ytdlp import YtDlpError


class FakeProcess:
    def __init__(self, lines, code=0):
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self._code = code
        self.commands = []

    def wait(self, timeout=None):
        return self._code

    def terminate(self):
        pass


def test_build_download_command_uses_selected_quality_and_folder(monkeypatch):
    monkeypatch.setattr(
        "aurorax.services.downloads.ytdlp_executable",
        lambda: ["/usr/bin/python3", "-m", "yt_dlp"],
    )
    cmd = build_download_command("https://youtu.be/abc123", "/tmp/AuroraX", "480p")
    assert cmd[:4] == ["/usr/bin/python3", "-m", "yt_dlp", "--no-playlist"]
    assert "-f" in cmd
    selector = cmd[cmd.index("-f") + 1]
    assert selector.startswith(
        "bestvideo[height<=480][ext=mp4][protocol=https]+"
        "bestaudio[ext=m4a][protocol=https]/"
    )
    assert "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/" in selector
    assert "bestvideo[height<=480]+bestaudio/best[height<=480]/best" in selector
    assert "m3u8" not in selector
    assert "--merge-output-format" in cmd
    assert "--no-progress" not in cmd
    assert "--progress" in cmd
    assert cmd[cmd.index("--extractor-args") + 1] == (
        "youtube:player_client=visionos,android_vr"
    )
    assert cmd.count("--extractor-args") == 1
    audio_cmd = build_download_command(
        "https://youtu.be/abc123", "/tmp/AuroraX", "720p", kind="audio_only",
    )
    assert audio_cmd[audio_cmd.index("-f") + 1] == "bestaudio[ext=m4a]/bestaudio/best"
    assert "--merge-output-format" not in audio_cmd
    video_cmd = build_download_command(
        "https://youtu.be/abc123", "/tmp/AuroraX", "720p", kind="video_only",
    )
    assert "bestaudio" not in video_cmd[video_cmd.index("-f") + 1]
    assert "--continue" in cmd
    assert cmd[cmd.index("-o") + 1] == "%(title).150B [%(id)s].%(ext)s"
    paths = [cmd[index + 1] for index, value in enumerate(cmd) if value == "-P"]
    assert paths == ["/tmp/AuroraX", "temp:/tmp/AuroraX/.incomplete"]
    assert cmd[-1] == "https://youtu.be/abc123"


def test_build_download_command_audio_conversion_options(monkeypatch):
    monkeypatch.setattr(
        "aurorax.services.downloads.ytdlp_executable", lambda: "yt-dlp",
    )
    template = "/tmp/Audio/Title.%(ext)s"
    mp3 = build_download_command(
        "https://youtu.be/abc123", "/tmp/Audio", "720p", kind="audio_only",
        audio_format="mp3", audio_bitrate=256, output_template=template,
    )
    assert mp3[mp3.index("--extract-audio")] == "--extract-audio"
    assert mp3[mp3.index("--audio-format") + 1] == "mp3"
    assert mp3[mp3.index("--audio-quality") + 1] == "256K"
    assert mp3[mp3.index("-o") + 1] == template
    assert mp3[-3:] == ["-o", template, "https://youtu.be/abc123"]
    assert "--merge-output-format" not in mp3

    # Every supported format maps to its yt-dlp extractor name; lossless
    # formats omit the lossy bitrate flag.
    for audio_format, expected in (
        ("m4a", "m4a"), ("ogg", "vorbis"), ("opus", "opus"),
        ("flac", "flac"), ("wav", "wav"),
    ):
        cmd = build_download_command(
            "https://youtu.be/abc123", "/tmp/Audio", "720p",
            kind="audio_only", audio_format=audio_format, audio_bitrate=192,
        )
        assert cmd[cmd.index("--audio-format") + 1] == expected
        if audio_format in ("flac", "wav"):
            assert "--audio-quality" not in cmd
        else:
            assert cmd[cmd.index("--audio-quality") + 1] == "192K"

    # Without audio options the download path is unchanged.
    plain = build_download_command(
        "https://youtu.be/abc123", "/tmp/Audio", "720p", kind="audio_only",
    )
    assert "--extract-audio" not in plain
    assert "--audio-quality" not in plain


def test_safe_folder_name_sanitizes_playlist_titles():
    assert safe_folder_name("Morning Lo-Fi") == "Morning Lo-Fi"
    assert safe_folder_name("  AC/DC: Live?  ") == "AC_DC_ Live"
    assert safe_folder_name("Mix\t\n2024") == "Mix 2024"
    assert safe_folder_name("What?*<>|\"\\") == "What"
    assert safe_folder_name("..") == "YouTube Playlist"
    assert safe_folder_name("   ") == "YouTube Playlist"
    assert safe_folder_name("", fallback="Custom") == "Custom"
    assert safe_folder_name("CON") == "_CON"
    assert safe_folder_name("nul.txt") == "_nul.txt"
    assert safe_folder_name("A" * 200) == "A" * 120
    assert len(safe_folder_name("界" * 120).encode("utf-8")) <= 180
    assert "\\" not in safe_folder_name("a\\b") and "/" not in safe_folder_name("a/b")


def test_build_download_command_reports_missing_ytdlp(monkeypatch):
    monkeypatch.setattr("aurorax.services.downloads.ytdlp_executable", lambda: None)
    with pytest.raises(YtDlpError, match="yt-dlp was not found"):
        build_download_command("https://youtu.be/abc123", "/tmp/AuroraX", "720p")


def test_download_youtube_streams_progress_and_returns_file(tmp_path, monkeypatch):
    target = tmp_path / "video.mp4"
    target.write_bytes(b"data")
    captured = []

    def fake_popen(command):
        captured.append(command)
        return FakeProcess([
            "[download]   0.0% of 10MiB",
            "[download]  50.0% of 10MiB",
            "[download] 100.0% of 10MiB",
            str(target),
        ])

    progress = []
    result = download_youtube(
        "https://youtu.be/abc123", tmp_path, "720p",
        on_progress=progress.append, spawner=fake_popen,
    )
    assert result == target
    assert captured and captured[0][-1] == "https://youtu.be/abc123"
    # Streaming 100% is held at 99% until the saved file is verified.
    assert progress == [0.0, 50.0, 99.0, 100.0]


def test_download_progress_handles_fragment_estimate_and_format_restart(tmp_path):
    target = tmp_path / "video.mp4"
    target.write_bytes(b"data")

    def fake_popen(_command):
        return FakeProcess([
            "[download] 100.0% of ~   712.00B at 400B/s ETA Unknown (frag 0/4)",
            "[download]   0.2% of ~ 356.00KiB at 400B/s ETA Unknown (frag 1/4)",
            "[download] 100.0% of ~ 356.00KiB at 400B/s ETA Unknown (frag 2/4)",
            "[download] 100.0% of ~ 712.00KiB at 400B/s ETA Unknown (frag 4/4)",
            "[download] Destination: audio.m4a",
            "[download]   0.0% of 10.00MiB",
            "[download]  50.0% of 10.00MiB",
            str(target),
        ])

    progress = []
    download_youtube(
        "https://youtu.be/abc123", tmp_path, "720p",
        on_progress=progress.append, spawner=fake_popen,
    )
    # Never stuck at the bogus early 100%, fragment progress advances, and a
    # second format restarts from 0% instead of being suppressed.
    assert progress[0] == 0.0
    assert 25.0 in progress and 50.0 in progress
    assert progress.count(100.0) == 1 and progress[-1] == 100.0
    assert 0.0 in progress[progress.index(50.0):]  # audio format restart reported
    assert all(0.0 <= value <= 100.0 for value in progress)


def test_download_control_pause_resume_cancel(monkeypatch):
    import os
    import signal

    if os.name != "posix":
        pytest.skip("POSIX process-group signals only")
    from aurorax.services import downloads

    calls = []
    monkeypatch.setattr(downloads.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(downloads.os, "killpg", lambda pgid, sig: calls.append((pgid, sig)))

    class Proc:
        pid = 4242

    control = DownloadControl()
    control.attach(Proc())
    assert control.pause() is True
    assert control.paused is True
    assert control.pause() is False
    assert control.resume() is True
    assert control.paused is False
    assert control.resume() is False
    assert control.pause() is True
    assert control.cancel() is True
    assert control.cancelled is True
    assert not control.paused
    assert control.pause() is False
    assert control.cancel() is False
    assert calls == [
        (4242, signal.SIGSTOP),
        (4242, signal.SIGCONT),
        (4242, signal.SIGSTOP),
        (4242, signal.SIGKILL),
    ]


def test_download_youtube_cancel_cleans_partial_files(tmp_path):
    control = DownloadControl()
    control.cancel()

    def fake_popen(_command):
        incomplete = incomplete_dir(tmp_path)
        incomplete.mkdir(parents=True, exist_ok=True)
        (incomplete / "video.f137.mp4.part").write_bytes(b"partial")
        (tmp_path / "video.f137.mp4.part").write_bytes(b"partial")
        return FakeProcess([], code=-9)

    with pytest.raises(DownloadCancelled):
        download_youtube(
            "https://youtu.be/abc123", tmp_path, "720p",
            control=control, spawner=fake_popen,
        )
    assert not list(tmp_path.iterdir())


def test_download_youtube_interrupt_preserves_partial_for_resume(tmp_path):
    control = DownloadControl()

    class InterruptingStdout:
        def __iter__(self):
            yield "[download]  10.0% of 10MiB\n"
            control.interrupt()

    class InterruptingProcess:
        stdout = InterruptingStdout()

        def wait(self, timeout=None):
            return -9

    def fake_popen(_command):
        incomplete = incomplete_dir(tmp_path)
        incomplete.mkdir(parents=True, exist_ok=True)
        (incomplete / "video.f137.mp4.part").write_bytes(b"partial")
        return InterruptingProcess()

    with pytest.raises(DownloadInterrupted):
        download_youtube(
            "https://youtu.be/abc123", tmp_path, "720p",
            control=control, spawner=fake_popen,
        )
    assert control.interrupted is True
    assert (incomplete_dir(tmp_path) / "video.f137.mp4.part").read_bytes() == b"partial"


def test_download_youtube_raises_on_failure_and_cleans_partials(tmp_path, monkeypatch):
    def fake_popen(_command):
        incomplete = incomplete_dir(tmp_path)
        incomplete.mkdir(parents=True, exist_ok=True)
        (incomplete / "video.f137.mp4.part").write_bytes(b"partial")
        return FakeProcess(["ERROR: Video unavailable"], code=1)

    with pytest.raises(YtDlpError, match="Video unavailable"):
        download_youtube(
            "https://youtu.be/abc123", tmp_path, "720p", spawner=fake_popen,
        )
    assert not incomplete_dir(tmp_path).exists()


def test_video_id_and_thumbnail_url_from_filename():
    from aurorax.services.downloads import (
        thumbnail_url_for_filename,
        video_id_from_filename,
    )

    name = "Haunter vs. Kadabra ｜ FULL EPISODE 23 [9IymXcXl4fk].mp4"
    assert video_id_from_filename(name) == "9IymXcXl4fk"
    assert (
        thumbnail_url_for_filename(name)
        == "https://i.ytimg.com/vi/9IymXcXl4fk/maxresdefault.jpg"
    )
    assert video_id_from_filename("local video [not-an-id].mp4") == ""
    assert thumbnail_url_for_filename("local video.mp4") is None


def _image_bytes(size, image_format="PNG"):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (20, 120, 210)).save(buffer, format=image_format)
    return buffer.getvalue()


def test_video_id_and_thumbnail_fetch(monkeypatch):
    from aurorax.services.downloads import fetch_thumbnail, video_id_from_uri

    assert video_id_from_uri("https://youtu.be/abc12345678") == "abc12345678"
    assert video_id_from_uri("https://www.youtube.com/watch?v=abc12345678") == "abc12345678"
    assert video_id_from_uri("/local/video.mp4") == ""

    image = _image_bytes((1280, 720), "JPEG")

    class FakeResponse:
        def read(self, _n):
            return image

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(
        "aurorax.services.downloads.urllib.request.urlopen",
        lambda *_a, **_kw: FakeResponse(),
    )
    assert fetch_thumbnail("https://youtu.be/abc12345678") == image
    assert fetch_thumbnail("/local/video.mp4") is None


def test_thumbnail_fetch_falls_back_from_missing_or_placeholder_images(monkeypatch):
    from urllib.error import HTTPError

    from aurorax.services.downloads import fetch_thumbnail

    requests = []
    low_placeholder = _image_bytes((120, 90))
    good = _image_bytes((640, 480))

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        requests.append(url)
        if url.endswith("maxresdefault.jpg"):
            raise HTTPError(url, 404, "Not Found", {}, None)

        class Response:
            def __init__(self, payload):
                self.payload = payload

            def read(self, _n):
                return self.payload

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        if url.endswith("hq720.jpg"):
            return Response(low_placeholder)
        if url.endswith("sddefault.jpg"):
            return Response(good)
        raise AssertionError(f"unexpected request {url}")

    monkeypatch.setattr(
        "aurorax.services.downloads.urllib.request.urlopen", fake_urlopen,
    )
    assert fetch_thumbnail("https://youtu.be/abc12345678") == good
    assert [url.rsplit("/", 1)[-1] for url in requests] == [
        "maxresdefault.jpg", "hq720.jpg", "sddefault.jpg",
    ]


def test_build_download_command_with_real_executable():
    from aurorax.services.ytdlp import ytdlp_executable

    exe = ytdlp_executable()
    assert exe is not None
    parts = exe.split() if isinstance(exe, str) else list(exe)
    cmd = build_download_command("https://youtu.be/abc123", "/tmp/AuroraX", "720p")
    assert cmd[: len(parts)] == parts
    assert all(len(part) > 1 for part in cmd[: len(parts)])


def test_partial_download_patterns_and_cleanup(tmp_path):
    from aurorax.services.downloads import cleanup_partial_downloads, is_partial_download

    partial_names = [
        "Video [abc12345678].mp4.part",
        "Video [abc12345678].mp4.ytdl",
        "Video [abc12345678].mp4.part-Frag7",
        "Video [abc12345678].mp4.part-Frag7.part",
        "Video [abc12345678].temp.mp4",
        "Video [abc12345678].orig.mp4",
        "Video [abc12345678].temp",
    ]
    completed_names = [
        "Video [abc12345678].mp4",
        "holiday.temp.mp4",  # user-renamed completed file, not a yt-dlp temp
        "My Video.mp4",
        "notes.txt",
    ]
    for name in partial_names + completed_names:
        (tmp_path / name).write_bytes(b"data")

    assert all(is_partial_download(name) for name in partial_names)
    assert not any(is_partial_download(name) for name in completed_names)

    removed = cleanup_partial_downloads(tmp_path)
    assert {path.name for path in removed} == set(partial_names)
    assert {path.name for path in tmp_path.iterdir()} == set(completed_names)
    assert cleanup_partial_downloads(tmp_path) == []
    assert cleanup_partial_downloads(tmp_path / "missing") == []

    incomplete = incomplete_dir(tmp_path)
    incomplete.mkdir()
    (incomplete / "Video [abc12345678].f137.mp4.part").write_bytes(b"partial")
    removed_incomplete = clear_incomplete_downloads(tmp_path)
    assert {path.name for path in removed_incomplete} == {
        "Video [abc12345678].f137.mp4.part"
    }
    assert not incomplete.exists()
    assert {path.name for path in tmp_path.iterdir()} == set(completed_names)
    assert clear_incomplete_downloads(tmp_path) == []


def test_renamed_file_path_keeps_extension_and_validates(tmp_path):
    from aurorax.services.downloads import renamed_file_path

    source = tmp_path / "Clip [abc12345678].mp4"
    assert renamed_file_path(source, "Summer Holiday") == tmp_path / "Summer Holiday.mp4"
    assert renamed_file_path(source, "  Summer Holiday  ") == tmp_path / "Summer Holiday.mp4"
    assert renamed_file_path(source, "Summer Holiday.mp4") == tmp_path / "Summer Holiday.mp4"
    assert renamed_file_path(source, "Summer Holiday.MP4") == tmp_path / "Summer Holiday.mp4"
    assert renamed_file_path(source, "Summer Holiday.m4a") == tmp_path / "Summer Holiday.mp4"
    assert renamed_file_path(source, "Clip.v2") == tmp_path / "Clip.v2.mp4"
    assert renamed_file_path(tmp_path / "notes", "Holiday.mp4") == tmp_path / "Holiday.mp4"

    for bad in ("", "   ", ".", "..", "a/b", "a\\b", "bad\x01name"):
        with pytest.raises(ValueError):
            renamed_file_path(source, bad)
