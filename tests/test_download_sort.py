"""Pure sorting rules and settings validation for the Downloads tab."""
from aurorax.core.download_sort import (
    DOWNLOAD_SORT_DEFAULT,
    DOWNLOAD_SORT_LABELS,
    DOWNLOAD_SORT_MODES,
    DownloadSortEntry,
    normalize_download_sort,
    sort_download_entries,
)
from aurorax.storage.settings import Settings


def _entry(rel, title, folder="", modified=0.0, size=0):
    return DownloadSortEntry(rel, title, folder, modified, size)


def test_download_sort_modes_and_validation():
    assert DOWNLOAD_SORT_DEFAULT == "custom"
    assert "newest" in DOWNLOAD_SORT_MODES
    assert DOWNLOAD_SORT_LABELS["name_desc"] == "Name Z–A"
    assert normalize_download_sort("folder") == "folder"
    for bad in ("", "size", None, 3, True):
        assert normalize_download_sort(bad) == "custom"
    assert Settings().download_sort == "custom"
    for mode in DOWNLOAD_SORT_MODES:
        assert Settings.from_dict({"download_sort": mode}).download_sort == mode
    for bad in ("sideways", "", None, 1):
        assert Settings.from_dict({"download_sort": bad}).download_sort == "custom"


def test_sort_by_date_name_folder_and_size():
    entries = [
        _entry("b.mp4", "Track 10", "Shows", 30.0, 50),
        _entry("a.mp4", "track 2", "Shows", 10.0, 90),
        _entry("Root.mp4", "Alpha", "", 20.0, 10),
        _entry("c.mp4", "Track 2", "Movies", 20.0, 40),
    ]

    assert [e.relative_path for e in sort_download_entries(entries, "custom")] == [
        "b.mp4", "a.mp4", "Root.mp4", "c.mp4",
    ]
    assert [e.relative_path for e in sort_download_entries(entries, "newest")] == [
        "b.mp4", "c.mp4", "Root.mp4", "a.mp4",
    ]
    assert [e.relative_path for e in sort_download_entries(entries, "oldest")] == [
        "a.mp4", "c.mp4", "Root.mp4", "b.mp4",
    ]

    by_name = [e.relative_path for e in sort_download_entries(entries, "name")]
    assert by_name == ["Root.mp4", "a.mp4", "c.mp4", "b.mp4"]
    assert [e.relative_path for e in sort_download_entries(entries, "name_desc")] == list(
        reversed(by_name)
    )

    by_folder = [e.relative_path for e in sort_download_entries(entries, "folder")]
    assert by_folder == ["Root.mp4", "c.mp4", "a.mp4", "b.mp4"]

    assert [e.relative_path for e in sort_download_entries(entries, "largest")] == [
        "a.mp4", "b.mp4", "c.mp4", "Root.mp4",
    ]
    assert [e.relative_path for e in sort_download_entries(entries, "smallest")] == [
        "Root.mp4", "c.mp4", "b.mp4", "a.mp4",
    ]


def test_newest_and_oldest_tie_break_by_natural_path():
    entries = [
        _entry("clip10.mp4", "clip10", modified=5.0),
        _entry("clip2.mp4", "clip2", modified=5.0),
    ]
    assert [e.relative_path for e in sort_download_entries(entries, "newest")] == [
        "clip2.mp4", "clip10.mp4",
    ]
    assert [e.relative_path for e in sort_download_entries(entries, "oldest")] == [
        "clip2.mp4", "clip10.mp4",
    ]
