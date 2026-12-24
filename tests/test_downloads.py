"""YouTube download command construction and streaming download handling."""
import io

import pytest

from aurorax.services.downloads import build_download_command, download_youtube
from aurorax.services.ytdlp import YtDlpError


class FakeProcess:
    def __init__(self, lines, code=0):
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self._code = code
        self.commands = []

    def wait(self, timeout=None):
        return self._code


def test_build_download_command_uses_selected_quality_and_folder(monkeypatch):
    monkeypatch.setattr(
        "aurorax.services.downloads.ytdlp_executable",
        lambda: ["/usr/bin/python3", "-m", "yt_dlp"],
    )
    cmd = build_download_command("https://youtu.be/abc123", "/tmp/AuroraX", "480p")
    assert cmd[:4] == ["/usr/bin/python3", "-m", "yt_dlp", "--no-playlist"]
    assert "-f" in cmd
    assert cmd[cmd.index("-f") + 1] == (
        "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=480]+bestaudio/best[height<=480]/best"
    )
    assert "--merge-output-format" in cmd
    audio_cmd = build_download_command(
        "https://youtu.be/abc123", "/tmp/AuroraX", "720p", kind="audio_only",
    )
    assert audio_cmd[audio_cmd.index("-f") + 1] == "bestaudio[ext=m4a]/bestaudio/best"
    assert "--merge-output-format" not in audio_cmd
    video_cmd = build_download_command(
        "https://youtu.be/abc123", "/tmp/AuroraX", "720p", kind="video_only",
    )
    assert "bestaudio" not in video_cmd[video_cmd.index("-f") + 1]
    assert cmd[cmd.index("-o") + 1] == "/tmp/AuroraX/%(title).150B [%(id)s].%(ext)s"
    assert cmd[-1] == "https://youtu.be/abc123"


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
    assert progress == [0.0, 50.0, 100.0]


def test_download_youtube_raises_on_failure(tmp_path, monkeypatch):
    def fake_popen(_command):
        return FakeProcess(["ERROR: Video unavailable"], code=1)

    with pytest.raises(YtDlpError, match="Video unavailable"):
        download_youtube(
            "https://youtu.be/abc123", tmp_path, "720p", spawner=fake_popen,
        )


def test_video_id_and_thumbnail_fetch(monkeypatch):
    from aurorax.services.downloads import fetch_thumbnail, video_id_from_uri

    assert video_id_from_uri("https://youtu.be/abc12345678") == "abc12345678"
    assert video_id_from_uri("https://www.youtube.com/watch?v=abc12345678") == "abc12345678"
    assert video_id_from_uri("/local/video.mp4") == ""

    class FakeResponse:
        def read(self, _n):
            return b"jpeg-bytes"

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(
        "aurorax.services.downloads.urllib.request.urlopen",
        lambda *_a, **_kw: FakeResponse(),
    )
    assert fetch_thumbnail("https://youtu.be/abc12345678") == b"jpeg-bytes"
    assert fetch_thumbnail("/local/video.mp4") is None


def test_build_download_command_with_real_executable():
    from aurorax.services.ytdlp import ytdlp_executable

    exe = ytdlp_executable()
    assert exe is not None
    parts = exe.split() if isinstance(exe, str) else list(exe)
    cmd = build_download_command("https://youtu.be/abc123", "/tmp/AuroraX", "720p")
    assert cmd[: len(parts)] == parts
    assert all(len(part) > 1 for part in cmd[: len(parts)])
