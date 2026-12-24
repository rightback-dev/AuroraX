import sqlite3

import aurorax.storage.history as history_module
from aurorax.core.models import MediaItem, MediaKind
from aurorax.storage.history import HistoryStore


def stream_item(uri="https://radio.example/live", title="Radio Live"):
    return MediaItem.from_uri(uri, title, logo="https://img/logo.png",
                              group="News", tvg_id="ch1")


def test_record_play_upserts_and_orders_recent(tmp_path):
    db = tmp_path / "history.db"
    store = HistoryStore(db)
    try:
        first = stream_item("https://example.com/one", "One")
        second = stream_item("https://example.com/two", "Two")
        store.record_play(first, now=100.0)
        store.record_play(second, now=200.0)
        assert [item.title for item in store.recent()] == ["Two", "One"]

        updated = MediaItem(uri=first.uri, title="One Updated", kind=MediaKind.AUDIO)
        store.record_play(updated, now=300.0)
        recents = store.recent()
        assert [item.title for item in recents] == ["One Updated", "Two"]
        assert recents[0].uri == first.uri

        with sqlite3.connect(db) as conn:
            row = conn.execute(
                "SELECT title, play_count, last_played FROM recent WHERE uri = ?",
                (first.uri,),
            ).fetchone()
        assert row == ("One Updated", 2, 300.0)
        assert len(store.recent(limit=1)) == 1
        assert store.recent(limit=1)[0].title == "One Updated"
    finally:
        store.close()


def test_recent_caps_to_max_recent(tmp_path, monkeypatch):
    monkeypatch.setattr(history_module, "MAX_RECENT", 3)
    store = HistoryStore(tmp_path / "history.db")
    try:
        for index in range(6):
            store.record_play(stream_item(f"https://example.com/{index}", f"Item {index}"),
                              now=float(index))
        items = store.recent(limit=10)
        assert [item.title for item in items] == ["Item 5", "Item 4", "Item 3"]
    finally:
        store.close()


def test_recent_only_existing_filters_deleted_local_files(tmp_path):
    local = tmp_path / "song.mp3"
    local.write_bytes(b"not really audio")
    stream = stream_item()
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.record_play(MediaItem.from_path(local), now=100.0)
        store.record_play(stream, now=200.0)
        assert [item.uri for item in store.recent()] == [stream.uri, str(local)]
        assert [item.uri for item in store.recent(only_existing=False)] == [stream.uri, str(local)]

        local.unlink()
        assert [item.uri for item in store.recent()] == [stream.uri]
        assert len(store.recent(only_existing=False)) == 2

        store.remove_recent(str(local))
        assert [item.uri for item in store.recent(only_existing=False)] == [stream.uri]

        store.clear_recent()
        assert store.recent(only_existing=False) == []
    finally:
        store.close()


def test_favorites_toggle_and_favorite_uris(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        first = stream_item("https://example.com/a", "A")
        second = stream_item("https://example.com/b", "B")
        assert not store.is_favorite(first.uri)
        assert store.favorite_uris() == set()

        store.set_favorite(first, True)
        store.set_favorite(second, True)
        store.set_favorite(first, True)  # idempotent
        assert store.is_favorite(first.uri)
        assert store.favorite_uris() == {first.uri, second.uri}
        assert {item.uri for item in store.favorites()} == {first.uri, second.uri}

        store.set_favorite(first, False)
        assert not store.is_favorite(first.uri)
        assert store.favorite_uris() == {second.uri}

        store.clear_favorites()
        assert store.favorites() == []
        assert store.favorite_uris() == set()
    finally:
        store.close()


def test_favorites_order_persists(tmp_path):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    try:
        items = [stream_item(f"https://example.com/{n}", n) for n in "ABCD"]
        for item in items:
            store.set_favorite(item, True)
        reordered = [items[2], items[0], items[3], items[1]]
        store.set_favorites_order(reordered)
        assert [item.title for item in store.favorites()] == ["C", "A", "D", "B"]
    finally:
        store.close()
    reopened = HistoryStore(path)
    try:
        assert [item.title for item in reopened.favorites()] == ["C", "A", "D", "B"]
    finally:
        reopened.close()


def test_saved_playlists(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        item = stream_item("https://example.com/watch?v=1", "Playlist")
        assert not store.is_playlist_saved(item.uri)
        store.set_playlist_saved(item, True)
        assert store.is_playlist_saved(item.uri)

        saved = store.saved_playlists()
        assert len(saved) == 1
        assert saved[0].uri == item.uri
        assert saved[0].title == "Playlist"
        assert saved[0].group == "News"
        assert saved[0].logo == "https://img/logo.png"

        store.set_playlist_saved(
            MediaItem(item.uri, "Playlist Updated", MediaKind.UNKNOWN, group="Other"), True,
        )
        saved = store.saved_playlists()
        assert len(saved) == 1
        assert saved[0].title == "Playlist Updated"
        assert saved[0].group == "Other"

        store.set_playlist_saved(item, False)
        assert not store.is_playlist_saved(item.uri)
        assert store.saved_playlists() == []

        store.set_playlist_saved(item, True)
        store.clear_saved_playlists()
        assert store.saved_playlists() == []
    finally:
        store.close()


def test_corrupt_database_is_quarantined(tmp_path):
    db = tmp_path / "history.db"
    db.write_bytes(b"this is not a sqlite database")
    store = HistoryStore(db)
    try:
        assert (tmp_path / "history.db.corrupt").read_bytes() == b"this is not a sqlite database"
        assert store.recent() == []
        store.record_play(stream_item(), now=10.0)
        assert len(store.recent()) == 1
    finally:
        store.close()


def test_v1_schema_migrates_to_latest(tmp_path):
    db = tmp_path / "history.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(history_module._SCHEMA_V1)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1

    store = HistoryStore(db)
    try:
        with sqlite3.connect(db) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == history_module.SCHEMA_VERSION == 4
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = {row[1] for row in conn.execute("PRAGMA table_info(recent)")}
        assert {"recent", "favorites", "saved_playlists"} <= tables
        assert "guide_url" in columns
        item = stream_item()
        store.set_playlist_saved(item, True)
        assert store.is_playlist_saved(item.uri)
    finally:
        store.close()


def test_v2_schema_migrates_and_preserves_guide_url(tmp_path):
    db = tmp_path / "history.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(history_module._SCHEMA_V1)
        conn.executescript(history_module._SCHEMA_V2)
        conn.execute(
            "INSERT INTO recent (uri, title, kind, last_played) VALUES (?, ?, ?, ?)",
            ("https://old.example/live", "Old", "unknown", 1.0),
        )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2

    store = HistoryStore(db)
    try:
        old = store.recent()[0]
        assert old.title == "Old" and old.guide_url is None

        item = MediaItem.from_uri(
            "https://tv.example/live", "TV One", logo="https://img/logo.png",
            group="News", tvg_id="TVOne.us@East",
            guide_url="https://guide.example/us.xml.gz",
        )
        store.record_play(item, now=10.0)
        store.set_favorite(item, True)
        recent = store.recent()[0]
        favorite = store.favorites()[0]
        assert recent.guide_url == item.guide_url
        assert favorite.guide_url == item.guide_url
        assert favorite.tvg_id == item.tvg_id

        # Replaying an item without a guide link must not erase the stored one.
        store.record_play(MediaItem.from_uri(item.uri, "TV One"), now=20.0)
        assert store.recent()[0].guide_url == item.guide_url
    finally:
        store.close()


def test_playback_positions_and_v3_to_v4_migration(tmp_path):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    try:
        a = stream_item("https://youtu.be/mfOFfE5viNU", "A")
        b = stream_item("/videos/episode.mkv", "B")
        store.update_position(a.uri, 295.0, 1420.0)
        # Alternate YouTube URL for the same video resolves to the same position.
        assert store.position_for("https://www.youtube.com/watch?v=mfOFfE5viNU") == 295.0
        assert store.resume_info(a.uri) == (295.0, 1420.0)
        store.update_position(b.uri, 42.0, 120.0)
        assert set(store.positions()) == {"youtube:mfOFfE5viNU", b.uri}
        store.clear_position(a.uri)
        assert store.resume_info(a.uri) is None
        assert store.resume_info(b.uri) == (42.0, 120.0)
    finally:
        store.close()
    # Reopening uses the v4 schema without re-migrating.
    store = HistoryStore(path)
    try:
        assert store.resume_info("/videos/episode.mkv") == (42.0, 120.0)
    finally:
        store.close()


def test_in_memory_database(tmp_path):
    store = HistoryStore(":memory:")
    try:
        item = stream_item()
        store.record_play(item, now=1.0)
        store.set_favorite(item)
        assert len(store.recent()) == 1
        assert store.favorite_uris() == {item.uri}
    finally:
        store.close()
        store.close()  # closing twice stays harmless


def test_rename_local_item_moves_recent_favorite_and_resume_point(tmp_path):
    old_path = tmp_path / "old.mp3"
    new_path = tmp_path / "new.mp3"
    old_item = MediaItem.from_path(old_path)
    new_item = MediaItem.from_path(new_path)
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.record_play(old_item, now=10.0)
        store.set_favorite(old_item, True)
        store.update_position(old_item.uri, 42.0, 120.0)

        store.rename_local_item(old_item.uri, new_item)

        assert [item.uri for item in store.recent(only_existing=False)] == [new_item.uri]
        assert [item.title for item in store.recent(only_existing=False)] == ["new"]
        assert store.favorite_uris() == {new_item.uri}
        assert store.is_favorite(new_item.uri)
        assert not store.is_favorite(old_item.uri)
        assert store.resume_info(new_item.uri) == (42.0, 120.0)
        assert store.position_for(old_item.uri) == 0.0
    finally:
        store.close()
