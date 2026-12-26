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


_EPISODE_CODE_RE = re.compile(
    r"(?<![a-z0-9])s(\d{1,3})[\s._-]*e(?:p(?:isode)?)?[\s._-]*(\d{1,4})(?![a-z0-9])",
    re.IGNORECASE,
)
_EPISODE_WORD_RE = re.compile(
    r"(?<![a-z0-9])(?:full\s+)?episode[\s._-]*(\d{1,4})(?![a-z0-9])",
    re.IGNORECASE,
)
_SEASON_WORD_RE = re.compile(
    r"(?<![a-z0-9])season[\s._-]*(\d{1,3})(?![a-z0-9])",
    re.IGNORECASE,
)


def episode_sort_key(name: str) -> tuple[int, int] | None:
    """Return ``(season, episode)`` parsed from a media filename, if present.

    Understands compact codes such as ``S02E30`` as well as YouTube titles
    like ``Title | FULL EPISODE 30 | Season 2`` (season defaults to 0 when
    only an episode number is given).
    """
    basename = re.split(r"[\\/]", str(name))[-1]
    code = _EPISODE_CODE_RE.search(basename)
    if code:
        return int(code.group(1)), int(code.group(2))
    word = _EPISODE_WORD_RE.search(basename)
    if word:
        season = _SEASON_WORD_RE.search(basename)
        return (int(season.group(1)) if season else 0), int(word.group(1))
    return None
