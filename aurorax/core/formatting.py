"""Small pure helpers for text."""
from __future__ import annotations

import re


def format_time(seconds: float | None) -> str:
    """``75 -> '01:15'``; one hour or more -> ``'1:02:03'``."""
    if seconds is None or seconds < 0:
        seconds = 0
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def natural_key(text: str) -> list:
    """Sort key so 'track2' comes before 'track10' (and case is ignored)."""
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", text)]
