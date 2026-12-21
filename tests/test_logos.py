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
