"""Sorting rules for the Downloads tab (pure logic, no UI or file I/O)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from aurorax.core.formatting import natural_key

_SORT_LABELS = (
    ("custom", "Custom order", "Custom"),
    ("newest", "Newest first", "Newest"),
    ("oldest", "Oldest first", "Oldest"),
    ("name", "Name A–Z", "Name A–Z"),
    ("name_desc", "Name Z–A", "Name Z–A"),
    ("folder", "Folder A–Z", "Folder A–Z"),
    ("largest", "Largest first", "Largest"),
    ("smallest", "Smallest first", "Smallest"),
)

DOWNLOAD_SORT_MODES = tuple(mode for mode, _label, _short in _SORT_LABELS)
DOWNLOAD_SORT_LABELS = {mode: label for mode, label, _short in _SORT_LABELS}
DOWNLOAD_SORT_SHORT_LABELS = {mode: short for mode, _label, short in _SORT_LABELS}
DOWNLOAD_SORT_DEFAULT = "custom"


def normalize_download_sort(value) -> str:
    """Return a known Downloads sort mode, falling back to custom order."""
    return value if isinstance(value, str) and value in DOWNLOAD_SORT_LABELS else DOWNLOAD_SORT_DEFAULT


@dataclass(frozen=True, slots=True)
class DownloadSortEntry:
    """One visible download with the metadata available while scanning."""

    relative_path: str
    title: str
    folder: str
    modified: float
    size: int


def sort_download_entries(
    entries: Sequence[DownloadSortEntry], mode: str,
) -> list[DownloadSortEntry]:
    """Sort download entries for ``mode``.

    ``custom`` is a no-op because its saved manual order is applied by the
    Downloads panel. Ties always fall back to natural relative-path ordering
    so refreshes stay stable.
    """
    mode = normalize_download_sort(mode)
    ordered = list(entries)
    if mode == "custom":
        return ordered

    def path_key(entry: DownloadSortEntry) -> list:
        return natural_key(entry.relative_path)

    def name_key(entry: DownloadSortEntry) -> list:
        return natural_key(entry.title)

    if mode == "newest":
        ordered.sort(key=lambda entry: (-entry.modified, path_key(entry)))
    elif mode == "oldest":
        ordered.sort(key=lambda entry: (entry.modified, path_key(entry)))
    elif mode == "name":
        ordered.sort(key=lambda entry: (name_key(entry), path_key(entry)))
    elif mode == "name_desc":
        ordered.sort(
            key=lambda entry: (name_key(entry), path_key(entry)), reverse=True,
        )
    elif mode == "folder":
        ordered.sort(key=lambda entry: (
            natural_key(entry.folder), name_key(entry), path_key(entry),
        ))
    elif mode == "largest":
        ordered.sort(key=lambda entry: (-entry.size, path_key(entry)))
    elif mode == "smallest":
        ordered.sort(key=lambda entry: (entry.size, path_key(entry)))
    return ordered
