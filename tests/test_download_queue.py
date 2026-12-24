"""Saved unfinished-download queue persistence."""
from aurorax.storage.download_queue import (
    QueuedDownload,
    load_download_queue,
    save_download_queue,
)


def test_save_and_load_download_queue_roundtrip(tmp_path):
    path = tmp_path / "download_queue.json"
    jobs = [
        QueuedDownload(
            url="https://youtu.be/active12345",
            title="Active Video",
            folder="/downloads/AuroraX",
            quality="1080p",
            kind="video",
            index=2,
            total=3,
            active=True,
        ),
        QueuedDownload(
            url="https://youtu.be/queued12345",
            title="Queued Video",
            folder="/downloads/AuroraX",
            quality="720p",
            kind="audio_only",
            index=3,
            total=3,
            active=False,
        ),
    ]
    assert save_download_queue(path, jobs)
    assert load_download_queue(path) == tuple(jobs)
    assert save_download_queue(path, ())
    assert load_download_queue(path) == ()


def test_load_download_queue_quarantines_corrupt_state(tmp_path):
    path = tmp_path / "download_queue.json"
    assert load_download_queue(path) == ()
    path.write_text("{broken json", encoding="utf-8")
    assert load_download_queue(path) == ()
    assert (tmp_path / "download_queue.json.corrupt").is_file()
    assert not path.exists()


def test_load_download_queue_skips_invalid_entries_and_defaults(tmp_path):
    path = tmp_path / "download_queue.json"
    path.write_text(
        '{"jobs": ['
        '{"url": "", "folder": "/tmp"},'
        '{"url": "https://youtu.be/ok123456789", "title": "", "folder": "/tmp",'
        ' "quality": "bogus", "kind": "bogus", "index": "x", "total": 0, "active": 1},'
        '"not a dict"'
        ']}',
        encoding="utf-8",
    )
    jobs = load_download_queue(path)
    assert len(jobs) == 1
    assert jobs[0].url == "https://youtu.be/ok123456789"
    assert jobs[0].title == "https://youtu.be/ok123456789"
    assert jobs[0].quality == "720p"
    assert jobs[0].kind == "video"
    assert jobs[0].index == 1
    assert jobs[0].total == 1
    assert jobs[0].active is True

    path.write_text("[]", encoding="utf-8")
    assert load_download_queue(path) == ()
