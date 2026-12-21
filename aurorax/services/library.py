"""Finding media on disk. No dialogs and no widgets here - just data in, data out."""
from __future__ import annotations

import os
from pathlib import Path

from aurorax.config import MEDIA_EXTS
from aurorax.core.formatting import natural_key
from aurorax.core.models import MediaItem


def scan_folder(folder: str | Path, *, recursive: bool = False) -> list[MediaItem]:
    """Return the media files in ``folder``, naturally sorted (track2 before track10).

    Hidden files and folders are skipped; unreadable folders are ignored.
    Raises ``NotADirectoryError`` if ``folder`` isn't a directory.
    """
    root = Path(folder)
    if not root.is_dir():
        raise NotADirectoryError(str(root))

    found: list[Path] = []
    for current, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if not recursive:
            dirs[:] = []
        for name in names:
            if name.startswith("."):
                continue
            path = Path(current) / name
            if path.suffix.lower() in MEDIA_EXTS:
                found.append(path)

    found.sort(key=lambda p: natural_key(str(p.relative_to(root))))
    return [MediaItem.from_path(p) for p in found]
