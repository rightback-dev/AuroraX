"""Persist unfinished YouTube downloads so the queue survives a restart.

Only metadata is stored here; partial media files live in the hidden
``.incomplete`` folder inside the downloads folder. The file is written
atomically and corrupt data is quarantined instead of breaking startup.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from aurorax.storage.fileio import atomic_write_text

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_MAX_JOBS = 200
_DOWNLOAD_KINDS = ("video", "video_only", "audio_only")
_QUALITIES = ("360p", "480p", "720p", "1080p", "best")


@dataclass(frozen=True, slots=True)
class QueuedDownload:
    url: str
    title: str
    folder: str
    quality: str = "720p"
    kind: str = "video"
    index: int = 1
    total: int = 1
    active: bool = False


def _clean_job(entry) -> QueuedDownload | None:
    if not isinstance(entry, dict):
        return None
    url = entry.get("url")
    if not isinstance(url, str) or not url.strip() or len(url) > 4000:
        return None
    folder = entry.get("folder")
    if not isinstance(folder, str) or not folder.strip() or len(folder) > 4000:
        return None
    title = entry.get("title")
    if not isinstance(title, str) or not title.strip():
        title = url.strip()
    quality = entry.get("quality")
    if quality not in _QUALITIES:
        quality = "720p"
    kind = entry.get("kind")
    if kind not in _DOWNLOAD_KINDS:
        kind = "video"
    raw_index = entry.get("index", 1)
    raw_total = entry.get("total", 1)
    index = raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool) and raw_index > 0 else 1
    total = raw_total if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total > 0 else index
    return QueuedDownload(
        url=url.strip(),
        title=title.strip()[:500],
        folder=folder.strip(),
        quality=quality,
        kind=kind,
        index=index,
        total=max(index, total),
        active=bool(entry.get("active")),
    )


def load_download_queue(path: str | Path) -> tuple[QueuedDownload, ...]:
    """Read saved unfinished jobs; missing/corrupt state yields an empty queue."""
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("Could not read download queue (%s); starting empty", exc)
        return ()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("download queue root must be an object")
    except ValueError as exc:
        backup = path.with_suffix(path.suffix + ".corrupt")
        log.warning("Download queue is corrupt (%s); moved to %s", exc, backup)
        try:
            os.replace(path, backup)
        except OSError:
            pass
        return ()
    raw_jobs = data.get("jobs")
    if not isinstance(raw_jobs, list):
        return ()
    jobs = []
    for raw_job in raw_jobs[:_MAX_JOBS]:
        job = _clean_job(raw_job)
        if job is not None:
            jobs.append(job)
    return tuple(jobs)


def save_download_queue(path: str | Path, jobs) -> bool:
    """Atomically store unfinished jobs in queue order."""
    entries = []
    for job in list(jobs)[:_MAX_JOBS]:
        if not isinstance(job, QueuedDownload):
            continue
        entries.append({
            "url": job.url,
            "title": job.title,
            "folder": job.folder,
            "quality": job.quality,
            "kind": job.kind,
            "index": job.index,
            "total": job.total,
            "active": job.active,
        })
    payload = {"schema": SCHEMA_VERSION, "jobs": entries}
    try:
        atomic_write_text(path, json.dumps(payload, indent=1) + "\n")
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.warning("Could not save download queue: %s", exc)
        return False
