"""Recently played + favourites, kept in a small SQLite database.

SQLite is in the standard library, survives crashes, and scales to thousands of
rows (a 2,000-channel IPTV list is no problem). The schema is versioned with
``PRAGMA user_version`` so future changes can be migrated instead of breaking.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path

from aurorax.core.metadata import resume_key
from aurorax.core.models import MediaItem, MediaKind

log = logging.getLogger(__name__)

SCHEMA_VERSION = 4
MAX_RECENT = 500

_SCHEMA_V1 = """
BEGIN;
CREATE TABLE recent (
    uri         TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    kind        TEXT NOT NULL,
    logo        TEXT,
    group_name  TEXT,
    tvg_id      TEXT,
    last_played REAL NOT NULL,
    play_count  INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX idx_recent_last_played ON recent(last_played DESC);
CREATE TABLE favorites (
    uri        TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    logo       TEXT,
    group_name TEXT,
    tvg_id     TEXT,
    added      REAL NOT NULL
);
PRAGMA user_version = 1;
COMMIT;
"""

_SCHEMA_V2 = """
BEGIN;
CREATE TABLE IF NOT EXISTS saved_playlists (
    uri     TEXT PRIMARY KEY,
    title   TEXT NOT NULL,
    channel TEXT,
    logo    TEXT,
    added   REAL NOT NULL
);
PRAGMA user_version = 2;
COMMIT;
"""

_SCHEMA_V3 = """
BEGIN;
ALTER TABLE recent ADD COLUMN guide_url TEXT;
ALTER TABLE favorites ADD COLUMN guide_url TEXT;
PRAGMA user_version = 3;
COMMIT;
"""

_SCHEMA_V4 = """
BEGIN;
CREATE TABLE IF NOT EXISTS playback_positions (
    resume_key TEXT PRIMARY KEY,
    position   REAL NOT NULL,
    duration   REAL NOT NULL,
    updated    REAL NOT NULL
);
PRAGMA user_version = 4;
COMMIT;
"""


class HistoryStore:
    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = self._open()
        except sqlite3.DatabaseError as exc:  # file exists but is not a valid database
            log.error("History database is unreadable (%s); starting a fresh one", exc)
            self._quarantine()
            self._conn = self._open()

    # ---------------------------------------------------------------- recents
    def record_play(self, item: MediaItem, now: float | None = None) -> None:
        stamp = time.time() if now is None else now
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO recent
                    (uri, title, kind, logo, group_name, tvg_id, guide_url, last_played)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uri) DO UPDATE SET
                    title = excluded.title,
                    guide_url = COALESCE(excluded.guide_url, recent.guide_url),
                    last_played = excluded.last_played,
                    play_count = recent.play_count + 1
                """,
                (
                    item.uri, item.title, item.kind.value, item.logo, item.group,
                    item.tvg_id, item.guide_url, stamp,
                ),
            )
            self._conn.execute(
                "DELETE FROM recent WHERE uri NOT IN "
                "(SELECT uri FROM recent ORDER BY last_played DESC LIMIT ?)",
                (MAX_RECENT,),
            )

    def recent(self, limit: int = 50, only_existing: bool = True) -> list[MediaItem]:
        rows = self._conn.execute(
            "SELECT * FROM recent ORDER BY last_played DESC LIMIT ?", (limit * 2 if only_existing else limit,)
        ).fetchall()
        items = [self._to_item(row) for row in rows]
        if only_existing:  # skip local files that were deleted or moved
            items = [item for item in items if item.is_stream or os.path.isfile(item.uri)]
        return items[:limit]

    def remove_recent(self, uri: str) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM recent WHERE uri = ?", (uri,))

    def clear_recent(self) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM recent")

    # ------------------------------------------------------ playback positions
    def update_position(self, uri: str, position: float, duration: float) -> None:
        """Remember where a VOD/local item was left off."""
        key = resume_key(uri)
        if not key:
            return
        with self._conn:
            self._conn.execute(
                "INSERT INTO playback_positions (resume_key, position, duration, updated) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(resume_key) DO UPDATE SET "
                "position = excluded.position, duration = excluded.duration, "
                "updated = excluded.updated",
                (key, max(0.0, float(position)), max(0.0, float(duration)), time.time()),
            )

    def position_for(self, uri: str) -> float:
        row = self._conn.execute(
            "SELECT position FROM playback_positions WHERE resume_key = ?",
            (resume_key(uri),),
        ).fetchone()
        return float(row[0]) if row is not None else 0.0

    def resume_info(self, uri: str) -> tuple[float, float] | None:
        """Return ``(position, duration)`` for a saved resume point, if any."""
        row = self._conn.execute(
            "SELECT position, duration FROM playback_positions WHERE resume_key = ?",
            (resume_key(uri),),
        ).fetchone()
        if row is None or float(row[0]) < 3.0:
            return None
        return float(row[0]), float(row[1])

    def clear_position(self, uri: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM playback_positions WHERE resume_key = ?",
                (resume_key(uri),),
            )

    def positions(self) -> dict[str, float]:
        """Map canonical ``resume_key`` -> saved position for UI badges."""
        return {
            row[0]: float(row[1])
            for row in self._conn.execute(
                "SELECT resume_key, position FROM playback_positions"
            )
        }

    # -------------------------------------------------------------- favourites
    def set_favorite(self, item: MediaItem, on: bool = True) -> None:
        with self._conn:
            if on:
                self._conn.execute(
                    "INSERT INTO favorites "
                    "(uri, title, kind, logo, group_name, tvg_id, guide_url, added) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(uri) DO UPDATE SET "
                    "guide_url = COALESCE(excluded.guide_url, favorites.guide_url)",
                    (
                        item.uri, item.title, item.kind.value, item.logo, item.group,
                        item.tvg_id, item.guide_url, time.time(),
                    ),
                )
            else:
                self._conn.execute("DELETE FROM favorites WHERE uri = ?", (item.uri,))

    def is_favorite(self, uri: str) -> bool:
        return self._conn.execute("SELECT 1 FROM favorites WHERE uri = ?", (uri,)).fetchone() is not None

    def favorites(self) -> list[MediaItem]:
        rows = self._conn.execute("SELECT * FROM favorites ORDER BY added DESC").fetchall()
        return [self._to_item(row) for row in rows]

    def favorite_uris(self) -> set[str]:
        """Just the URIs, for star toggles in lists (no MediaItem allocation)."""
        return {row[0] for row in self._conn.execute("SELECT uri FROM favorites")}

    def set_favorites_order(self, items) -> None:
        """Persist the displayed order of favourites by re-stamping ``added``.

        Favourites are sorted by ``added DESC``, so assigning distinct decreasing
        timestamps avoids a schema migration while making the order durable.
        """
        base = time.time() + len(items)
        with self._conn:
            for index, item in enumerate(items):
                self._conn.execute(
                    "UPDATE favorites SET added = ? WHERE uri = ?",
                    (base - index, item.uri),
                )

    def clear_favorites(self) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM favorites")

    def rename_local_item(self, old_uri: str, new_item: MediaItem) -> None:
        """Move history/favourite/resume records to a renamed local file."""
        if not old_uri or old_uri == new_item.uri:
            return
        new_uri = new_item.uri
        old_key = resume_key(old_uri)
        new_key = resume_key(new_uri)
        with self._conn:
            for table in ("recent", "favorites"):
                self._conn.execute(f"DELETE FROM {table} WHERE uri = ?", (new_uri,))
                self._conn.execute(
                    f"UPDATE {table} SET uri = ?, title = ? WHERE uri = ?",
                    (new_uri, new_item.title, old_uri),
                )
            if old_key != new_key:
                self._conn.execute(
                    "DELETE FROM playback_positions WHERE resume_key = ?", (new_key,),
                )
                self._conn.execute(
                    "UPDATE playback_positions SET resume_key = ? WHERE resume_key = ?",
                    (new_key, old_key),
                )

    # ---------------------------------------------------------- saved playlists
    def set_playlist_saved(self, item: MediaItem, on: bool = True) -> None:
        """Save/remove a playlist (stored by its URL) for Watch Later."""
        with self._conn:
            if on:
                self._conn.execute(
                    "INSERT INTO saved_playlists (uri, title, channel, logo, added) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(uri) DO UPDATE SET "
                    "title = excluded.title, channel = excluded.channel, logo = excluded.logo",
                    (item.uri, item.title, item.group or "", item.logo, time.time()),
                )
            else:
                self._conn.execute("DELETE FROM saved_playlists WHERE uri = ?", (item.uri,))

    def is_playlist_saved(self, uri: str) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM saved_playlists WHERE uri = ?", (uri,),
        ).fetchone() is not None

    def saved_playlists(self) -> list[MediaItem]:
        rows = self._conn.execute(
            "SELECT * FROM saved_playlists ORDER BY added DESC"
        ).fetchall()
        return [self._playlist_to_item(row) for row in rows]

    def clear_saved_playlists(self) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM saved_playlists")

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    # --------------------------------------------------------------- internals
    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            conn.executescript(_SCHEMA_V1)
            version = 1
        if version == 1:
            conn.executescript(_SCHEMA_V2)
            version = 2
        if version == 2:
            conn.executescript(_SCHEMA_V3)
            version = 3
        if version == 3:
            conn.executescript(_SCHEMA_V4)
            version = 4
        if version > SCHEMA_VERSION:
            log.warning("History database is newer (v%s) than this app (v%s)", version, SCHEMA_VERSION)
        return conn

    def _quarantine(self) -> None:
        try:
            self._conn.close()
        except (AttributeError, sqlite3.Error):
            pass
        if self._path != ":memory:":
            try:
                os.replace(self._path, self._path + ".corrupt")
            except OSError:
                pass

    @staticmethod
    def _to_item(row: sqlite3.Row) -> MediaItem:
        try:
            kind = MediaKind(row["kind"])
        except ValueError:
            kind = MediaKind.UNKNOWN
        return MediaItem(
            row["uri"], row["title"], kind, row["logo"], row["group_name"],
            row["tvg_id"], row["guide_url"],
        )

    @staticmethod
    def _playlist_to_item(row: sqlite3.Row) -> MediaItem:
        return MediaItem(
            row["uri"], row["title"], MediaKind.UNKNOWN, row["logo"], row["channel"], None,
        )
