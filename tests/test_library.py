"""Local folder scanning and sort order."""
from pathlib import Path

import pytest

from aurorax.services.library import scan_folder


def test_scan_folder_orders_numbered_episodes_by_episode(tmp_path):
    names = [
        "The Misty Mermaid ｜ POKÉMON FULL EPISODE 6 ｜ Season 2 [id].mp4",
        "S02E30 - The Lost Lapras [_cy6tWoHHVA].mp4",
        "Title | EPISODE 10 | Season 2 [id].mp4",
        "Princess vs. Princess ｜ POKÉMON FULL EPISODE 1 ｜ Season 2 [id].mp4",
        "track10.mp3",
        "track2.mp3",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"x")

    titles = [item.title for item in scan_folder(tmp_path)]
    assert titles == [
        "Princess vs. Princess ｜ POKÉMON FULL EPISODE 1 ｜ Season 2 [id]",
        "The Misty Mermaid ｜ POKÉMON FULL EPISODE 6 ｜ Season 2 [id]",
        "Title | EPISODE 10 | Season 2 [id]",
        "S02E30 - The Lost Lapras [_cy6tWoHHVA]",
        "track2",
        "track10",
    ]


def test_scan_folder_skips_hidden_files_and_ignores_non_media(tmp_path):
    (tmp_path / ".hidden.mp4").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "clip.mp4").write_bytes(b"x")

    assert [item.uri for item in scan_folder(tmp_path)] == [str(tmp_path / "clip.mp4")]


def test_scan_folder_raises_for_missing_directory(tmp_path):
    with pytest.raises(NotADirectoryError):
        scan_folder(Path(tmp_path / "missing"))
