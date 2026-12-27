"""Real-libmpv and full-app smoke checks.

The engine test runs without a display (vo=null / ao=null). The app test needs
a display; on Linux CI run ``xvfb-run -a pytest``. Both skip cleanly when the
platform cannot provide libmpv or a display.
"""
import gc
import logging
import os
import sys

import pytest

from aurorax.services.ytdlp import ytdl_format_for_quality


def test_mpv_engine_reports_available_video_track_when_hidden():
    from types import SimpleNamespace

    from aurorax.engine.mpv_engine import MpvEngine

    engine = object.__new__(MpvEngine)
    # Audio-only YouTube Music style HTTP stream: real video exists but mpv's
    # vid=no leaves it unselected; embedded album art does not count.
    engine._mpv = SimpleNamespace(track_list=[
        {"type": "video", "selected": False, "albumart": False},
        {"type": "audio", "selected": True, "albumart": False},
    ])
    assert engine._has_real_video() is False
    assert engine._has_video_track() is True

    engine._mpv = SimpleNamespace(track_list=[
        {"type": "video", "selected": True, "albumart": False},
        {"type": "audio", "selected": True, "albumart": False},
    ])
    assert engine._has_real_video() is True
    assert engine._has_video_track() is True

    engine._mpv = SimpleNamespace(track_list=[
        {"type": "video", "selected": True, "albumart": True},
        {"type": "audio", "selected": True, "albumart": False},
    ])
    assert engine._has_real_video() is False
    assert engine._has_video_track() is False


    engine._mpv = SimpleNamespace(track_list=[
        {"type": "audio", "selected": True, "albumart": False},
    ])
    assert engine._has_real_video() is False
    assert engine._has_video_track() is False


def test_mpv_engine_headless_options():
    pytest.importorskip("mpv")
    from aurorax.engine.mpv_engine import MpvEngine, MpvEngineError

    try:
        engine = MpvEngine(None, headless=True, enable_ytdl=True, youtube_quality="480p")
    except MpvEngineError as exc:
        pytest.skip(f"libmpv is not available: {exc}")
    try:
        mpv = engine._mpv
        assert abs(float(mpv["audio-buffer"]) - 0.5) < 1e-6
        assert mpv["cache-pause"] in ("yes", True)
        cache_bytes = int(mpv["demuxer-max-bytes"])
        back_bytes = int(mpv["demuxer-max-back-bytes"])
        assert 16 * 1024 * 1024 <= cache_bytes <= 32 * 1024 * 1024
        assert 4 * 1024 * 1024 <= back_bytes <= 8 * 1024 * 1024
        assert 0 < float(mpv["demuxer-readahead-secs"]) <= 15.0
        assert mpv["ytdl-format"] == ytdl_format_for_quality("480p")
        assert mpv["ytdl-raw-options"] == {
            "extractor-args": "youtube:player_client=visionos",
        }

        engine.set_ytdl_quality("1080p")
        assert mpv["ytdl-format"] == ytdl_format_for_quality("1080p")
        engine.set_hardware_decoding(False)
        assert mpv["hwdec"] in ("no", ["no"])
        engine.set_video_enabled(False)
        assert mpv["vid"] in ("no", False)
        engine.set_video_enabled(True)
        assert mpv["vid"] in ("auto", True)
    finally:
        engine.shutdown()


def test_app_starts_and_closes(tmp_path, monkeypatch, caplog):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    try:
        from aurorax.ui.main_window import App
    except Exception as exc:  # pragma: no cover - import guard for optional GUI stack
        pytest.skip(f"GUI stack unavailable: {exc}")

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        assert app.controller.status.value == "stopped"
        assert app.title() == "AuroraX"

        with caplog.at_level(logging.ERROR, logger="aurorax.ui.main_window"):
            try:
                raise RuntimeError("tk callback boom")
            except RuntimeError as exc:
                app.report_callback_exception(type(exc), exc, exc.__traceback__)
        assert "Unhandled exception in Tkinter callback" in caplog.text
        assert "tk callback boom" in caplog.text

        # A stale Tk focus path (closed file dialog) must not break focus tracking.
        def stale_focus():
            raise KeyError("__tk_filedialog")

        app.focus_get = stale_focus
        app._apply_focus_state()
        app._blur_stale_search()
    finally:
        app._on_close()
        gc.unfreeze()


def test_tkdnd_drop_target_registered(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        assert app._dnd_available is True
        assert app.bind("<<Drop:DND_Files>>")
        assert app.bind("<<Drop:DND_Text>>")
        assert app.bind("<<DragEnter>>")
        assert app.bind("<<DropLeave>>")
        args = (
            "copy", "copy", 1, "DND_Files", "DND_Files", "", "",
            "{/tmp/a.mp3} {/tmp/b.mp4}", "Drop", "DND_Files", "",
            "DND_Files", "Drop:DND_Files", "DND_Files", "DND_Files",
            app._w, 100, 100,
        )
        event, = app._substitute_dnd(*args)
        app._on_drop(event)
        assert [item.title for item in app.playlist_panel.list_view.items] == ["a", "b"]
    finally:
        app._on_close()
        gc.unfreeze()


def test_drop_m3u_playlist_and_append_or_replace_setting(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from types import SimpleNamespace

    from aurorax.core.models import MediaItem
    from aurorax.storage.m3u import parse_m3u_file
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        song1 = tmp_path / "one.mp3"
        song2 = tmp_path / "two.mp3"
        song1.write_bytes(b"")
        song2.write_bytes(b"")
        m3u = tmp_path / "My Playlist.m3u"
        m3u.write_text(
            "#EXTM3U\n"
            f"#EXTINF:-1,First Song\n{song1}\n"
            f"#EXTINF:-1,Second Song\n{song2}\n",
            encoding="utf-8",
        )
        playlist = app.playlist_panel
        playlist.add_items([MediaItem.from_uri("https://example.com/existing", "Existing")])

        def wait_for(predicate):
            for _ in range(300):
                app.tasks._poll()
                app.update_idletasks()
                if predicate():
                    return True
                time.sleep(0.005)
            return predicate()

        # Colons and spaces in file:// URIs are decoded before parsing the M3U.
        app._on_drop(SimpleNamespace(data=m3u.as_uri()))
        assert wait_for(lambda: len(playlist.list_view.items) == 3)
        assert [item.title for item in playlist.list_view.items] == [
            "Existing", "First Song", "Second Song",
        ]
        assert "Imported 2 entries." in playlist.status_label.cget("text")
        assert app.tabs.get() == "Playlist"

        # The Settings dialog exposes append (default) versus replace.
        dlg = dialogs.SettingsDialog(app, settings=app.settings)
        assert dlg._playlist_import_var.get() == "Append to playlist"
        dlg._playlist_import_var.set("Replace playlist")
        dlg._ok()
        assert dlg.result["playlist_import_mode"] == "replace"
        app._apply_settings_changes(dlg.result)
        assert app.settings.playlist_import_mode == "replace"

        # Importing through the Playlist panel also replaces the current list.
        playlist._on_imported(parse_m3u_file(m3u))
        assert [item.title for item in playlist.list_view.items] == [
            "First Song", "Second Song",
        ]
        assert "Replaced playlist with 2 entries." in playlist.status_label.cget("text")

        song3 = tmp_path / "three.mp3"
        song3.write_bytes(b"")
        other = tmp_path / "Other Playlist.m3u8"
        other.write_text(f"#EXTM3U\n#EXTINF:-1,Third Song\n{song3}\n", encoding="utf-8")
        app._on_drop(SimpleNamespace(data=f"{{{other}}}"))
        assert wait_for(lambda: len(playlist.list_view.items) == 1)
        assert [item.title for item in playlist.list_view.items] == ["Third Song"]
        assert "Replaced playlist with 1 entry." in playlist.status_label.cget("text")
    finally:
        app._on_close()
        gc.unfreeze()


def test_panels_restore_youtube_query_and_remove_one_recent(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.enable_ytdl = True
        app.controller.set_ytdl_enabled(True)
        app.settings.youtube_last_query = "restored query"
        youtube = app._ensure_panel("YouTube")
        assert youtube.search_entry.get() == "restored query"
        youtube._clear()
        assert app.settings.youtube_last_query == ""

        app.history.record_play(
            MediaItem.from_uri("https://example.com/a", "A"), now=1.0,
        )
        app.history.record_play(
            MediaItem.from_uri("https://example.com/b", "B"), now=2.0,
        )
        recent = app._ensure_panel("Recent")
        recent.refresh()
        assert [item.title for item in recent.list_view.items] == ["B", "A"]
        recent.list_view.reveal_index(0)
        recent._remove_selected()
        assert [item.title for item in recent.list_view.items] == ["A"]
        assert [item.title for item in app.history.recent()] == ["A"]
    finally:
        app._on_close()
        gc.unfreeze()


def test_add_from_catalogue_tabs_and_reorder_playlist(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        playlist = app.playlist_panel
        radio_item = MediaItem.from_uri("https://radio.example/live", "Radio One", kind=MediaKind.AUDIO)
        tv_item = MediaItem.from_uri("https://tv.example/live", "TV One", kind=MediaKind.VIDEO)
        yt_items = [
            MediaItem.from_uri("https://youtu.be/one", "YT One", kind=MediaKind.VIDEO),
            MediaItem.from_uri("https://youtu.be/two", "YT Two", kind=MediaKind.VIDEO),
        ]

        radio = app._ensure_panel("Radio")
        radio._search_seq += 1  # ignore any in-flight directory lookup
        radio.list_view.set_items([radio_item])
        radio.list_view.reveal_index(0)
        radio._add_selected()
        assert [i.title for i in playlist.list_view.items] == ["Radio One"]
        assert "Added to Playlist: Radio One" in radio.status_label.cget("text")

        tv = app._ensure_panel("TV")
        tv._search_seq += 1  # ignore the background playlist load
        tv.list_view.set_items([tv_item])
        tv.list_view.reveal_index(0)
        tv._add_selected()
        assert [i.title for i in playlist.list_view.items] == ["Radio One", "TV One"]

        youtube = app._ensure_panel("YouTube")
        youtube._search_seq += 1
        youtube.list_view.set_items(yt_items)
        youtube.list_view.reveal_index(1)
        youtube._add_selected()
        assert [i.title for i in playlist.list_view.items] == [
            "Radio One", "TV One", "YT Two",
        ]
        youtube._add_all()
        assert [i.title for i in playlist.list_view.items] == [
            "Radio One", "TV One", "YT Two", "YT One", "YT Two",
        ]

        # Move buttons / Alt+Up reorder the working playlist.
        lv = playlist.list_view
        lv.set_items([MediaItem.from_uri(f"/music/{n}.mp3", n) for n in "ABCD"])
        lv.reveal_index(0)
        playlist._move_selected(1)
        assert [i.title for i in lv.items] == ["B", "A", "C", "D"]
        assert lv.selected_index() == 1
        lv._reorder_selected(-1)
        assert [i.title for i in lv.items] == ["A", "B", "C", "D"]
        assert lv.selected_index() == 0
        assert "Moved" in playlist.status_label.cget("text")

        # Dragging row A below C moves it to position 3.
        lv.reveal_index(0)
        lv._on_drag_press(SimpleNamespace(x=120, y=22))
        lv._on_drag_motion(SimpleNamespace(x=120, y=120))
        assert lv._drag_active is True
        assert lv._drag_droprow == 3
        lv._on_drag_release(SimpleNamespace(x=120, y=120))
        assert [i.title for i in lv.items] == ["B", "C", "A", "D"]
        assert lv._drag_active is False
    finally:
        app._on_close()
        gc.unfreeze()


def test_playlist_download_all_button_downloads_youtube_items(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        playlist = app.playlist_panel
        button = playlist.btn_download_all
        assert button.cget("text") == "Download all"
        assert button.winfo_ismapped()
        assert (
            button.winfo_rootx() + button.winfo_width()
            <= playlist.winfo_rootx() + playlist.winfo_width()
        )

        downloaded_videos = []
        downloaded_playlists = []
        monkeypatch.setattr(
            app, "_download_items",
            lambda items: downloaded_videos.append(tuple(items)),
        )
        monkeypatch.setattr(
            app, "_download_playlists",
            lambda items: downloaded_playlists.append(tuple(items)),
        )

        local = MediaItem.from_uri("/music/song.mp3", "Local Song")
        stream = MediaItem.from_uri(
            "https://radio.example/live", "Radio Stream", kind=MediaKind.AUDIO,
        )
        video = MediaItem.from_uri(
            "https://www.youtube.com/watch?v=vid1", "YouTube Video",
            kind=MediaKind.VIDEO,
        )
        yt_playlist = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLone", "YouTube Playlist",
        )

        # Local files and non-YouTube streams are ignored with a clear status.
        playlist.list_view.set_items((local, stream))
        button.invoke()
        assert downloaded_videos == []
        assert downloaded_playlists == []
        assert "No YouTube videos or playlists" in playlist.status_label.cget("text")

        # Every YouTube video/playlist in the working Playlist is downloaded;
        # playlist links use the folder-per-playlist path and videos use the
        # normal video queue.
        playlist.list_view.set_items((local, video, stream, yt_playlist))
        button.invoke()
        assert downloaded_videos == [(video,)]
        assert downloaded_playlists == [(yt_playlist,)]
        assert playlist.status_label.cget("text") == (
            "Preparing downloads for 2 YouTube items…"
        )

        playlist.list_view.set_items((video,))
        button.invoke()
        assert downloaded_videos[-1] == (video,)
        assert downloaded_playlists[-1] == (yt_playlist,)
        assert playlist.status_label.cget("text") == (
            "Preparing downloads for 1 YouTube item…"
        )
    finally:
        app._on_close()
        gc.unfreeze()


def test_playlist_restore_guards_stale_resume_and_ignores_outside_current(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.storage.playlist_state import load_playlist, save_playlist
    from aurorax.ui.main_window import App

    playlist_path = tmp_path / "data" / "playlist.json"
    items = [
        MediaItem.from_uri(f"/music/{name}.mp3", name, kind=MediaKind.AUDIO)
        for name in "AB"
    ]
    assert save_playlist(
        playlist_path, items, current_uri=items[1].uri, position=42.0,
    )
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        playlist = app.playlist_panel
        assert app.controller.current.title == "B"
        assert app.controller._resume_uri == items[1].uri
        assert app.controller._resume_at == 42.0

        # Editing the Playlist while stopped keeps B's saved resume point.
        playlist.list_view.set_items([items[1], items[0]])
        state = load_playlist(playlist_path)
        assert [item.title for item in state.items] == ["B", "A"]
        assert state.current_uri == items[1].uri
        assert state.position == 42.0

        # A current item outside the working Playlist is not persisted.
        outside = MediaItem.from_uri(
            "https://example.com/outside", "Outside", kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([outside], start=0)
        playlist.list_view.set_items([items[0]])
        state = load_playlist(playlist_path)
        assert state.current_uri == ""
        assert state.position == 0.0
    finally:
        app._on_close()
        gc.unfreeze()

    # Saved state pointing at a URI no longer in the Playlist must not attach
    # its resume position to the first remaining item.
    assert save_playlist(
        playlist_path, items, current_uri="https://example.com/gone", position=99.0,
    )
    try:
        app2 = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        assert app2.controller.current.title == "A"
        assert app2.controller._resume_uri is None
        assert app2.controller._resume_at == 0.0
        app2._save_playlist_state()
        state = load_playlist(playlist_path)
        assert state.current_uri == items[0].uri
        assert state.position == 0.0
    finally:
        app2._on_close()
        gc.unfreeze()


def test_playlist_icons_and_download_all_spacing(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        playlist = app.playlist_panel
        icons = app._icons
        assert playlist.btn_download_all._image is icons["download"]
        assert playlist.btn_import._image is icons["import"]
        assert icons["download"] is not icons["import"]
        assert (
            icons["download"]._light_image.tobytes()
            != icons["import"]._light_image.tobytes()
        )
        assert app.nav._glyphs["Downloads"] == "download"
        for button, label in ((playlist.btn_up, "Up"), (playlist.btn_down, "Down")):
            assert button.cget("text") == label
            assert button.winfo_width() >= button.winfo_reqwidth()
        for button in playlist.btn_import.master.winfo_children():
            assert button.winfo_width() >= button.winfo_reqwidth()
        assert (
            playlist.btn_down.winfo_x() + playlist.btn_down.winfo_width()
            < playlist.btn_star.winfo_x()
        )
        # The transparent content wrapper is inset so it cannot paint over
        # the rounded corners and border of the right-side panel card.
        assert app.tabs._content.winfo_rootx() > app.tabs.winfo_rootx()
        assert app.tabs._content.winfo_rooty() > app.tabs.winfo_rooty()
        gap = playlist.btn_download_all.winfo_rootx() - (
            playlist.btn_star.winfo_rootx() + playlist.btn_star.winfo_width()
        )
        assert gap >= 8
        assert (
            playlist.btn_download_all.winfo_rootx()
            + playlist.btn_download_all.winfo_width()
            <= playlist.winfo_rootx() + playlist.winfo_width()
        )
    finally:
        app._on_close()
        gc.unfreeze()


def test_downloads_toolbar_favourite_button_is_not_clipped(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._select_section("Downloads")
        app.update_idletasks()
        app.update()
        panel = app.downloads_panel
        assert panel.btn_open.cget("text") == "Open Folder"
        assert panel.btn_remove.cget("text") == "Remove"
        assert panel.btn_clear.cget("text") == "Clear"
        buttons = (
            panel.btn_open, panel.btn_remove, panel.btn_clear, panel.btn_star,
        )
        for button in buttons:
            assert button.winfo_width() >= button.winfo_reqwidth()
            assert (
                button.winfo_rootx() + button.winfo_width()
                <= panel.winfo_rootx() + panel.winfo_width()
            )
        assert panel.btn_star.winfo_width() >= panel.btn_star.winfo_reqwidth()
        assert panel.btn_star.winfo_rootx() > panel.btn_clear.winfo_rootx()
    finally:
        app._on_close()
        gc.unfreeze()


def test_playlist_and_youtube_activity_persist_before_close(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services.ytdlp import YouTubeSearchResult
    from aurorax.storage.playlist_state import load_playlist
    from aurorax.storage.settings import SettingsStore
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    settings_path = tmp_path / "config" / "settings.json"
    try:
        app.settings.confirm_exit = False
        app.settings.confirm_clear_queue = False
        app.settings.enable_ytdl = True
        app.controller.set_ytdl_enabled(True)
        app.update_idletasks()
        app.update()

        playlist = app.playlist_panel
        playlist_path = app._playlist_state_path
        playlist.add_items([
            MediaItem.from_uri(f"/music/{name}.mp3", name, kind=MediaKind.AUDIO)
            for name in "ABC"
        ])
        assert [item.title for item in load_playlist(playlist_path).items] == [
            "A", "B", "C",
        ]

        playlist.list_view.reveal_index(0)
        playlist._move_selected(1)
        assert [item.title for item in load_playlist(playlist_path).items] == [
            "B", "A", "C",
        ]
        playlist._remove_selected()
        assert [item.title for item in load_playlist(playlist_path).items] == [
            "B", "C",
        ]

        # Clearing to an empty playlist and then adding more is also saved
        # immediately, without waiting for a clean window close.
        playlist._clear()
        assert load_playlist(playlist_path).items == ()
        playlist.add_items([
            MediaItem.from_uri("/music/d.mp3", "D", kind=MediaKind.AUDIO),
            MediaItem.from_uri("/music/e.mp3", "E", kind=MediaKind.AUDIO),
        ])
        assert [item.title for item in load_playlist(playlist_path).items] == [
            "D", "E",
        ]

        youtube = app._ensure_panel("YouTube")
        youtube._on_mode_change("Music")
        youtube._apply_limit(30)
        youtube._on_quality_change("480p")
        saved = SettingsStore(settings_path).load()
        assert saved.youtube_search_mode == "music"
        assert saved.youtube_limit == 30
        assert saved.youtube_quality == "480p"

        monkeypatch.setattr(
            "aurorax.ui.panels.youtube_panel.search_youtube",
            lambda query, mode="videos", limit=20: YouTubeSearchResult(
                query=query, items=(),
            ),
        )
        youtube.search_entry.insert(0, "first query")
        youtube._search()
        youtube._search_seq += 1  # ignore the mocked search result
        assert SettingsStore(settings_path).load().youtube_last_query == "first query"

        youtube._clear()
        assert SettingsStore(settings_path).load().youtube_last_query == ""

        youtube.search_entry.insert(0, "fresh query")
        youtube._search()
        youtube._search_seq += 1
        assert SettingsStore(settings_path).load().youtube_last_query == "fresh query"
    finally:
        app._on_close()
        gc.unfreeze()

    # A fresh app instance restores the newest persisted Playlist and query.
    try:
        app2 = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        assert [item.title for item in app2.playlist_panel.list_view.items] == [
            "D", "E",
        ]
        app2.update_idletasks()
        youtube2 = app2._ensure_panel("YouTube")
        assert youtube2.search_entry.get() == "fresh query"
        assert app2.settings.youtube_search_mode == "music"
        assert app2.settings.youtube_limit == 30
        assert app2.settings.youtube_quality == "480p"
        assert youtube2._mode == "music"
        assert youtube2._limit == 30
        assert youtube2._quality == "480p"
    finally:
        app2._on_close()
        gc.unfreeze()


def test_multi_select_add_star_and_delete(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        playlist = app.playlist_panel
        radio_items = [
            MediaItem.from_uri(f"https://radio.example/{i}", f"Radio {i}", kind=MediaKind.AUDIO)
            for i in (1, 2, 3)
        ]

        # Ctrl+click / Shift+click build a multi-selection in the shared list.
        radio = app._ensure_panel("Radio")
        radio._search_seq += 1
        lv = radio.list_view
        lv.set_items(radio_items)
        lv.reveal_index(0)
        lv._on_click(SimpleNamespace(x=120, y=54, state=0x0004))  # Ctrl+click row 1
        assert lv.selected_items() == (radio_items[0], radio_items[1])
        lv._on_click(SimpleNamespace(x=120, y=98, state=0x0001))  # Shift+click row 2
        assert lv.selected_items() == tuple(radio_items[1:])
        lv._on_click(SimpleNamespace(x=120, y=98, state=0x0004))  # Ctrl+click toggles off
        assert lv.selected_items() == (radio_items[1],)
        lv._select_all()  # Ctrl+A
        assert lv.selected_items() == tuple(radio_items)

        radio._add_selected()
        assert [i.title for i in playlist.list_view.items] == ["Radio 1", "Radio 2", "Radio 3"]
        assert "Added 3 items to Playlist." in radio.status_label.cget("text")
        radio._star_selected()
        assert set(app.history.favorite_uris()) >= {i.uri for i in radio_items}
        assert "Starred 3 items." in radio.status_label.cget("text")

        # Multi-add from TV and YouTube tabs.
        tv = app._ensure_panel("TV")
        tv._search_seq += 1
        tv_items = [
            MediaItem.from_uri(f"https://tv.example/{i}", f"TV {i}", kind=MediaKind.VIDEO)
            for i in (1, 2, 3)
        ]
        tv.list_view.set_items(tv_items)
        tv.list_view.set_selected_indices([0, 2])
        tv._add_selected()
        assert [i.title for i in playlist.list_view.items][-2:] == ["TV 1", "TV 3"]
        tv._star_selected()
        assert tv_items[0].uri in app.history.favorite_uris()
        assert tv_items[1].uri not in app.history.favorite_uris()

        youtube = app._ensure_panel("YouTube")
        youtube._search_seq += 1
        yt_items = [
            MediaItem.from_uri(f"https://youtu.be/{i}", f"YT {i}", kind=MediaKind.VIDEO)
            for i in (1, 2, 3)
        ]
        youtube.list_view.set_items(yt_items)
        youtube.list_view.set_selected_indices([1, 2])
        youtube._add_selected()
        assert [i.title for i in playlist.list_view.items][-2:] == ["YT 2", "YT 3"]
        youtube._star_selected()
        assert yt_items[1].uri in app.history.favorite_uris()

        # Multi-delete in the Playlist, Recent and Favorites tabs.
        pl_items = list(playlist.list_view.items)
        playlist.list_view.set_selected_indices([0, 2])
        playlist._remove_selected()
        assert [i.title for i in playlist.list_view.items] == [
            item.title for index, item in enumerate(pl_items) if index not in (0, 2)
        ]

        for index, item in enumerate(radio_items):
            app.history.record_play(item, now=10.0 + index)
        recent = app._ensure_panel("Recent")
        recent.refresh()
        recent_uris = [item.uri for item in recent.list_view.items]
        recent.list_view.set_selected_indices([0, 1])
        recent._remove_selected()
        assert [item.uri for item in recent.list_view.items] == recent_uris[2:]

        favorites = app._ensure_panel("Favorites")
        favorites.refresh()
        starred = [item for item in favorites.list_view.items if item.uri in app.history.favorite_uris()]
        fav_indices = [
            index for index, item in enumerate(favorites.list_view.items)
            if item.uri in {radio_items[0].uri, radio_items[1].uri}
        ]
        favorites.list_view.set_selected_indices(fav_indices)
        favorites._remove_selected()
        remaining = set(app.history.favorite_uris())
        assert radio_items[0].uri not in remaining
        assert radio_items[1].uri not in remaining
        assert radio_items[2].uri in remaining
        assert len(starred) >= 4
    finally:
        app._on_close()
        gc.unfreeze()


def test_recent_panel_shows_resume_badge_and_can_reset(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        item = MediaItem.from_uri(
            "https://youtu.be/mfOFfE5viNU", "Episode 1", kind=MediaKind.VIDEO,
        )
        app.history.record_play(item, now=1.0)
        app.history.update_position(item.uri, 295.0, 1420.0)
        app._select_section("Recent")
        recent = app.recent_panel
        recent.refresh()
        app.update_idletasks()
        app.update()
        recent.list_view._paint()
        badge_texts = [
            recent.list_view.canvas.itemcget(i, "text")
            for i in recent.list_view.canvas.find_all()
            if recent.list_view.canvas.type(i) == "text"
        ]
        assert "04:55 / 23:40" in badge_texts

        recent.list_view.reveal_index(0)
        recent._reset_position((item,))
        assert app.history.resume_info(item.uri) is None
        recent.list_view._paint()
        badge_texts = [
            recent.list_view.canvas.itemcget(i, "text")
            for i in recent.list_view.canvas.find_all()
            if recent.list_view.canvas.type(i) == "text"
        ]
        assert "04:55 / 23:40" not in badge_texts
    finally:
        app._on_close()
        gc.unfreeze()


def test_favorites_reorder_buttons_drag_and_persistence(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        items = [
            MediaItem.from_uri(f"https://example.com/{n}", n, kind=MediaKind.AUDIO)
            for n in "ABCD"
        ]
        for item in items:
            app.history.set_favorite(item, True)
        favorites = app._ensure_panel("Favorites")
        favorites.refresh()
        lv = favorites.list_view
        assert [i.title for i in lv.items] == ["D", "C", "B", "A"]  # added DESC

        lv.reveal_index(0)
        favorites._move_selected(1)
        assert [i.title for i in lv.items] == ["C", "D", "B", "A"]
        assert [i.title for i in app.history.favorites()] == ["C", "D", "B", "A"]

        lv.reveal_index(0)
        lv._on_drag_press(SimpleNamespace(x=120, y=22, state=0))
        lv._on_drag_motion(SimpleNamespace(x=120, y=120))
        assert lv._drag_active is True
        lv._on_drag_release(SimpleNamespace(x=120, y=120))
        assert [i.title for i in lv.items] == ["D", "B", "C", "A"]
        favorites.refresh()
        assert [i.title for i in favorites.list_view.items] == ["D", "B", "C", "A"]
    finally:
        app._on_close()
        gc.unfreeze()


def test_downloads_reorder_buttons_drag_reset_and_persistence(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.storage.download_order import DownloadOrderStore
    from aurorax.ui.main_window import App

    folder = tmp_path / "downloads"
    folder.mkdir()
    for index, name in enumerate("ABCD"):
        path = folder / f"{name}.mp4"
        path.write_bytes(b"video")
        os.utime(path, (1000 + index, 1000 + index))
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._select_section("Downloads")
        app.update_idletasks()
        app.update()
        downloads = app.downloads_panel
        lv = downloads.list_view
        assert [item.title for item in lv.items] == ["D", "C", "B", "A"]
        for button in (
            downloads.btn_up, downloads.btn_down, downloads.btn_reset_order,
            downloads.sort_button,
        ):
            assert button.winfo_ismapped()
            assert button.winfo_width() >= button.winfo_reqwidth()
            assert (
                button.winfo_rootx() + button.winfo_width()
                <= downloads.winfo_rootx() + downloads.winfo_width()
            )
        assert downloads.sort_button.cget("text") == "Sort: Custom ▾"

        lv.reveal_index(0)
        downloads.btn_down.invoke()
        assert [item.title for item in lv.items] == ["C", "D", "B", "A"]
        downloads.btn_up.invoke()
        assert [item.title for item in lv.items] == ["D", "C", "B", "A"]
        downloads.btn_down.invoke()
        assert [item.title for item in lv.items] == ["C", "D", "B", "A"]

        lv.reveal_index(0)
        lv._on_drag_press(SimpleNamespace(x=120, y=22, state=0))
        lv._on_drag_motion(SimpleNamespace(x=120, y=120))
        assert lv._drag_active is True
        lv._on_drag_release(SimpleNamespace(x=120, y=120))
        assert [item.title for item in lv.items] == ["D", "B", "C", "A"]

        downloads.refresh()
        assert [item.title for item in lv.items] == ["D", "B", "C", "A"]
        order_path = tmp_path / "data" / "download_order.json"
        assert DownloadOrderStore(order_path).order_for(folder) == (
            "D.mp4", "B.mp4", "C.mp4", "A.mp4",
        )

        # A newly downloaded file appears at the top while the custom order below survives.
        extra = folder / "E.mp4"
        extra.write_bytes(b"video")
        os.utime(extra, (2000, 2000))
        downloads.refresh()
        assert [item.title for item in lv.items] == ["E", "D", "B", "C", "A"]

        downloads.btn_reset_order.invoke()
        assert [item.title for item in lv.items] == ["E", "D", "C", "B", "A"]
        assert DownloadOrderStore(order_path).order_for(folder) == ()

        downloads._on_sort_change("name")
        assert [item.title for item in lv.items] == ["A", "B", "C", "D", "E"]
        assert downloads.sort_button.cget("text") == "Sort: Name A–Z ▾"
        app.update_idletasks()
        assert downloads.sort_button.winfo_width() >= downloads.sort_button.winfo_reqwidth()
        assert app.settings.download_sort == "name"
        from aurorax.storage.settings import SettingsStore

        settings_path = tmp_path / "config" / "settings.json"
        assert settings_path.is_file()
        assert SettingsStore(settings_path).load().download_sort == "name"

        downloads._on_sort_change("name_desc")
        assert [item.title for item in lv.items] == ["E", "D", "C", "B", "A"]
        downloads._on_sort_change("oldest")
        assert [item.title for item in lv.items] == ["A", "B", "C", "D", "E"]

        # Moving a row while sorted switches back to and saves a custom order.
        lv.reveal_index(0)
        downloads.btn_down.invoke()
        assert [item.title for item in lv.items] == ["B", "A", "C", "D", "E"]
        assert downloads.sort_button.cget("text") == "Sort: Custom ▾"
        assert app.settings.download_sort == "custom"
        assert SettingsStore(settings_path).load().download_sort == "custom"
        assert DownloadOrderStore(order_path).order_for(folder) == (
            "B.mp4", "A.mp4", "C.mp4", "D.mp4", "E.mp4",
        )
        downloads.refresh()
        assert [item.title for item in lv.items] == ["B", "A", "C", "D", "E"]
    finally:
        app._on_close()
        gc.unfreeze()


def test_batch_shortcuts_context_menu_drop_queue_and_watch_later(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app.settings.confirm_exit = False  # no modal dialog on close during the test
        items = [
            MediaItem.from_uri(f"https://example.com/{n}", n, kind=MediaKind.AUDIO)
            for n in "ABCD"
        ]
        lv = app.playlist_panel.list_view
        lv.set_items(items)
        lv.set_selected_indices([0, 1])
        lv._on_star_key()
        assert {item.title for item in app.history.favorites()} == {"A", "B"}
        radio = app._ensure_panel("Radio")
        radio._search_seq += 1
        radio.list_view.set_items(items)
        radio.list_view.set_selected_indices([0, 1])
        radio.list_view._on_add_key()
        assert len(app.playlist_panel.list_view.items) == 6
        lv.set_items(items)
        lv.set_selected_indices([0, 1])
        lv._reorder_selected_block(1)
        assert [item.title for item in lv.items] == ["C", "A", "B", "D"]
        lv.set_selected_indices([0, 1])
        lv._on_delete_key()
        assert [item.title for item in lv.items] == ["B", "D"]

        # Right-click menu offers batch actions and invokes them.
        lv.set_items(items)
        lv.set_selected_indices([0, 1])
        import customtkinter as ctk

        from aurorax.ui.popup_menu import PopupMenu

        captured = []
        monkeypatch.setattr(PopupMenu, "show_at", lambda menu, _x, _y: captured.append(menu))
        lv._on_right_click(SimpleNamespace(x=120, y=22, x_root=10, y_root=10))
        menu = captured[-1]

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        buttons = list(buttons_in(menu))
        labels = [button.cget("text") for button in buttons]
        assert "Add 2 to Playlist" in labels
        assert "Star 2 items" in labels
        assert "Save for Later" in labels
        assert "Remove 2 items" in labels
        assert "Play" not in labels
        next(b for b in buttons if b.cget("text") == "Save for Later").invoke()
        assert {i.uri for i in app.history.saved_playlists()} == {items[0].uri, items[1].uri}

        # Watch Later tab shows saved links and can remove selected ones.
        watch_later = app._ensure_panel("Watch Later")
        watch_later.refresh()
        assert {i.title for i in watch_later.list_view.items} == {"A", "B"}
        watch_later.list_view.reveal_index(0)
        watch_later._remove_selected()
        assert [i.title for i in watch_later.list_view.items] == ["A"]

        # Dropping files / stream URLs appends to the playlist.
        before = len(app.playlist_panel.list_view.items)
        app._on_drop(SimpleNamespace(data="{/music/song.mp3} https://radio.example/live"))
        assert len(app.playlist_panel.list_view.items) == before + 2
        assert app.tabs.get() == "Playlist"

        # Up Next queue view: jump, move, remove.
        app.controller.play_items(items, start=0)
        app._open_queue()
        dialog = app._queue_dialog
        dialog.update_idletasks()
        assert [i.title for i in dialog.list_view.items] == [i.title for i in items]
        dialog.list_view.reveal_index(0)
        dialog._move_selected(1)
        assert [i.title for i in app.controller.queue.items] == ["B", "A", "C", "D"]
        dialog.list_view.reveal_index(0)
        dialog._remove_selected()
        assert [i.title for i in app.controller.queue.items] == ["A", "C", "D"]
        dialog._play_selected(1)
        assert app.controller.current.title == "C"
        dialog.destroy()

        # Radio sort, speed and normalization controls.
        radio = app._ensure_panel("Radio")
        radio._search_seq += 1
        radio._on_sort_change("Bitrate")
        assert app.settings.radio_sort == "bitrate"
        app.control_bar._cycle_speed()
        assert app.settings.playback_speed == 1.25
        app.controller.set_audio_normalize(True)
        assert app.settings.audio_normalize is True
    finally:
        app._on_close()
        gc.unfreeze()


def test_playlist_restores_on_restart_and_favorites_m3u_roundtrip(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from tkinter import filedialog

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        items = [
            MediaItem.from_uri(f"https://example.com/{n}", n, kind=MediaKind.AUDIO)
            for n in "XYZ"
        ]
        app.playlist_panel.list_view.set_items(items)
        app.controller.queue.load(items, start=1)
        for item in items:
            app.history.set_favorite(item, True)
        export_path = tmp_path / "favourites.m3u"
        from aurorax.ui import dialogs
        monkeypatch.setattr(dialogs, "show_info", lambda *_a, **_kw: None)
        monkeypatch.setattr(
            filedialog, "asksaveasfilename", lambda **_kw: str(export_path),
        )
        favorites = app._ensure_panel("Favorites")
        favorites._export_m3u()
        assert export_path.is_file()
        app.history.clear_favorites()
        monkeypatch.setattr(
            filedialog, "askopenfilename", lambda **_kw: str(export_path),
        )
        import time
        favorites._import_m3u()
        for _ in range(30):
            time.sleep(0.02)
            app.tasks._poll()
            if app.history.favorites():
                break
        assert {i.title for i in app.history.favorites()} == {"X", "Y", "Z"}
        app._save_playlist_state()
    finally:
        app._on_close()
        gc.unfreeze()

    # A fresh app instance in the same AURORAX_HOME restores the playlist.
    app2 = App(headless=True)
    try:
        assert [i.title for i in app2.playlist_panel.list_view.items] == ["X", "Y", "Z"]
        assert app2.controller.current.title == "Y"
    finally:
        app2._on_close()
        gc.unfreeze()


def test_youtube_searches_currently_playing_track(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        youtube = app._ensure_panel("YouTube")
        calls = []
        monkeypatch.setattr(
            youtube, "_search", lambda: calls.append(youtube.search_entry.get())
        )

        # Radio stream with live ICY metadata: the music button fills the
        # query with the current song and starts the search.
        radio = MediaItem.from_uri(
            "https://radio.example/live", "Radio One", kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([radio])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._stream_title = "Annalisa - Ragazza"
        youtube.btn_current_track.invoke()
        assert youtube.search_entry.get() == "Annalisa - Ragazza"
        assert calls == ["Annalisa - Ragazza"]

        # A local audio file falls back to its title when no live tag exists.
        app.controller._stream_title = ""
        local = MediaItem.from_uri(
            "/music/Local Song.flac", "Local Song", kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([local])
        app.controller._audio_only = True
        youtube._search_current_track()
        assert youtube.search_entry.get() == "Local Song"
        assert calls[-1] == "Local Song"

        # A TV music channel with live song metadata (e.g. RTL 102.5) can be
        # searched too, even though the item itself is a video stream.
        tv_music = MediaItem.from_uri(
            "https://tv.example/rtl.m3u8", "RTL 102.5 Bst(1080p)",
            kind=MediaKind.VIDEO,
        )
        app.controller.queue.load([tv_music])
        app.controller._audio_only = False
        app.controller._stream_title = "Annalisa - Ragazza"
        youtube._search_current_track()
        assert youtube.search_entry.get() == "Annalisa - Ragazza"
        assert calls[-1] == "Annalisa - Ragazza"

        # A plain video/TV channel without live metadata is not searched by
        # its channel name and gives a clear status instead.
        video = MediaItem.from_uri(
            "https://tv.example/live", "TV One", kind=MediaKind.VIDEO,
        )
        app.controller.queue.load([video])
        app.controller._audio_only = False
        app.controller._stream_title = ""
        calls.clear()
        youtube._search_current_track()
        assert calls == []
        assert youtube.search_entry.get() == "Annalisa - Ragazza"
        assert "No song information" in youtube.status_label.cget("text")

        app.controller._status = PlaybackStatus.STOPPED
        youtube._search_current_track()
        assert calls == []
        assert "Nothing is playing" in youtube.status_label.cget("text")
    finally:
        app._on_close()
        gc.unfreeze()


def test_downloads_rename_from_context_menu_and_f2(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    import customtkinter as ctk

    from aurorax.core.models import MediaItem
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App
    from aurorax.ui.popup_menu import PopupMenu

    folder = tmp_path / "downloads"
    folder.mkdir()
    old = folder / "Clip [abc12345678].mp4"
    old.write_bytes(b"video")
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        old_item = MediaItem.from_path(old)
        app.history.record_play(old_item, now=1.0)
        app.history.set_favorite(old_item, True)
        app.history.update_position(old_item.uri, 30.0, 120.0)

        downloads = app._ensure_panel("Downloads")
        downloads.refresh()
        assert [item.title for item in downloads.list_view.items] == [
            "Clip [abc12345678]",
        ]
        downloads.list_view.reveal_index(0)

        captured = []
        monkeypatch.setattr(
            PopupMenu, "show_at", lambda menu, _x, _y: captured.append(menu)
        )
        downloads.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20)
        )

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        rename_button = next(
            b for b in buttons_in(captured[-1]) if b.cget("text") == "Rename"
        )
        seen = {}

        def fake_show(dialog):
            seen["initial"] = dialog.entry.get()
            return "Summer Holiday"

        monkeypatch.setattr(dialogs.TextEntryDialog, "show", fake_show)
        rename_button.invoke()
        app.update_idletasks()
        app.update()

        assert seen["initial"] == "Clip [abc12345678]"
        renamed_path = folder / "Summer Holiday.mp4"
        assert renamed_path.is_file()
        assert not old.exists()
        assert [item.title for item in downloads.list_view.items] == ["Summer Holiday"]
        assert [item.uri for item in downloads.list_view.selected_items()] == [
            str(renamed_path),
        ]
        assert app.history.favorite_uris() == {str(renamed_path)}
        assert [item.title for item in app.history.recent(only_existing=False)] == [
            "Summer Holiday",
        ]
        assert app.history.resume_info(str(renamed_path)) == (30.0, 120.0)
        assert app.history.position_for(str(old)) == 0.0

        # F2 repeats the action; a conflicting filename is rejected with a
        # themed error dialog and leaves both files untouched.
        taken = folder / "Taken.mp4"
        taken.write_bytes(b"other")
        errors = []
        monkeypatch.setattr(
            dialogs, "show_error", lambda *args, **_kw: errors.append(args)
        )
        monkeypatch.setattr(dialogs.TextEntryDialog, "show", lambda _self: "Taken")
        assert downloads.list_view._on_rename_key() == "break"
        assert errors and "already exists" in errors[-1][2]
        assert renamed_path.is_file() and taken.is_file()
        assert [item.uri for item in downloads.list_view.selected_items()] == [
            str(renamed_path),
        ]
    finally:
        app._on_close()
        gc.unfreeze()


def test_close_preserves_downloads_and_startup_resumes_queue(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import threading
    import time
    from pathlib import Path

    from aurorax.core.models import MediaItem
    from aurorax.services.downloads import (
        DownloadCancelled,
        DownloadInterrupted,
        incomplete_dir,
    )
    from aurorax.storage.download_queue import load_download_queue
    from aurorax.ui.main_window import App

    folder = tmp_path / "downloads"
    folder.mkdir()
    completed = folder / "Done.mp4"
    completed.write_bytes(b"complete")
    renamed_like_temp = folder / "holiday.temp.mp4"
    renamed_like_temp.write_bytes(b"complete")
    stale_partial = folder / "Stale.mp4.part"
    stale_partial.write_bytes(b"partial")
    stale_fragment = folder / "Old [abc12345678].mp4.part-Frag2"
    stale_fragment.write_bytes(b"partial")
    stale_incomplete = folder / ".incomplete"
    stale_incomplete.mkdir()
    stale_incomplete_file = stale_incomplete / "Old [abc12345678].mp4.part"
    stale_incomplete_file.write_bytes(b"partial")
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )

    should_block = threading.Event()
    should_block.set()
    started = threading.Event()
    finished = threading.Event()
    calls = []
    lock = threading.Lock()

    def fake_download(
        url, target, quality, *, kind="video", on_progress=None, control=None,
    ):
        target_path = Path(target)
        partial = incomplete_dir(target_path) / "Active.mp4.part"
        with lock:
            calls.append({
                "url": url, "folder": str(target_path), "quality": quality,
                "kind": kind, "partial": partial.is_file(),
            })
        if should_block.is_set():
            incomplete_dir(target_path).mkdir(parents=True, exist_ok=True)
            partial.write_bytes(b"partial")
            started.set()
            try:
                while not (
                    control is not None and (control.cancelled or control.interrupted)
                ):
                    time.sleep(0.005)
                if control.interrupted:
                    raise DownloadInterrupted("Download interrupted.")
                raise DownloadCancelled("Download cancelled.")
            finally:
                finished.set()
        if partial.exists():
            partial.unlink()
        if on_progress:
            on_progress(100.0)
        saved = target_path / f"resumed-{len(calls)}.mp4"
        saved.write_bytes(b"video")
        return saved

    monkeypatch.setattr("aurorax.ui.main_window.fetch_thumbnail", lambda _u: None)
    monkeypatch.setattr("aurorax.ui.main_window.download_youtube", fake_download)
    active_uri = "https://youtu.be/active12345"
    queued_uri = "https://youtu.be/queued12345"
    queue_path = tmp_path / "data" / "download_queue.json"

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        # Startup cleanup removed leftovers from an earlier interrupted run
        # (including .incomplete when no saved queue needs it), without
        # touching completed media or renamed files.
        assert not stale_partial.exists()
        assert not stale_fragment.exists()
        assert not stale_incomplete.exists()
        assert completed.is_file() and renamed_like_temp.is_file()

        app._queue_download(
            MediaItem.from_uri(active_uri, "Active"),
            folder, "720p", "video", 1, 2,
        )
        app._queue_download(
            MediaItem.from_uri(queued_uri, "Queued"),
            folder, "720p", "video", 2, 2,
        )
        for _ in range(100):
            if started.is_set():
                break
            time.sleep(0.01)
            app.tasks._poll()
        assert started.is_set()
        assert app._download_active is not None
        assert len(app._download_queue) == 1
        assert (folder / ".incomplete" / "Active.mp4.part").is_file()
        active_control = app._download_jobs[app._download_active]["control"]

        app._on_close()

        assert active_control.interrupted is True
        assert active_control.cancelled is False
        assert not app._download_jobs
        assert not app._download_queue
        assert app._download_active is None
        assert (folder / ".incomplete" / "Active.mp4.part").is_file()
        assert completed.is_file() and renamed_like_temp.is_file()
        assert finished.wait(3.0)
        saved = load_download_queue(queue_path)
        assert [entry.url for entry in saved] == [active_uri, queued_uri]
        assert [entry.active for entry in saved] == [True, False]
        assert saved[0].folder == str(folder)
        assert saved[0].quality == "720p" and saved[0].kind == "video"
        assert (saved[0].index, saved[0].total) == (1, 2)
    finally:
        if not getattr(app, "_closing", False):
            for job in list(app._download_jobs.values()):
                control = job.get("control")
                if control is not None:
                    control.cancel()
            app._on_close()
        gc.unfreeze()

    # A fresh app in the same AURORAX_HOME resumes the interrupted video with
    # its preserved partial file, then continues the rest of the queue.
    should_block.clear()
    app2 = App(headless=True)
    try:
        app2.update_idletasks()
        for _ in range(400):
            app2.tasks._poll()
            app2.update_idletasks()
            if len(calls) >= 3 and not app2._download_jobs:
                break
            time.sleep(0.01)
        assert [call["url"] for call in calls] == [active_uri, active_uri, queued_uri]
        assert [call["partial"] for call in calls] == [False, True, False]
        assert calls[1]["quality"] == "720p" and calls[1]["kind"] == "video"
        assert calls[1]["folder"] == str(folder)
        assert not app2._download_jobs
        assert not app2._download_queue
        assert app2._download_active is None
        assert load_download_queue(queue_path) == ()
    finally:
        app2._on_close()
        gc.unfreeze()


def test_download_from_context_menu_and_downloads_panel(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    import customtkinter as ctk

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App
    from aurorax.ui.popup_menu import PopupMenu

    folder = tmp_path / "downloads"
    folder.mkdir()
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        assert app.settings.download_quality_mode == "ask"

        yt = MediaItem.from_uri(
            "https://youtu.be/abc12345678", "Downloaded Episode",
            kind=MediaKind.VIDEO,
        )
        app.history.record_play(yt, now=1.0)
        app._select_section("Recent")
        recent = app.recent_panel
        recent.refresh()
        recent.list_view.reveal_index(0)

        # Right-click menu on a YouTube item in Recent offers Download.
        captured = []
        monkeypatch.setattr(PopupMenu, "show_at", lambda menu, _x, _y: captured.append(menu))
        recent.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20)
        )

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        buttons = list(buttons_in(captured[-1]))
        download_button = next(
            b for b in buttons if b.cget("text") == "Download video"
        )

        # Ask-each-time options dialog (mocked), then a fake successful download.
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail", lambda _uri: None
        )
        monkeypatch.setattr(
            dialogs.DownloadOptionsDialog, "show",
            lambda _self: {"quality": "480p", "kind": "audio_only"},
        )
        qualities = []
        saved = folder / "Downloaded Episode [abc12345678].m4a"
        saved.write_bytes(b"audio")

        def fake_download(
            url, target, quality, *, kind="video", on_progress=None, control=None,
        ):
            qualities.append((url, str(target), quality, kind))
            if on_progress:
                on_progress(100.0)
            return saved

        monkeypatch.setattr("aurorax.ui.main_window.download_youtube", fake_download)
        download_button.invoke()

        import time
        for _ in range(40):
            time.sleep(0.02)
            app.tasks._poll()
            if qualities:
                break
        assert qualities == [(yt.uri, str(folder), "480p", "audio_only")]
        app.update_idletasks()
        app.update()

        downloads = app._ensure_panel("Downloads")
        downloads.refresh()
        assert [item.title for item in downloads.list_view.items] == [
            "Downloaded Episode [abc12345678]"
        ]
        assert (
            downloads.list_view.items[0].logo
            == "https://i.ytimg.com/vi/abc12345678/maxresdefault.jpg"
        )
        assert not app._download_jobs  # progress row cleared on completion

        # Remove asks for confirmation first, then deletes the file from disk.
        monkeypatch.setattr(dialogs, "ask_yes_no", lambda *_a, **_kw: False)
        downloads.list_view.reveal_index(0)
        downloads._remove_selected()
        assert saved.is_file()
        monkeypatch.setattr(dialogs, "ask_yes_no", lambda *_a, **_kw: True)
        downloads._remove_selected()
        assert not saved.exists()
        assert list(downloads.list_view.items) == []
    finally:
        app._on_close()
        gc.unfreeze()


def test_multiple_downloads_run_one_at_a_time(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import threading
    import time

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    folder = tmp_path / "downloads"
    folder.mkdir()
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise

    lock = threading.Lock()
    first_started = threading.Event()
    release_first = threading.Event()
    started: list[str] = []
    active = 0
    max_active = 0

    def fake_download(
        url, target, quality, *, kind="video", on_progress=None, control=None,
    ):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
            started.append(url)
            number = len(started)
        try:
            if number == 1:
                first_started.set()
                if not release_first.wait(5):
                    raise RuntimeError("first download was never released")
            if on_progress:
                on_progress(50.0)
            saved = folder / f"video{number}.mp4"
            saved.write_bytes(b"video")
            return saved
        finally:
            with lock:
                active -= 1

    try:
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail", lambda _uri: None
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.download_youtube", fake_download
        )
        monkeypatch.setattr(
            dialogs.DownloadOptionsDialog, "show",
            lambda _self: {"quality": "720p", "kind": "video"},
        )
        app.update_idletasks()
        app.update()
        videos = tuple(
            MediaItem.from_uri(
                f"https://youtu.be/abc1234567{n}", f"Episode {n}",
                kind=MediaKind.VIDEO,
            )
            for n in range(3)
        )
        app._download_items(videos)

        for _ in range(100):
            if first_started.is_set():
                break
            time.sleep(0.01)
            app.tasks._poll()
        assert first_started.is_set()
        # Only the first video has started; the other two wait in the queue.
        assert started == [videos[0].uri]
        assert list(app._download_jobs) == [app._download_active]
        assert len(app._download_queue) == 2
        app._select_section("Downloads")
        app.update_idletasks()
        app.update()
        progress = app.downloads_panel._progress_rows[app._download_active]
        detail = progress["detail"].cget("text")
        assert "Starting…" in detail
        assert "1 of 3" in detail and "2 queued" in detail

        release_first.set()
        for _ in range(200):
            time.sleep(0.01)
            app.tasks._poll()
            if len(started) == 3 and not app._download_jobs:
                break
        assert started == [video.uri for video in videos]
        assert max_active == 1
        assert not app._download_jobs
        assert not app._download_queue
        assert app._download_active is None
        # The finished progress rows are gone once the queue drains.
        app.update_idletasks()
        app.update()
        assert not app.downloads_panel._progress_rows
        assert not app.downloads_panel.progress_frame.winfo_ismapped()
    finally:
        release_first.set()
        app._on_close()
        gc.unfreeze()


def test_playlist_downloads_are_grouped_into_playlist_folders(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from pathlib import Path

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services.ytdlp import YouTubeResult
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    folder = tmp_path / "downloads"
    folder.mkdir()
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        monkeypatch.setattr(
            dialogs.DownloadOptionsDialog, "show",
            lambda _self: {"quality": "480p", "kind": "video"},
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail", lambda _uri: None,
        )
        playlist_a = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLa", "AC/DC: Live?",
            group="Group A · 2 videos",
        )
        playlist_b = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLb", "Chill Mix",
            group="Group B · 1 video",
        )
        playlist_c = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLc", "Chill Mix",
            group="Group C · 1 video",
        )
        videos_a = (
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=aaaa1111111", "A One",
                kind=MediaKind.VIDEO,
            ),
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=aaaa2222222", "A Two",
                kind=MediaKind.VIDEO,
            ),
        )
        videos_b = (
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=bbbb1111111", "B One",
                kind=MediaKind.VIDEO,
            ),
        )
        videos_c = (
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=cccc1111111", "C One",
                kind=MediaKind.VIDEO,
            ),
        )
        all_videos = (*videos_a, *videos_b, *videos_c)
        files = {
            video.uri: f"{video.title} [{video.uri.rsplit('=', 1)[-1]}].mp4"
            for video in all_videos
        }
        results = {
            playlist_a.uri: YouTubeResult(title="AC/DC: Live?", items=videos_a),
            playlist_b.uri: YouTubeResult(title="", items=videos_b),
            playlist_c.uri: YouTubeResult(title="YouTube", items=videos_c),
        }
        monkeypatch.setattr(
            "aurorax.ui.main_window.expand_youtube",
            lambda uri: results[uri],
        )
        calls = []

        def fake_download(
            url, target, quality, *, kind="video", on_progress=None, control=None,
        ):
            target_dir = Path(target)
            target_dir.mkdir(parents=True, exist_ok=True)
            calls.append((url, target_dir, quality, kind))
            saved = target_dir / files[url]
            saved.write_bytes(b"video")
            if on_progress:
                on_progress(100.0)
            return saved

        monkeypatch.setattr(
            "aurorax.ui.main_window.download_youtube", fake_download,
        )
        app._download_playlists((playlist_a, playlist_b, playlist_c))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.tasks._poll()
            app.update_idletasks()
            if len(calls) == 4 and not app._download_jobs and not app._download_queue:
                break
            time.sleep(0.005)
        assert len(calls) == 4
        assert not app._download_jobs and not app._download_queue
        assert [path.name for _url, path, _quality, _kind in calls] == [
            "AC_DC_ Live", "AC_DC_ Live", "Chill Mix", "Chill Mix (2)",
        ]
        assert all(
            quality == "480p" and kind == "video"
            for _url, _path, quality, kind in calls
        )
        assert [url for url, *_ in calls] == [video.uri for video in all_videos]
        expected_dirs = (
            folder / "AC_DC_ Live",
            folder / "AC_DC_ Live",
            folder / "Chill Mix",
            folder / "Chill Mix (2)",
        )
        for (url, _target, _quality, _kind), expected in zip(
            calls, expected_dirs, strict=True
        ):
            assert (expected / files[url]).is_file()

        # The Downloads tab lists playlist files with their folder as group.
        app._select_section("Downloads")
        downloads = app.downloads_panel
        downloads.refresh()
        assert {item.title: item.group for item in downloads.list_view.items} == {
            "A One [aaaa1111111]": "AC_DC_ Live",
            "A Two [aaaa2222222]": "AC_DC_ Live",
            "B One [bbbb1111111]": "Chill Mix",
            "C One [cccc1111111]": "Chill Mix (2)",
        }

        # Downloading the same playlist again reuses its existing folder.
        calls.clear()
        app._download_playlists((playlist_b,))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.tasks._poll()
            app.update_idletasks()
            if calls and not app._download_jobs and not app._download_queue:
                break
            time.sleep(0.005)
        assert len(calls) == 1
        assert calls[0][1] == folder / "Chill Mix"
        assert not (folder / "Chill Mix (3)").exists()
    finally:
        app._on_close()
        gc.unfreeze()


def test_pause_and_cancel_active_download(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import threading
    import time

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services.downloads import DownloadCancelled
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    folder = tmp_path / "downloads"
    folder.mkdir()
    monkeypatch.setattr(
        "aurorax.storage.settings.Settings.effective_download_dir",
        property(lambda _self: folder),
    )
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise

    lock = threading.Lock()
    first_started = threading.Event()
    controls = []
    started: list[str] = []

    def fake_download(
        url, target, quality, *, kind="video", on_progress=None, control=None,
    ):
        with lock:
            controls.append(control)
            started.append(url)
            number = len(started)
        if number == 1:
            first_started.set()
            while not control.cancelled:
                time.sleep(0.005)
            raise DownloadCancelled("Download cancelled.")
        saved = folder / f"video{number}.mp4"
        saved.write_bytes(b"video")
        return saved

    errors = []
    try:
        monkeypatch.setattr("aurorax.ui.main_window.fetch_thumbnail", lambda _u: None)
        monkeypatch.setattr("aurorax.ui.main_window.download_youtube", fake_download)
        monkeypatch.setattr(
            dialogs.DownloadOptionsDialog, "show",
            lambda _self: {"quality": "720p", "kind": "video"},
        )
        monkeypatch.setattr(
            dialogs, "show_error", lambda *args, **kwargs: errors.append(args)
        )
        app.update_idletasks()
        app.update()
        videos = tuple(
            MediaItem.from_uri(
                f"https://youtu.be/cancel1234{n}", f"Episode {n}",
                kind=MediaKind.VIDEO,
            )
            for n in range(2)
        )
        app._download_items(videos)
        for _ in range(100):
            if first_started.is_set():
                break
            time.sleep(0.01)
            app.tasks._poll()
        assert first_started.is_set()
        app._select_section("Downloads")
        app.update_idletasks()
        app.update()
        job_id = app._download_active
        row = app.downloads_panel._progress_rows[job_id]
        assert row["pause_btn"] is not None
        assert row["cancel_btn"] is not None

        row["pause_btn"].invoke()
        app.update_idletasks()
        app.update()
        assert controls[0].paused is True
        assert app._download_jobs[job_id]["paused"] is True
        assert row["detail"].cget("text").startswith("Paused")

        row["pause_btn"].invoke()
        app.update_idletasks()
        app.update()
        assert controls[0].paused is False
        assert app._download_jobs[job_id]["paused"] is False

        row["cancel_btn"].invoke()
        assert controls[0].cancelled is True
        assert app._download_jobs[job_id]["cancelling"] is True
        app.update_idletasks()
        app.update()

        for _ in range(200):
            time.sleep(0.01)
            app.tasks._poll()
            if len(started) == 2 and not app._download_jobs:
                break
        assert started == [videos[0].uri, videos[1].uri]
        assert len(controls) == 2
        assert controls[0] is not controls[1]
        assert not errors  # cancelling is not reported as an error dialog
        app.update_idletasks()
        app.update()
        assert not app.downloads_panel._progress_rows
        assert not app._download_jobs
        assert app._download_active is None
    finally:
        with lock:
            for control in controls:
                if control is not None:
                    control.cancel()
        app._on_close()
        gc.unfreeze()


def test_download_progress_row_and_list_full_name_tooltip(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from types import SimpleNamespace

    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._select_section("Downloads")
        downloads = app.downloads_panel
        app._download_jobs["1:https://youtu.be/abc"] = {
            "title": "A Very Long Download Title That Would Otherwise Be Truncated",
            "percent": 42.0,
            "thumbnail": None,
        }
        downloads.update_progress(app._download_jobs)
        app.update_idletasks()
        app.update()
        assert downloads.progress_frame.winfo_ismapped()
        assert len(downloads._progress_rows) == 1
        app._download_jobs.pop("1:https://youtu.be/abc")
        downloads.update_progress(app._download_jobs)
        assert not downloads.progress_frame.winfo_ismapped()

        # Full-name tooltip appears on hover over a truncated row.
        long_title = "A Very Long Channel Or Video Title That Definitely Does Not Fit"
        item = __import__("aurorax.core.models", fromlist=["MediaItem"]).MediaItem.from_uri(
            "https://example.com/long", long_title, group="Some Very Long Group Name",
        )
        lv = downloads.list_view
        lv.set_items([item])
        app.update_idletasks()
        app.update()
        lv._schedule_tooltip(SimpleNamespace(x=120, y=22, x_root=200, y_root=200))
        assert lv._tip_after is not None
        lv._tip_item = item.uri  # simulate the hover timer firing
        lv._show_tooltip(item, 200, 200)
        assert lv._tip_window is not None
        label_texts = [
            child.cget("text")
            for child in lv._tip_window.winfo_children()[0].winfo_children()
        ]
        assert long_title in label_texts[0]
        assert "Some Very Long Group Name" in label_texts[0]
        lv._hide_tooltip()
        assert lv._tip_window is None
    finally:
        app._on_close()
        gc.unfreeze()


def test_mini_close_confirmation_centers_on_screen(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import customtkinter as ctk

    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    root = ctk.CTk()
    try:
        mini = ctk.CTkToplevel(root)
        mini.geometry("340x230+1000+72")
        mini.update_idletasks()
        dlg = dialogs.MessageDialog(
            mini, "Quit?", "Something is playing. Quit anyway?",
            kind="question", choices=[("Cancel", "no"), ("Confirm", "yes")],
        )
        dialogs._centre(dlg, mini)
        dlg.update_idletasks()
        assert dlg.winfo_width() > mini.winfo_width()
        centre_x = dlg.winfo_rootx() + dlg.winfo_width() // 2
        assert abs(centre_x - root.winfo_screenwidth() // 2) < 30
        dlg.destroy()
        mini.destroy()
    finally:
        root.destroy()

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._toggle_mini_mode()
        app.update_idletasks()
        assert app._mini_mode is True
        # The mini bar has no redundant close button; the window's own X is used.
        def button_texts(widget):
            for child in widget.winfo_children():
                yield getattr(child, "_text", "")
                yield from button_texts(child)

        assert "✕" not in list(button_texts(app._mini_bar))
        app._exit_mini_mode()
    finally:
        app._on_close()
        gc.unfreeze()


def test_mini_mode_and_queue_dialog_close_button(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app.geometry("1000x600+220+120")
        app.update_idletasks()
        app.update()
        before = app.geometry()
        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._mini_mode is True
        # Entering mini mode centres the mini window on the screen.
        expected_x = app.winfo_vrootx() + max(0, (app.winfo_vrootwidth() - 340) // 2)
        expected_y = app.winfo_vrooty() + max(0, (app.winfo_vrootheight() - 230) // 2)
        assert (app.winfo_rootx(), app.winfo_rooty()) == (expected_x, expected_y)
        assert not app.header.winfo_ismapped()
        assert not app.nav.winfo_ismapped()
        assert not app.control_bar.winfo_ismapped()
        assert app._mini_bar.winfo_ismapped()
        assert app.winfo_width() == 340 and app.winfo_height() == 230
        mini_buttons = [
            child
            for child in app._mini_bar.winfo_children()[0].winfo_children()
            if hasattr(child, "_text")
        ]
        assert len(mini_buttons) == 6
        assert mini_buttons[0] is app._mini_btn_mute  # left of Previous
        assert mini_buttons[4] is app._mini_btn_audio_only
        muted_before = app.controller.muted
        mini_buttons[0].invoke()
        assert app.controller.muted is not muted_before
        assert app._mini_btn_mute._image is app._icons[
            "volume_off" if app.controller.muted else "volume_on"
        ]
        mini_buttons[0].invoke()  # restore
        assert app.controller.muted is muted_before
        # The transport is docked inside the mini window (part of its layout).
        assert app._mini_bar.winfo_rootx() >= app.winfo_rootx()
        assert (
            app._mini_bar.winfo_rooty() + app._mini_bar.winfo_height()
            <= app.winfo_rooty() + app.winfo_height()
        )
        assert not hasattr(app, "_mini_window")

        app.geometry("+300+200")
        app.update_idletasks()
        app.update()
        assert app._mini_bar.winfo_rootx() >= app.winfo_rootx()
        assert (
            app._mini_bar.winfo_rooty() + app._mini_bar.winfo_height()
            <= app.winfo_rooty() + app.winfo_height()
        )

        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._mini_mode is False
        assert app.header.winfo_ismapped()
        assert not app._mini_bar.winfo_ismapped()
        assert app.geometry() == before

        app._open_queue()
        dialog = app._queue_dialog
        dialog.update_idletasks()
        toolbar = dialog.winfo_children()[0]
        texts = [getattr(child, "_text", "") for child in toolbar.winfo_children()]
        assert "✕" not in texts
        dialog.destroy()
    finally:
        app._on_close()
        gc.unfreeze()


def test_fullscreen_cursor_hides_with_controls(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._toggle_player_fullscreen()
        app.update_idletasks()
        view = app.video_view
        assert view._overlay_visible is True
        assert view.surface.cget("cursor") == ""

        view._hide_overlay()
        for _ in range(20):
            if view._fade_after is None:
                break
            view.after_cancel(view._fade_after)
            view._fade_after = None
            view._fade_step()
        assert view._overlay_visible is False
        assert view.surface.cget("cursor") == "none"
        assert app.cget("cursor") == "none"

        view._on_mouse_motion()
        assert view._overlay_visible is True
        assert view.surface.cget("cursor") == ""
        assert app.cget("cursor") == ""
        app._exit_player_fullscreen()
        assert app.cget("cursor") == ""
    finally:
        app._on_close()
        gc.unfreeze()


def test_fullscreen_overlay_layout(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._toggle_player_fullscreen()
        app.update_idletasks()
        overlay = app.video_view._overlay
        assert overlay is not None
        assert overlay._show_now is True
        # Overlay keeps the now-playing row + favourite button, and places the
        # timeline and transport together in the centre frame.
        timeline = overlay.elapsed_label.master
        transport = overlay.btn_play.master
        assert timeline.master is transport.master
        assert timeline.master is not overlay
        assert timeline.grid_info()["column"] == 0 and timeline.grid_info()["row"] == 0
        assert transport.grid_info()["column"] == 0 and transport.grid_info()["row"] == 1
        columns = {
            int(child.grid_info()["column"])
            for child in overlay.winfo_children()
            if child.winfo_manager() == "grid" and child not in (timeline, transport)
        }
        assert {0, 1, 2} <= columns
        assert overlay.winfo_reqheight() < 150
    finally:
        app._on_close()
        gc.unfreeze()


def test_player_surface_rounding_and_fullscreen_mini_reset(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui import video_view as video_view_module
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        view = app.video_view
        view._apply_surface_clip()
        assert int(view.cget("corner_radius")) == 14
        assert int(view.cget("border_width")) == 1
        fallback_inset = view._fallback_inset(14, 1)
        assert fallback_inset == 5
        normal_inset = (
            fallback_inset if view._clip_shape_supported is False else 1
        )
        assert view.surface.winfo_x() == normal_inset
        assert view.surface.winfo_y() == normal_inset
        assert view.surface.winfo_width() == view.winfo_width() - 2 * normal_inset
        assert view.surface.winfo_height() == view.winfo_height() - 2 * normal_inset

        app._toggle_player_fullscreen()
        app.update_idletasks()
        app.update()
        view._apply_surface_clip()
        assert int(view.cget("corner_radius")) == 0
        assert view.surface.winfo_x() == 0
        assert view.surface.winfo_y() == 0
        assert view.surface.winfo_width() == view.winfo_width()
        assert view.surface.winfo_height() == view.winfo_height()

        app._exit_player_fullscreen()
        app.update_idletasks()
        app.update()
        view._apply_surface_clip()
        assert int(view.cget("corner_radius")) == 14
        assert view.surface.winfo_x() == normal_inset

        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        view._apply_surface_clip()
        assert int(view.cget("corner_radius")) == 0
        assert view.surface.winfo_x() == 0
        assert view.surface.winfo_width() == view.winfo_width()

        app._exit_mini_mode()
        app.update_idletasks()
        app.update()
        view._apply_surface_clip()
        assert int(view.cget("corner_radius")) == 14
        assert view.surface.winfo_x() == normal_inset

        # If platform shaping fails/unsupported, keep a safe square inset.
        with monkeypatch.context() as patch:
            patch.setattr(
                video_view_module, "apply_rounded_shape",
                lambda *_args, **_kwargs: False,
            )
            view._clip_shape_supported = None
            view._clip_signature = None
            view._apply_surface_clip()
            assert view._clip_shape_supported is False
            assert view.surface.winfo_x() == fallback_inset
            assert view.surface.winfo_y() == fallback_inset
    finally:
        app._on_close()
        gc.unfreeze()


def test_stream_title_header_crisp_list_rows_and_real_app_icon(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        # The header brand uses the real bundled app icon, not a generic glyph.
        expected_icon = str(app.logos.app_icon(32))
        assert str(app.brand_logo.cget("image")) == expected_icon
        # The header logo label matches the 40 px artwork size instead of
        # clipping the right/bottom edge of the image.
        assert int(app.header_logo.cget("width")) == 40
        assert int(app.header_logo.cget("height")) == 40
        assert str(app.header_logo.cget("image")) == str(app.logos.app_icon(40))

        # List highlights are crisp rectangles (no smooth/rounded polygons).
        list_view = app.playlist_panel.list_view
        items = [
            MediaItem(uri="/music/one.mp3", title="One", kind=MediaKind.AUDIO),
            MediaItem(uri="/music/two.mp3", title="Two", kind=MediaKind.AUDIO),
        ]
        list_view.set_items(items)
        list_view.set_current(0)
        list_view._hover = 1
        app.update_idletasks()
        app.update()
        list_view._paint()
        row_ids = list_view.canvas.find_withtag("row")
        assert row_ids
        assert {list_view.canvas.type(item) for item in row_ids} == {"rectangle"}
        assert "polygon" not in {
            list_view.canvas.type(item) for item in list_view.canvas.find_all()
        }

        # A stream's reported song/programme title is promoted in the header
        # and in the TV/Radio on-air strip; the strip keeps the channel name
        # and kind as secondary details.
        assert app.controller._now_playing is app.now_playing
        import customtkinter as ctk

        from aurorax.core.models import PlaybackStatus
        from aurorax.ui.now_playing import NowPlayingBar

        radio = MediaItem.from_uri(
            "https://radio.example/live", "Radio One", kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([radio])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._notify()
        holder = ctk.CTkFrame(app)
        bar = NowPlayingBar(holder, app.controller, list_view, app.logos, kind_label="Radio")
        bar.items_changed([radio])
        assert bar._title.full_text == "Radio One"
        assert "Radio" in bar._details.full_text

        app.controller._stream_title = "Annalisa - Ragazza"
        app.controller._notify()
        bar.sync()
        assert app.header_title.full_text == "Annalisa - Ragazza"
        assert "Radio One" in app.header_subtitle.full_text
        assert bar._title.full_text == "Annalisa - Ragazza"
        assert "Radio One" in bar._details.full_text
        assert "Radio" in bar._details.full_text

        app.controller._stream_title = ""
        app.controller._notify()
        bar.sync()
        assert app.header_title.full_text == "Radio One"
        assert bar._title.full_text == "Radio One"
        assert bar._details.full_text == "Radio"
        holder.destroy()
        app.controller._status = PlaybackStatus.STOPPED
    finally:
        app._on_close()
        gc.unfreeze()


def test_saved_light_theme_live_switch_and_settings_dialog(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.storage.settings import SettingsStore
    from aurorax.ui import dialogs, theme
    from aurorax.ui.main_window import App

    store = SettingsStore(tmp_path / "config" / "settings.json")
    store.settings.theme_mode = "light"
    assert store.save() is True
    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        light = theme.LIGHT_PALETTE
        dark = theme.DARK_PALETTE
        assert theme.current_mode() == "light"
        assert theme.current_resolved() == "light"
        assert app._fg_color == light["BG"]
        assert app.header._fg_color == light["SURFACE"]
        list_view = app.playlist_panel.list_view
        assert list_view.canvas.cget("bg") == light["ODD_ROW"]

        old_star = app._icons["star_active"]
        # Built while light: live re-theming must update its primary text/icon
        # to the dark ACCENT_FG (which is distinct from dark SURFACE).
        youtube = app._ensure_panel("YouTube")
        assert youtube.btn_search._text_color == light["ACCENT_FG"]
        dlg = dialogs.SettingsDialog(app, settings=app.settings)
        assert dlg._theme_var.get() == "Light"
        dlg._theme_var.set("Dark")
        dlg._ok()
        changes = dlg.result
        assert changes["theme_mode"] == "dark"
        app._apply_settings_changes(changes)
        assert app._settings_store.save() is True
        app.update()

        assert app.settings.theme_mode == "dark"
        assert theme.current_mode() == "dark"
        assert theme.current_resolved() == "dark"
        assert app._fg_color == dark["BG"]
        assert app.header._fg_color == dark["SURFACE"]
        assert app.header_logo.cget("bg") == dark["SURFACE"]
        assert list_view.canvas.cget("bg") == dark["ODD_ROW"]
        assert youtube.btn_search._text_color == dark["ACCENT_FG"]
        assert youtube.btn_search._fg_color == dark["ACCENT"]
        assert app._icons["star_active"] is not old_star
        assert app.control_bar.btn_play._image is app._icons["play_dark"]
        assert SettingsStore(tmp_path / "config" / "settings.json").load().theme_mode == "dark"

        # A panel constructed lazily after the switch starts in the new palette.
        folder = app._ensure_panel("Folder")
        assert folder is not None
        assert folder.list_view.canvas.cget("bg") == dark["ODD_ROW"]

        # Only System mode keeps a polling timer alive, and a detected desktop
        # change re-themes the open window live.
        app.settings.theme_mode = "system"
        app._schedule_theme_poll()
        assert app._theme_poll_id is not None

        real_resolve = theme.resolve_theme
        monkeypatch.setattr(
            theme, "resolve_theme",
            lambda mode: "light" if mode == "system" else real_resolve(mode),
        )
        app._check_system_theme()
        app.update()
        assert theme.current_resolved() == "light"
        assert app._fg_color == light["BG"]
        assert list_view.canvas.cget("bg") == light["ODD_ROW"]
        assert app._theme_poll_id is not None

        app.settings.theme_mode = "dark"
        app._schedule_theme_poll()
        assert app._theme_poll_id is None
    finally:
        app._on_close()
        gc.unfreeze()
        theme.apply_theme("dark")


def test_youtube_playlists_drilldown_saved_and_context_actions(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from types import SimpleNamespace

    import customtkinter as ctk

    from aurorax.core.models import MediaItem
    from aurorax.services.ytdlp import (
        YouTubePlaylist,
        YouTubePlaylistSearchResult,
        YouTubeResult,
    )
    from aurorax.ui.main_window import App
    from aurorax.ui.popup_menu import PopupMenu

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.enable_ytdl = True
        app.controller.set_ytdl_enabled(True)
        app.settings.youtube_search_mode = "playlists"
        app.settings.youtube_limit = 5
        youtube = app._ensure_panel("YouTube")
        app._select_section("YouTube")
        app.update_idletasks()
        app.update()
        assert youtube._mode == "playlists"
        assert youtube.mode_switch.get() == "Playlists"
        assert youtube.btn_save_playlist.winfo_ismapped()
        assert youtube.btn_saved.winfo_ismapped()
        # Idea A toolbar: Play all + Add all + Add selected + Star + Download
        # share one row; Results stepper + Select all + Watch Later + Copy +
        # Refresh share the next; playlist buttons stay on their own row.
        assert youtube.btn_add.master is youtube.btn_play_all.master
        assert youtube.btn_add_one.master is youtube.btn_play_all.master
        assert youtube.btn_star.master is youtube.btn_play_all.master
        assert youtube.btn_download.master is youtube.btn_play_all.master
        assert youtube.btn_select_all.master is youtube.limit_entry.master
        assert youtube.btn_watch_later.master is youtube.limit_entry.master
        assert youtube.btn_copy.master is youtube.limit_entry.master
        assert youtube.btn_refresh.master is youtube.limit_entry.master
        assert youtube.btn_save_playlist.master is youtube.playlist_row
        assert youtube.btn_saved.master is youtube.playlist_row
        assert youtube.btn_play_all.winfo_rooty() == youtube.btn_add.winfo_rooty()
        assert youtube.btn_add.winfo_rootx() > youtube.btn_play_all.winfo_rootx()
        assert youtube.btn_add_one.winfo_rootx() > youtube.btn_add.winfo_rootx()
        assert youtube.btn_star.winfo_rootx() > youtube.btn_add_one.winfo_rootx()
        assert youtube.btn_download.winfo_rootx() > youtube.btn_star.winfo_rootx()
        assert youtube.limit_entry.winfo_rooty() == youtube.btn_copy.winfo_rooty()
        assert youtube.btn_select_all.winfo_rooty() == youtube.btn_copy.winfo_rooty()
        assert youtube.btn_watch_later.winfo_rooty() == youtube.btn_copy.winfo_rooty()
        assert (
            youtube.btn_select_all.winfo_rootx()
            >= youtube.btn_limit_plus.winfo_rootx() + youtube.btn_limit_plus.winfo_width()
        )
        assert youtube.btn_watch_later.winfo_rootx() > youtube.btn_select_all.winfo_rootx()
        assert youtube.btn_copy.winfo_rootx() > youtube.btn_watch_later.winfo_rootx()
        assert youtube.btn_refresh.winfo_rootx() > youtube.btn_copy.winfo_rootx()
        assert (
            youtube.btn_download.winfo_rootx() + youtube.btn_download.winfo_width()
            <= youtube.winfo_rootx() + youtube.winfo_width()
        )
        assert (
            youtube.btn_select_all.winfo_rootx() + youtube.btn_select_all.winfo_width()
            <= youtube.btn_watch_later.winfo_rootx()
        )
        for button in (
            youtube.btn_select_all, youtube.btn_watch_later,
            youtube.btn_copy, youtube.btn_refresh,
        ):
            assert button.winfo_width() >= button.winfo_reqwidth()
        assert (
            youtube.btn_refresh.winfo_rootx() + youtube.btn_refresh.winfo_width()
            <= youtube.winfo_rootx() + youtube.winfo_width()
        )

        def wait_for(predicate):
            for _ in range(300):
                app.tasks._poll()
                app.update_idletasks()
                if predicate():
                    return True
                time.sleep(0.005)
            return predicate()

        first = YouTubePlaylist(
            uri="https://www.youtube.com/playlist?list=PLone",
            title="Morning Lo-Fi", channel="Soul Lo Fi", video_count=54,
        )
        second = YouTubePlaylist(
            uri="https://www.youtube.com/playlist?list=PLtwo",
            title="Jazz Covers", channel="Jazz Channel", video_count=12,
        )
        search_calls = []

        def fake_search(query, limit=20):
            search_calls.append((query, limit))
            return YouTubePlaylistSearchResult(
                query=query, playlists=(first, second),
            )

        monkeypatch.setattr(
            "aurorax.ui.panels.youtube_panel.search_youtube_playlists",
            fake_search,
        )
        youtube.search_entry.insert(0, "lofi")
        youtube._search()
        assert wait_for(lambda: len(youtube.list_view.items) == 2)
        assert search_calls == [("lofi", 5)]
        assert [item.title for item in youtube.list_view.items] == [
            "Morning Lo-Fi", "Jazz Covers",
        ]
        assert youtube.list_view.items[0].group == "Soul Lo Fi · 54 videos"
        assert youtube.list_view._header_group.cget("text") == "CHANNEL / VIDEOS"
        assert app.settings.youtube_last_query == "lofi"

        videos = (
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=vid1", "Playlist Video One",
            ),
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=vid2", "Playlist Video Two",
            ),
        )
        expand_calls = []

        def fake_expand(uri):
            expand_calls.append(uri)
            return YouTubeResult(title="Morning Lo-Fi", items=videos)

        monkeypatch.setattr(
            "aurorax.ui.panels.youtube_panel.expand_youtube", fake_expand,
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.expand_youtube", fake_expand,
        )

        # Context menu on a playlist row: Copy link and Download all.
        menus = []
        monkeypatch.setattr(
            PopupMenu, "show_at", lambda menu, _x, _y: menus.append(menu),
        )

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        # Select all picks every result for batch Download/Watch Later.
        youtube.btn_select_all.invoke()
        assert [item.uri for item in youtube.list_view.selected_items()] == [
            first.uri, second.uri,
        ]
        assert "Selected all 2 results." in youtube.status_label.cget("text")

        # Toolbar buttons work on the selection: Watch Later toggles and
        # Download routes playlists to the playlist downloader.
        youtube.list_view.reveal_index(0)
        youtube.btn_watch_later.invoke()
        assert app.history.is_playlist_saved(first.uri) is True
        assert "Saved 1 item to Watch Later" in youtube.status_label.cget("text")
        youtube.btn_watch_later.invoke()
        assert app.history.is_playlist_saved(first.uri) is False
        assert "Removed 1 item from Watch Later" in youtube.status_label.cget("text")

        original_download_playlists = youtube._on_download_playlists
        original_download_videos = youtube._on_download
        downloaded_playlists = []
        downloaded_videos = []
        youtube._on_download_playlists = lambda items: downloaded_playlists.append(tuple(items))
        youtube._on_download = lambda items: downloaded_videos.append(tuple(items))
        try:
            youtube.list_view.reveal_index(0)
            youtube.btn_download.invoke()
            assert downloaded_playlists == [(youtube.list_view.items[0],)]
            assert downloaded_videos == []
        finally:
            youtube._on_download_playlists = original_download_playlists
            youtube._on_download = original_download_videos

        youtube.list_view.reveal_index(0)
        youtube._toggle_saved_playlist()
        assert app.history.is_playlist_saved(first.uri) is True
        assert youtube.btn_save_playlist.cget("text") == "Saved"

        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20)
        )
        labels = [b.cget("text") for b in buttons_in(menus[-1])]
        assert "Download all" in labels
        assert "Copy link" in labels
        next(
            b for b in buttons_in(menus[-1]) if b.cget("text") == "Copy link"
        ).invoke()
        assert app.clipboard_get() == first.uri

        downloaded = []
        monkeypatch.setattr(
            app, "_download_items", lambda items: downloaded.append(tuple(items)),
        )
        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20)
        )
        next(
            b for b in buttons_in(menus[-1]) if b.cget("text") == "Download all"
        ).invoke()
        assert wait_for(lambda: downloaded == [videos])
        assert expand_calls == [first.uri]

        # Add all expands the selected playlist into the working Playlist.
        youtube._add_all()
        playlist_panel = app._ensure_panel("Playlist")
        assert wait_for(
            lambda: [i.title for i in playlist_panel.list_view.items] == [
                "Playlist Video One", "Playlist Video Two",
            ]
        )

        # Play all opens the playlist and starts its videos from the top.
        played = []
        monkeypatch.setattr(
            app.controller, "play_items", lambda items, start=0: played.append(
                (tuple(items), start)
            ),
        )
        youtube.list_view.reveal_index(0)
        youtube._play_all()
        assert wait_for(
            lambda: youtube._view == "playlist"
            and len(youtube.list_view.items) == 2
        )
        assert played == [(videos, 0)]
        assert youtube.btn_back.winfo_ismapped()
        assert "Morning Lo-Fi" in youtube.crumb_label.full_text
        assert "Soul Lo Fi" in youtube.crumb_label.full_text
        assert [i.title for i in youtube.list_view.items] == [
            "Playlist Video One", "Playlist Video Two",
        ]

        # Downloading selected videos inside a playlist calls the video action.
        downloaded_playlists.clear()
        downloaded_videos.clear()
        youtube._on_download_playlists = lambda items: downloaded_playlists.append(tuple(items))
        youtube._on_download = lambda items: downloaded_videos.append(tuple(items))
        youtube.list_view.reveal_index(1)
        youtube.btn_download.invoke()
        assert downloaded_videos == [(videos[1],)]
        assert downloaded_playlists == []

        youtube._back_to_playlists()
        app.update_idletasks()
        assert youtube._view == "results"
        assert [i.title for i in youtube.list_view.items] == [
            "Morning Lo-Fi", "Jazz Covers",
        ]
        assert not youtube.btn_back.winfo_ismapped()
        assert not youtube.back_row.winfo_ismapped()

        # Saved playlists view persists entries and opens them; back returns here.
        youtube._show_saved_playlists()
        app.update_idletasks()
        assert youtube._view == "saved"
        assert [i.title for i in youtube.list_view.items] == ["Morning Lo-Fi"]
        youtube.list_view.reveal_index(0)
        youtube._play_from(0)
        assert wait_for(
            lambda: youtube._view == "playlist"
            and len(youtube.list_view.items) == 2
        )
        youtube._back_to_playlists()
        app.update_idletasks()
        assert youtube._view == "saved"
        assert [i.title for i in youtube.list_view.items] == ["Morning Lo-Fi"]
        youtube.list_view.reveal_index(0)
        youtube._toggle_saved_playlist()
        app.update_idletasks()
        assert app.history.is_playlist_saved(first.uri) is False
        assert youtube.list_view.items == ()
    finally:
        app._on_close()
        gc.unfreeze()


def test_watch_later_opens_youtube_playlist_and_plays_selected_video(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time

    from aurorax.core.models import MediaItem
    from aurorax.services.ytdlp import YouTubeResult, YtDlpError
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.enable_ytdl = True
        app.controller.set_ytdl_enabled(True)
        playlist = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLwatch",
            "Watch Playlist", logo="https://i.ytimg.com/vi/thumb/mqdefault.jpg",
            group="Soul Lo Fi · 2 videos",
        )
        app.history.set_playlist_saved(playlist)
        watch = app._ensure_panel("Watch Later")
        app._select_section("Watch Later")
        app.update_idletasks()
        app.update()
        watch.refresh()
        assert [item.uri for item in watch.list_view.items] == [playlist.uri]
        assert not watch.status_label.winfo_ismapped()
        toolbar = watch.btn_remove.master
        toolbar_bottom = toolbar.winfo_rooty() + toolbar.winfo_height()
        search_top = watch.list_view.search_entry.winfo_rooty()
        assert 0 <= search_top - toolbar_bottom <= 14

        def wait_for(predicate):
            for _ in range(300):
                app.tasks._poll()
                app.update_idletasks()
                if predicate():
                    return True
                time.sleep(0.005)
            return predicate()

        videos = (
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=watch1", "Playlist Video One",
            ),
            MediaItem.from_uri(
                "https://www.youtube.com/watch?v=watch2", "Playlist Video Two",
            ),
        )
        expand_calls = []

        def fake_expand(uri):
            expand_calls.append(uri)
            return YouTubeResult(title="Watch Playlist", items=videos)

        monkeypatch.setattr(
            "aurorax.ui.panels.watch_later_panel.expand_youtube", fake_expand,
        )

        # A search filter on the saved list must not hide the playlist's videos.
        if watch.list_view.search_entry is not None:
            watch.list_view.search_entry.insert(0, "watch playlist")
            watch.list_view._rebuild_rows()

        watch.list_view.reveal_index(0)
        watch._play_from(0)
        assert wait_for(
            lambda: watch._view == "playlist" and len(watch.list_view.items) == 2
        )
        assert expand_calls == [playlist.uri]
        assert watch._current_playlist.title == "Watch Playlist"
        assert watch.btn_back.winfo_ismapped()
        assert watch.back_row.winfo_ismapped()
        if watch.list_view.search_entry is not None:
            assert watch.list_view.search_entry.get() == ""
        assert [item.title for item in watch.list_view.items] == [
            "Playlist Video One", "Playlist Video Two",
        ]
        assert "Watch Playlist" in watch.crumb_label.full_text
        assert "Soul Lo Fi" in watch.crumb_label.full_text
        assert watch.btn_remove.cget("state") == "disabled"
        assert watch.btn_clear.cget("state") == "disabled"

        played = []
        monkeypatch.setattr(
            app.controller, "play_items",
            lambda items, start=0: played.append((tuple(items), start)),
        )
        watch.list_view.reveal_index(1)
        watch._play_from(1)
        assert played == [(videos, 1)]
        assert expand_calls == [playlist.uri]

        watch._back_to_saved()
        app.update_idletasks()
        assert watch._view == "saved"
        assert [item.uri for item in watch.list_view.items] == [playlist.uri]
        assert not watch.btn_back.winfo_ismapped()
        assert watch.btn_remove.cget("state") == "normal"
        assert watch.btn_clear.cget("state") == "normal"

        # A failed expansion restores the saved list and reports the error.
        errors = []
        monkeypatch.setattr(
            dialogs, "show_error",
            lambda _parent, title, message: errors.append((title, message)),
        )

        def fail_expand(_uri):
            raise YtDlpError("That YouTube playlist is empty or unavailable.")

        monkeypatch.setattr(
            "aurorax.ui.panels.watch_later_panel.expand_youtube", fail_expand,
        )
        watch.list_view.reveal_index(0)
        watch._play_from(0)
        assert wait_for(lambda: bool(errors))
        assert errors == [(
            "YouTube Playlist", "That YouTube playlist is empty or unavailable.",
        )]
        assert watch._view == "saved"
        assert [item.uri for item in watch.list_view.items] == [playlist.uri]
        assert not watch.btn_back.winfo_ismapped()

        # Ordinary saved links still play directly without playlist expansion.
        ordinary = MediaItem.from_uri("https://example.com/live", "Saved Stream")
        app.history.set_playlist_saved(ordinary)
        watch.refresh()
        saved_items = watch.list_view.items
        ordinary_index = next(
            index for index, item in enumerate(saved_items) if item.uri == ordinary.uri
        )
        watch.list_view.reveal_index(ordinary_index)
        watch._play_from(ordinary_index)
        assert watch._view == "saved"
        assert played[-1] == (saved_items, ordinary_index)
    finally:
        app._on_close()
        gc.unfreeze()


def test_youtube_remember_query_setting_clears_and_skips_saving(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.services.ytdlp import YouTubeSearchResult
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.youtube_remember_query = True
        app.settings.youtube_last_query = "remembered query"
        youtube = app._ensure_panel("YouTube")
        assert youtube.search_entry.get() == "remembered query"

        dlg = dialogs.SettingsDialog(app, settings=app.settings)
        assert dlg._yt_remember_var.get() is True
        dlg._yt_remember_var.set(False)
        dlg._ok()
        changes = dlg.result
        assert changes["youtube_remember_query"] is False
        app._apply_settings_changes(changes)
        assert app.settings.youtube_remember_query is False
        assert app.settings.youtube_last_query == ""

        app.settings.enable_ytdl = True
        app.controller.set_ytdl_enabled(True)
        monkeypatch.setattr(
            "aurorax.ui.panels.youtube_panel.search_youtube",
            lambda query, mode="videos", limit=20: YouTubeSearchResult(
                query=query, items=(),
            ),
        )
        youtube.search_entry.delete(0, "end")
        youtube.search_entry.insert(0, "private search")
        youtube._search()
        assert app.settings.youtube_last_query == ""
        youtube._search_seq += 1  # ignore the pending mocked result

        # A lazily built YouTube panel ignores and clears a stale saved query.
        youtube.destroy()
        app._panels.pop("YouTube", None)
        app.settings.youtube_last_query = "stale"
        rebuilt = app._ensure_panel("YouTube")
        assert rebuilt.search_entry.get() == ""
        assert app.settings.youtube_last_query == ""
        from aurorax.storage.settings import SettingsStore
        assert SettingsStore(tmp_path / "config" / "settings.json").load().youtube_last_query == ""
    finally:
        app._on_close()
        gc.unfreeze()


def test_tv_filter_placeholders_survive_initial_load(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        tv = app._ensure_panel("TV")
        assert tv.query._placeholder_text_active is True
        assert tv.query._entry.get() == "Channel name or tag…"
        assert tv.country._placeholder_text_active is True
        assert tv.country._entry.get() == "Country…"
        # Clearing filters while empty must not erase placeholders either.
        tv.filters.reset()
        assert tv.query._entry.get() == "Channel name or tag…"
        assert tv.country._entry.get() == "Country…"
    finally:
        app._on_close()
        gc.unfreeze()


def test_brand_header_video_and_list_logos_survive_cache_eviction(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        brand = app.brand_logo.image
        header = app.header_logo.image
        assert brand is not None and brand.width() == 32
        assert header is not None and header.width() == 40
        assert str(app.brand_logo.cget("image")) == str(brand)
        assert str(app.header_logo.cget("image")) == str(header)

        view = app.video_view
        video_logo = app.logos._placeholder("Video", 96)
        view.show_logo(video_logo)
        assert view._logo_image is video_logo

        list_view = app.playlist_panel.list_view
        list_view.set_items([
            MediaItem(uri=f"/music/{name}.mp3", title=f"Track {name}", kind=MediaKind.AUDIO)
            for name in ("A", "B")
        ])
        app.update_idletasks()
        app.update()
        list_view._paint()
        painted = list(list_view._painted_photos)
        assert painted

        # Force LogoService's LRU to drop every image cached so far.
        app.logos._max_photos = 1
        for letter in "WXYZ":
            app.logos._placeholder(letter, 24)
        gc.collect()

        # Every live widget/canvas still owns a valid Tk image reference.
        assert app.brand_logo.image is brand
        assert str(app.brand_logo.cget("image")) == str(brand)
        assert brand.width() == 32
        assert app.header_logo.image is header
        assert str(app.header_logo.cget("image")) == str(header)
        assert header.width() == 40
        assert view._logo_image is video_logo
        assert str(view._logo_label.cget("image")) == str(video_logo)
        assert video_logo.width() == 96
        assert list_view._painted_photos == painted
        assert all(photo.width() > 0 for photo in painted)

        view.show_logo(None)
        assert view._logo_image is None
    finally:
        app._on_close()
        gc.unfreeze()


def test_fullscreen_overlay_shortcuts_and_focus_return(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.update_idletasks()
        app.update()
        app._toggle_player_fullscreen()
        app.update_idletasks()
        app.update()
        view = app.video_view
        overlay = view._overlay_window
        assert overlay is not None
        assert app._shortcut_overlay is overlay
        for sequence in ("<space>", "<Left>", "<Right>", "m", "q", "f", "F", "<F11>", "<Escape>"):
            assert overlay.bind(sequence), sequence

        # The overlay toplevel owns focus during full screen, so it has its own
        # shortcut bindings instead of relying on root-only bindings.
        muted = app.controller.muted
        overlay.event_generate("m")
        app.update()
        assert app.controller.muted is not muted

        # Hiding/exiting while the overlay owns focus returns focus to the main
        # window so shortcuts keep working without an extra click.
        focus_calls = []
        monkeypatch.setattr(view, "focus_get", lambda: overlay)
        monkeypatch.setattr(app, "focus_set", lambda: focus_calls.append("main"))
        overlay.event_generate("<Escape>")
        app.update()
        assert app._player_fullscreen is False
        assert focus_calls == ["main"]

        # The auto-hide fade path releases focus too.
        app._toggle_player_fullscreen()
        app.update_idletasks()
        app.update()
        focus_calls.clear()
        view._overlay_visible = True
        view._fade_level = 0.05
        view._fade_step()
        app.update_idletasks()
        assert view._overlay_visible is False
        assert focus_calls == ["main"]
        app._exit_player_fullscreen()
        app.update_idletasks()

        # Destroying the overlay during shutdown also hands focus back.
        overlay2 = view._overlay_window
        assert overlay2 is not None
        monkeypatch.setattr(view, "focus_get", lambda: overlay2)
        focus_calls.clear()
        view.shutdown()
        assert focus_calls == ["main"]
    finally:
        app._on_close()
        gc.unfreeze()


def test_temp_aurorax_home_does_not_clean_real_downloads(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    real_home = tmp_path / "real-home"
    real_incomplete = real_home / "Downloads" / "AuroraX" / ".incomplete"
    real_incomplete.mkdir(parents=True)
    active_partial = real_incomplete / "Active [abc12345678].f137.mp4.part"
    active_partial.write_bytes(b"active live download")

    isolated_home = tmp_path / "isolated-home"
    isolated_incomplete = isolated_home / "Downloads" / "AuroraX" / ".incomplete"
    isolated_incomplete.mkdir(parents=True)
    orphan = isolated_incomplete / "Orphan.part"
    orphan.write_bytes(b"orphan")
    monkeypatch.setenv("HOME", str(real_home))
    monkeypatch.setenv("AURORAX_HOME", str(isolated_home))

    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        # Temp-home launches (tests/probes) stay isolated from the live user's
        # Downloads folder; startup cleanup only touches the isolated default.
        assert app.settings.effective_download_dir == (
            isolated_home / "Downloads" / "AuroraX"
        )
        assert active_partial.read_bytes() == b"active live download"
        assert not orphan.exists()
    finally:
        app._on_close()
        gc.unfreeze()


def test_audio_only_toggle_controls_mini_overlay_and_header_style(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
    from aurorax.ui import theme
    from aurorax.ui.main_window import App
    from aurorax.ui.video_view import (
        ART_SIZE_MINI,
        ART_SIZE_NORMAL,
        art_size_for_stage,
    )

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()

        # Header '?' and Settings buttons share the rendered action-button
        # configuration (surface fill, border, radius, height, text colour)
        # with Mini and Queue, and none are clipped narrower than requested.
        for button in (app.btn_mini, app.btn_queue, app.btn_help, app.btn_settings):
            assert int(button.cget("height")) == 34
            assert int(button.cget("corner_radius")) == 9
            assert int(button.cget("border_width")) == 1
            assert button.cget("border_color") == theme.BORDER
            assert button.cget("fg_color") == theme.SURFACE_2
            assert button.cget("hover_color") == theme.SURFACE_3
            assert button.cget("text_color") == theme.TEXT
            assert button.winfo_width() >= button.winfo_reqwidth()
        assert app.btn_help.cget("text") == "?"

        video = MediaItem.from_uri(
            "https://youtu.be/audioonly01", "Video One", kind=MediaKind.VIDEO,
        )
        app.controller.queue.load([video])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._current_has_video = True
        app.controller._audio_only = False
        app.controller._audio_only_override = False
        app.controller._notify()
        app.update_idletasks()
        app.update()

        bar = app.control_bar
        audio_btn = bar.btn_audio_only
        assert audio_btn.winfo_ismapped()
        assert audio_btn.cget("state") == "normal"
        assert audio_btn._image is app._icons["headset"]
        assert audio_btn.cget("fg_color") == theme.SURFACE_2
        assert bar._audio_only_tooltip._text == "Audio only (hide video)"

        # Clicking the transport button hides video, highlights active state,
        # switches to the video-return icon and shows animated artwork.
        audio_btn.invoke()
        assert app.controller.audio_only is True
        assert app.controller.audio_only_override is True
        assert audio_btn._image is app._icons["video"]
        assert audio_btn.cget("fg_color") == theme.ACCENT_SOFT
        assert bar._audio_only_tooltip._text == "Back to video + audio"
        view = app.video_view
        assert view._art_visible is True
        normal_size = app._audio_art_size()
        assert normal_size == ART_SIZE_NORMAL == 120
        assert normal_size == art_size_for_stage(
            view.winfo_width(), view.winfo_height(),
        )
        assert view._art_max_size == normal_size
        assert max(
            max(frame.width(), frame.height()) for frame in view._art._frames
        ) == normal_size

        # Mini mode docks the same toggle and keeps the GIF at its small
        # fixed mini-mode size (90 px).
        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._mini_mode is True
        assert app._mini_btn_audio_only._image is app._icons["video"]
        assert app._mini_btn_audio_only.cget("state") == "normal"
        assert app._mini_btn_audio_only.cget("fg_color") == theme.ACCENT_SOFT
        mini_size = app._audio_art_size()
        assert mini_size == ART_SIZE_MINI == 90 < normal_size
        assert mini_size == art_size_for_stage(
            view.winfo_width(), view.winfo_height(), mini=True,
        )
        assert view._art_max_size == mini_size
        assert max(
            max(frame.width(), frame.height()) for frame in view._art._frames
        ) == mini_size

        app._mini_btn_audio_only.invoke()
        assert app.controller.audio_only is False
        assert app.controller.audio_only_override is False
        assert app._mini_btn_audio_only._image is app._icons["headset"]
        assert app._mini_btn_audio_only.cget("fg_color") == theme.SURFACE_3
        assert view._art_visible is False
        app._exit_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._audio_art_size() == normal_size
        assert view._art_max_size == normal_size

        # The full-screen overlay reuses ControlBar and toggles audio-only
        # without leaving full screen; the fallback GIF stays small and fixed.
        bar.btn_audio_only.invoke()
        assert app.controller.audio_only_override is True
        app._toggle_player_fullscreen()
        app.update_idletasks()
        app.update()
        assert app._player_fullscreen is True
        fullscreen_size = app._audio_art_size()
        assert fullscreen_size == ART_SIZE_NORMAL == 120
        assert fullscreen_size == art_size_for_stage(
            view.winfo_width(), view.winfo_height(), fullscreen=True,
        )
        assert view._art_max_size == fullscreen_size
        assert view._art_visible is True
        overlay = view._overlay
        assert overlay is not None
        assert overlay.btn_audio_only._image is app._icons["video"]
        assert overlay.btn_audio_only.cget("state") == "normal"
        assert overlay.btn_audio_only.cget("fg_color") == theme.ACCENT_SOFT
        overlay.btn_audio_only.invoke()
        assert app.controller.audio_only is False
        assert app.controller.audio_only_override is False
        assert overlay.btn_audio_only._image is app._icons["headset"]
        assert app._player_fullscreen is True
        overlay.btn_audio_only.invoke()
        assert app.controller.audio_only_override is True
        assert app._player_fullscreen is True
        assert view._art_visible is True

        # Stop clears the session override and disables both toggle buttons.
        app.controller.stop()
        app.update_idletasks()
        app.update()
        assert app.controller.audio_only is False
        assert app.controller.audio_only_override is False
        assert overlay.btn_audio_only.cget("state") == "disabled"
        assert overlay.btn_audio_only._image is app._icons["headset"]
        assert bar.btn_audio_only.cget("state") == "disabled"
        assert app._player_fullscreen is True
        app._exit_player_fullscreen()
    finally:
        app._on_close()
        gc.unfreeze()


def test_audio_artwork_placeholder_and_gif_stay_small_and_fixed(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
    from aurorax.ui.main_window import App
    from aurorax.ui.video_view import ART_SIZE_MINI, ART_SIZE_NORMAL, art_size_for_stage

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        app.settings.show_audio_art = True
        song = MediaItem.from_uri(
            "/music/Coverless Song.mp3", "Coverless Song", kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([song])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._current_has_video = False
        app.controller._notify()
        app.update_idletasks()
        app.update()

        view = app.video_view
        normal_size = app._audio_art_size()
        assert normal_size == ART_SIZE_NORMAL == 120
        assert normal_size == art_size_for_stage(
            view.winfo_width(), view.winfo_height(),
        )
        assert view._art_visible is True
        assert view._art_max_size == normal_size
        assert max(
            max(frame.width(), frame.height()) for frame in view._art._frames
        ) == normal_size

        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        mini_size = app._audio_art_size()
        assert mini_size == ART_SIZE_MINI == 90 < normal_size
        assert mini_size == art_size_for_stage(
            view.winfo_width(), view.winfo_height(), mini=True,
        )
        assert view._art_visible is True
        assert view._art_max_size == mini_size
        assert max(
            max(frame.width(), frame.height()) for frame in view._art._frames
        ) == mini_size

        # Resizing the mini player within its allowed 340x230–800x560 bounds
        # leaves the small fixed GIF/placeholder size alone.
        app.geometry("760x520+60+60")
        app.update_idletasks()
        app.update()
        app.update_idletasks()
        assert app.winfo_width() == 760 and app.winfo_height() == 520
        assert app._audio_art_size() == mini_size == 90
        assert view._art_max_size == mini_size
        assert max(
            max(frame.width(), frame.height()) for frame in view._art._frames
        ) == mini_size

        app._exit_mini_mode()
        app.update_idletasks()
        app.update()
        app.update_idletasks()
        assert app._audio_art_size() == normal_size
        assert view._art_max_size == normal_size

        # With animated artwork off, the no-cover placeholder tile keeps the
        # same fixed small size (120 normal, 90 mini) too.
        app.settings.show_audio_art = False
        app._refresh_video()
        app.update_idletasks()
        app.update()
        assert view._art_visible is False
        assert view._logo_image is not None
        assert view._logo_image.width() == normal_size
        assert view._logo_image.height() == normal_size

        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        mini_size = app._audio_art_size()
        assert mini_size == ART_SIZE_MINI == 90
        assert view._logo_image is not None
        assert view._logo_image.width() == mini_size
        assert view._logo_image.height() == mini_size
    finally:
        app._on_close()
        gc.unfreeze()


def test_mini_player_resize_bounds_and_persistence(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import json
    import time

    from aurorax.storage.settings import (
        MINI_MAX_HEIGHT,
        MINI_MAX_WIDTH,
        MINI_MIN_HEIGHT,
        MINI_MIN_WIDTH,
    )
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._mini_mode is True
        assert tuple(bool(value) for value in app.resizable()) == (True, True)
        assert (app._min_width, app._min_height) == (
            MINI_MIN_WIDTH, MINI_MIN_HEIGHT,
        )
        screen_w, screen_h = app.winfo_screenwidth(), app.winfo_screenheight()
        assert (app._max_width, app._max_height) == (
            min(MINI_MAX_WIDTH, screen_w), min(MINI_MAX_HEIGHT, screen_h),
        )

        # Dragging the mini window larger persists the new size (debounced)
        # into settings without waiting for a close.
        app.geometry("480x320+80+80")
        app.update_idletasks()
        app.update()
        assert (app.winfo_width(), app.winfo_height()) == (480, 320)
        for _ in range(80):
            if app._mini_save_after is None:
                break
            time.sleep(0.01)
            app.update()
        assert app._mini_save_after is None
        assert (app.settings.mini_width, app.settings.mini_height) == (480, 320)
        stored = json.loads(app._settings_store.path.read_text(encoding="utf-8"))
        assert (stored["mini_width"], stored["mini_height"]) == (480, 320)

        # Shrinking stops at the minimum size; oversized values are clamped to
        # the screen and global maximums.
        app.geometry("100x100+80+80")
        app.update_idletasks()
        app.update()
        assert (app.winfo_width(), app.winfo_height()) == (
            MINI_MIN_WIDTH, MINI_MIN_HEIGHT,
        )
        assert (app.settings.mini_width, app.settings.mini_height) == (
            MINI_MIN_WIDTH, MINI_MIN_HEIGHT,
        )
        app._remember_mini_size(9999, 9999)
        assert (app.settings.mini_width, app.settings.mini_height) == (
            min(MINI_MAX_WIDTH, screen_w), min(MINI_MAX_HEIGHT, screen_h),
        )

        # Leave the stored size at 480x320 and close while still in mini mode.
        app._remember_mini_size(480, 320)
        app.geometry("480x320+80+80")
        app.update_idletasks()
        app.update()
        assert (app.settings.mini_width, app.settings.mini_height) == (480, 320)
    finally:
        app._on_close()
        gc.unfreeze()

    app2 = App(headless=True)
    try:
        app2.settings.confirm_exit = False
        app2.update_idletasks()
        app2.update()
        assert (app2.settings.mini_width, app2.settings.mini_height) == (480, 320)
        # The normal window geometry is restored separately from the mini size.
        assert app2.winfo_width() >= 880 and app2.winfo_height() >= 560
        app2._toggle_mini_mode()
        app2.update_idletasks()
        app2.update()
        assert (app2.winfo_width(), app2.winfo_height()) == (480, 320)
        app2._exit_mini_mode()
    finally:
        app2._on_close()
        gc.unfreeze()


def test_settings_mini_size_controls_and_live_apply(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import json

    import customtkinter as ctk

    from aurorax.storage.settings import (
        MINI_MAX_HEIGHT,
        MINI_MAX_WIDTH,
        MINI_MIN_HEIGHT,
        MINI_MIN_WIDTH,
        MINI_SIZE_PRESETS,
        clamp_mini_size,
    )
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()

        # Settings shows the preset sizes, standard default, maximum and a
        # custom choice; choosing a preset fills the width/height entries.
        dlg = dialogs.SettingsDialog(app, settings=app.settings)
        labels = list(dlg._mini_size_labels)
        assert labels == [
            "340×230 (standard)", "480×320", "640×420",
            "800×560 (maximum)", "Custom…",
        ]
        assert dlg._mini_size_var.get() == "340×230 (standard)"

        def option_menus(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkOptionMenu):
                    yield child
                yield from option_menus(child)

        mini_menu = next(
            menu for menu in option_menus(dlg)
            if "340×230 (standard)" in menu.cget("values")
        )
        assert int(mini_menu.cget("width")) >= 170
        assert (dlg._mini_width_var.get(), dlg._mini_height_var.get()) == (
            "340", "230",
        )
        assert dlg._mini_restore_button.cget("text") == "Restore 340×230"
        dlg._on_mini_size_choice("640×420")
        assert (dlg._mini_width_var.get(), dlg._mini_height_var.get()) == (
            "640", "420",
        )
        dlg._ok()
        assert (dlg.result["mini_width"], dlg.result["mini_height"]) == (640, 420)

        # Typing a custom size switches to Custom… and values are clamped to
        # the 340x230–800x560 bounds when applied.
        dlg2 = dialogs.SettingsDialog(app, settings=app.settings)
        dlg2._mini_width_var.set("9999")
        dlg2._mini_height_var.set("10")
        dlg2._on_mini_custom_edit()
        assert dlg2._mini_size_var.get() == "Custom…"
        dlg2._ok()
        assert (dlg2.result["mini_width"], dlg2.result["mini_height"]) == (
            MINI_MAX_WIDTH, MINI_MIN_HEIGHT,
        )

        # Restore standard returns to 340x230 and selects the standard preset.
        dlg2._restore_standard_mini_size()
        assert dlg2._mini_size_var.get() == "340×230 (standard)"
        assert (dlg2._mini_width_var.get(), dlg2._mini_height_var.get()) == (
            "340", "230",
        )
        dlg2._ok()
        assert (dlg2.result["mini_width"], dlg2.result["mini_height"]) == (
            MINI_MIN_WIDTH, MINI_MIN_HEIGHT,
        )

        # Applying a preset while mini mode is live resizes and re-centres the
        # mini window immediately, and persists with settings.
        app._toggle_mini_mode()
        app.update_idletasks()
        app.update()
        assert (app.winfo_width(), app.winfo_height()) == (340, 230)
        live = dialogs.SettingsDialog(app, settings=app.settings)
        live._on_mini_size_choice("640×420")
        live._ok()
        app._apply_settings_changes(live.result)
        app.update_idletasks()
        app.update()
        assert (app.settings.mini_width, app.settings.mini_height) == (640, 420)
        assert (app.winfo_width(), app.winfo_height()) == (640, 420)
        assert app.winfo_x() >= 0 and app.winfo_y() >= 0
        assert app._settings_store.save() is True
        stored = json.loads(app._settings_store.path.read_text(encoding="utf-8"))
        assert (stored["mini_width"], stored["mini_height"]) == (640, 420)

        # Oversized choices are clamped screen-aware on apply.
        expected = clamp_mini_size(
            9999, 9999,
            screen_w=app.winfo_screenwidth(), screen_h=app.winfo_screenheight(),
        )
        oversized = dialogs.SettingsDialog(app, settings=app.settings)
        oversized._mini_width_var.set("9999")
        oversized._mini_height_var.set("9999")
        oversized._on_mini_custom_edit()
        oversized._ok()
        app._apply_settings_changes(oversized.result)
        app.update_idletasks()
        app.update()
        assert (app.settings.mini_width, app.settings.mini_height) == expected
        assert (app.winfo_width(), app.winfo_height()) == expected

        # An arbitrary persisted custom size appears as the current choice and
        # survives a dialog round-trip.
        app.settings.mini_width, app.settings.mini_height = 512, 384
        dlg3 = dialogs.SettingsDialog(app, settings=app.settings)
        assert dlg3._mini_size_var.get() == "512×384 (current)"
        dlg3._ok()
        assert (dlg3.result["mini_width"], dlg3.result["mini_height"]) == (512, 384)
        assert MINI_SIZE_PRESETS[-1] == (MINI_MAX_WIDTH, MINI_MAX_HEIGHT)

        app._exit_mini_mode()
    finally:
        app._on_close()
        gc.unfreeze()


def test_stage_cover_artwork_fits_inside_all_player_modes(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from dataclasses import replace

    from PIL import Image

    from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
    from aurorax.ui.main_window import App
    from aurorax.ui.video_view import ART_SIZE_MINI, ART_SIZE_NORMAL, cover_size_for_stage

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.settings.show_audio_art = True
        app.update_idletasks()
        app.update()
        cover = tmp_path / "large-cover.png"
        Image.new("RGB", (1400, 1400), (32, 96, 168)).save(cover)
        cover_bytes = cover.read_bytes()

        def pump_until(predicate, timeout=3.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                app.update_idletasks()
                app.update()
                if predicate():
                    return True
                time.sleep(0.01)
            return predicate()

        track = replace(
            MediaItem.from_uri(
                "/music/Album Track.mp3", "Album Track", kind=MediaKind.AUDIO,
            ),
            logo=str(cover),
        )
        app.controller.queue.load([track])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._current_has_video = False
        app.controller._notify()
        app.update_idletasks()
        app.update()

        view = app.video_view
        assert app._audio_art_size() == ART_SIZE_NORMAL == 120
        stage_w, stage_h = app._stage_cover_size()
        assert (stage_w, stage_h) == (view.winfo_width(), view.winfo_height())
        assert stage_w > ART_SIZE_NORMAL and stage_h > ART_SIZE_NORMAL
        assert view._logo_image is not None
        assert view._logo_image.width() == stage_w
        assert view._logo_image.height() == stage_h
        assert view._logo_fill is True
        assert int(view._logo_label.place_info().get("relwidth", 0)) == 1
        assert view._art_visible is False
        assert cover.read_bytes() == cover_bytes

        # A cached 1024 px remote source is reused intact (not modified) and
        # fitted into the stage instead of being downsampled into a square.
        url = "https://example.com/art/hi-res-cover.png"
        cached = app.logos._path_for(url)
        cached.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (1024, 512), (190, 64, 42, 255)).save(
            cached, format="PNG",
        )
        cached_bytes = cached.read_bytes()
        with Image.open(cached) as cached_image:
            assert cached_image.size == (1024, 512)
        remote_track = replace(track, uri="https://example.com/stream", logo=url)
        app.controller.queue.load([remote_track])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._current_has_video = False
        app.controller._notify()
        app.update_idletasks()
        app.update()
        assert view._logo_image.width() == stage_w
        assert view._logo_image.height() == stage_h
        assert cached.read_bytes() == cached_bytes
        with Image.open(cached) as cached_image:
            assert cached_image.size == (1024, 512)

        app._toggle_mini_mode()
        assert pump_until(
            lambda: view._logo_image is not None
            and (view._logo_image.width(), view._logo_image.height())
            == app._stage_cover_size()
        )
        assert app._audio_art_size() == ART_SIZE_MINI == 90
        mini_w, mini_h = app._stage_cover_size()
        assert (mini_w, mini_h) == (view.winfo_width(), view.winfo_height())
        assert mini_w < stage_w and mini_h < stage_h
        assert view._logo_image.width() == mini_w
        assert view._logo_image.height() == mini_h

        # Dragging the mini player larger (still within 800x560) grows the
        # fitted cover canvas to match the new stage.
        app.geometry("760x520+60+60")
        assert pump_until(
            lambda: view._logo_image is not None
            and view._logo_image.width() == view.winfo_width()
            and view._logo_image.height() == view.winfo_height()
            and view.winfo_width() > mini_w
        )
        resized_w, resized_h = app._stage_cover_size()
        assert resized_w > mini_w and resized_h > mini_h
        assert view._logo_image.width() == resized_w
        assert view._logo_image.height() == resized_h

        app._exit_mini_mode()
        app.update_idletasks()
        app.update()
        assert app._audio_art_size() == ART_SIZE_NORMAL
        assert pump_until(
            lambda: view._logo_image.width() == app._stage_cover_size()[0]
            and view._logo_image.height() == app._stage_cover_size()[1]
        )

        app._toggle_player_fullscreen()
        app.update_idletasks()
        app.update()
        assert pump_until(
            lambda: view._logo_image.width() == app._stage_cover_size()[0]
            and view._logo_image.height() == app._stage_cover_size()[1]
        )
        full_w, full_h = app._stage_cover_size()
        assert (full_w, full_h) == cover_size_for_stage(
            view.winfo_width(), view.winfo_height(), fullscreen=True,
        )
        assert full_w >= stage_w and full_h >= stage_h
        assert view._logo_image.width() == full_w
        assert view._logo_image.height() == full_h
        assert app._audio_art_size() == ART_SIZE_NORMAL == 120
        assert cover.read_bytes() == cover_bytes

        app._exit_player_fullscreen()
        app.update_idletasks()
        app.update()
        assert app._audio_art_size() == ART_SIZE_NORMAL
        assert pump_until(
            lambda: view._logo_image.width() == app._stage_cover_size()[0]
            and view._logo_image.height() == app._stage_cover_size()[1]
        )
    finally:
        app._on_close()
        gc.unfreeze()


def test_audio_convert_dialog_defaults_and_format_switching(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        output_dir = tmp_path / "Downloads" / "Audio"
        dialog = dialogs.AudioConvertDialog(
            app, count=1, output_dir=output_dir, source_title="Holiday Clip",
        )
        try:
            dialog.update_idletasks()
            assert dialog.format_var.get() == "MP3"
            assert dialog.bitrate_var.get() == "192 kbps"
            assert dialog._format_by_label["MP3"].key == "mp3"
            assert list(dialog._format_by_label)[0] == "MP3"
            assert {"M4A (AAC)", "OGG (Vorbis)", "Opus", "FLAC (lossless)",
                    "WAV (lossless)"} <= set(dialog._format_by_label)
            assert dialog.bitrate_menu.cget("state") == "normal"

            dialog._on_format_change("FLAC (lossless)")
            assert dialog.bitrate_var.get() == "Lossless"
            assert dialog.bitrate_menu.cget("state") == "disabled"
            dialog._on_format_change("WAV (lossless)")
            assert dialog.bitrate_var.get() == "Lossless"
            assert dialog.bitrate_menu.cget("state") == "disabled"

            dialog._on_format_change("Opus")
            assert dialog.bitrate_var.get() == "192 kbps"
            assert dialog.bitrate_menu.cget("state") == "normal"
            assert list(dialog.bitrate_menu.cget("values")) == [
                "96 kbps", "128 kbps", "160 kbps", "192 kbps",
            ]
            dialog._invoke("ok")
            assert dialog.result == {"format": "opus", "bitrate": 192}
        finally:
            if dialog.winfo_exists():
                dialog.destroy()

        # Selecting a non-default bitrate and container returns both choices.
        dialog = dialogs.AudioConvertDialog(
            app, count=2, output_dir=output_dir,
        )
        try:
            dialog._on_format_change("M4A (AAC)")
            dialog.bitrate_var.set("256 kbps")
            dialog._invoke("ok")
            assert dialog.result == {"format": "m4a", "bitrate": 256}
        finally:
            if dialog.winfo_exists():
                dialog.destroy()

        # Lossless formats send bitrate 0 regardless of the visible label.
        dialog = dialogs.AudioConvertDialog(
            app, count=1, output_dir=output_dir, source_title="Clip",
        )
        try:
            dialog._on_format_change("FLAC (lossless)")
            dialog._invoke("ok")
            assert dialog.result == {"format": "flac", "bitrate": 0}
        finally:
            if dialog.winfo_exists():
                dialog.destroy()
    finally:
        app._on_close()
        gc.unfreeze()


def test_context_menu_audio_conversion_without_file_picker(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from pathlib import Path
    from types import SimpleNamespace

    import customtkinter as ctk

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services import audio_convert
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App
    from aurorax.ui.popup_menu import PopupMenu

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        downloads = tmp_path / "downloads"
        downloads.mkdir()
        app.settings.download_dir = str(downloads)
        media_dir = tmp_path / "media"
        media_dir.mkdir()
        first_video = media_dir / "Holiday Clip.mp4"
        first_video.write_bytes(b"source-video-one")
        second_video = media_dir / "Second Clip.mkv"
        second_video.write_bytes(b"source-video-two")
        audio_file = media_dir / "Song.mp3"
        audio_file.write_bytes(b"audio-source")
        monkeypatch.setattr(
            "aurorax.ui.main_window.ffmpeg_executable",
            lambda: "/usr/bin/ffmpeg",
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.source_thumbnail_bytes",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail",
            lambda _uri: None,
        )
        app.update_idletasks()
        app.update()

        def wait_for(predicate, timeout=6.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                app.tasks._poll()
                app.update_idletasks()
                app.update()
                if predicate():
                    return True
                time.sleep(0.01)
            return predicate()

        converted = []

        def fake_convert(
            source, output_dir, audio_format="mp3", bitrate=192, *,
            on_progress=None, control=None, output_stem=None,
        ):
            source = Path(source)
            output_dir = Path(output_dir)
            original = source.read_bytes()
            if on_progress is not None:
                on_progress(40.0)
                on_progress(100.0)
            fmt = audio_convert.format_for(audio_format)
            rate = audio_convert.normalize_bitrate(fmt.key, bitrate)
            output_dir.mkdir(parents=True, exist_ok=True)
            output = audio_convert.unique_output_path(
                output_dir, output_stem or source.stem, fmt.extension,
            )
            output.write_bytes(b"converted:" + original)
            converted.append({
                "source": source, "output_dir": output_dir,
                "format": fmt.key, "bitrate": rate, "output": output,
            })
            return output

        monkeypatch.setattr(
            "aurorax.ui.main_window.convert_to_audio", fake_convert,
        )
        shown_dialogs = []

        def fake_dialog_show(dialog):
            shown_dialogs.append((
                dialog.format_var.get(), dialog.bitrate_var.get(),
                list(dialog._format_by_label),
            ))
            dialog.destroy()
            return {"format": "mp3", "bitrate": 192}

        monkeypatch.setattr(dialogs.AudioConvertDialog, "show", fake_dialog_show)
        captured = []
        monkeypatch.setattr(
            PopupMenu, "show_at", lambda menu, _x, _y: captured.append(menu),
        )

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        def labels_in(menu):
            return [button.cget("text") for button in buttons_in(menu)]

        def click(menu, label):
            next(
                button for button in buttons_in(menu)
                if button.cget("text") == label
            ).invoke()

        # The standalone video-file picker was removed from the app and menus.
        assert not hasattr(app, "_choose_video_to_convert")
        lv = app.playlist_panel.list_view
        assert not hasattr(lv, "on_choose_video_file")

        items = (
            MediaItem.from_path(first_video),
            MediaItem.from_path(audio_file),
            MediaItem.from_path(second_video),
        )
        lv.set_items(items)
        app.update_idletasks()
        app.update()

        # Single local video: context menu offers conversion (never a file
        # picker), dialog defaults to MP3 192 kbps, output lands in
        # Downloads/Audio.
        lv.set_selected_indices([0])
        lv._on_right_click(SimpleNamespace(x=120, y=22, x_root=20, y_root=20))
        labels = labels_in(captured[-1])
        assert "Convert to audio…" in labels
        assert not any("video file" in label.lower() for label in labels)
        click(captured[-1], "Convert to audio…")
        assert wait_for(lambda: len(converted) == 1 and not app._audio_jobs)
        assert shown_dialogs == [(
            "MP3", "192 kbps",
            ["MP3", "M4A (AAC)", "OGG (Vorbis)", "Opus",
             "FLAC (lossless)", "WAV (lossless)"],
        )]
        first = converted[0]
        assert first["source"] == first_video
        assert first["output_dir"] == downloads / "Audio"
        assert (first["format"], first["bitrate"]) == ("mp3", 192)
        assert first["output"] == downloads / "Audio" / "Holiday Clip.mp3"
        assert first["output"].read_bytes() == b"converted:source-video-one"
        assert first_video.read_bytes() == b"source-video-one"
        assert "Converted: Holiday Clip.mp3" in app.header_subtitle.full_text

        # Converting the same source again never overwrites the first file.
        lv.set_selected_indices([0])
        lv._on_right_click(SimpleNamespace(x=120, y=22, x_root=20, y_root=20))
        click(captured[-1], "Convert to audio…")
        assert wait_for(lambda: len(converted) == 2 and not app._audio_jobs)
        assert converted[1]["output"] == (
            downloads / "Audio" / "Holiday Clip (2).mp3"
        )
        assert first["output"].read_bytes() == b"converted:source-video-one"
        assert converted[1]["output"].read_bytes() == b"converted:source-video-one"

        # Mixed batch: only local videos are counted/queued; audio items are
        # ignored while the menu offers conversion for the selected videos.
        lv.set_selected_indices([0, 1, 2])
        lv._on_right_click(SimpleNamespace(x=120, y=22, x_root=20, y_root=20))
        labels = labels_in(captured[-1])
        assert "Convert 2 videos to audio…" in labels
        assert not any("video file" in label.lower() for label in labels)
        click(captured[-1], "Convert 2 videos to audio…")
        assert wait_for(
            lambda: len(converted) == 4 and not app._audio_jobs
            and not app._audio_queue,
        )
        assert [entry["output"].name for entry in converted[2:]] == [
            "Holiday Clip (3).mp3", "Second Clip.mp3",
        ]
        assert first_video.read_bytes() == b"source-video-one"
        assert second_video.read_bytes() == b"source-video-two"

        # An audio-only selection offers no conversion entries.
        lv.set_selected_indices([1])
        lv._on_right_click(SimpleNamespace(x=120, y=66, x_root=20, y_root=20))
        labels = labels_in(captured[-1])
        assert not any(label.startswith("Convert") for label in labels)
        assert not any("video file" in label.lower() for label in labels)

        # Empty list right-click opens no menu at all.
        lv.set_selected_indices(())
        before = len(captured)
        lv._on_right_click(SimpleNamespace(x=120, y=900, x_root=20, y_root=20))
        assert len(captured) == before

        # Cancelling the options dialog converts nothing.
        monkeypatch.setattr(
            dialogs.AudioConvertDialog, "show",
            lambda dialog: dialog.destroy(),
        )
        app._convert_items_to_audio((MediaItem.from_path(first_video),))
        assert len(converted) == 4 and not app._audio_jobs
        monkeypatch.setattr(
            dialogs.AudioConvertDialog, "show", fake_dialog_show,
        )

        # Right-clicking the player stage converts the currently loaded local
        # video, and shows no menu for a non-video item.
        app.controller.queue.load([MediaItem.from_path(first_video)])
        app.video_view._on_context_click(SimpleNamespace(x_root=33, y_root=44))
        labels = labels_in(captured[-1])
        assert "Convert to audio…" in labels
        assert not any("video file" in label.lower() for label in labels)
        click(captured[-1], "Convert to audio…")
        assert wait_for(lambda: len(converted) == 5 and not app._audio_jobs)
        assert converted[4]["output"] == (
            downloads / "Audio" / "Holiday Clip (4).mp3"
        )

        app.controller.queue.load([
            MediaItem.from_uri(
                "/music/song.mp3", "Song", kind=MediaKind.AUDIO,
            )
        ])
        before = len(captured)
        app.video_view._on_context_click(SimpleNamespace(x_root=33, y_root=44))
        assert len(captured) == before
    finally:
        app._on_close()
        gc.unfreeze()


def test_downloads_panel_and_youtube_result_audio_conversion(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time
    from pathlib import Path
    from types import SimpleNamespace

    import customtkinter as ctk

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services import audio_convert
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App
    from aurorax.ui.popup_menu import PopupMenu

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        downloads = tmp_path / "downloads"
        downloads.mkdir()
        app.settings.download_dir = str(downloads)
        app.settings.youtube_quality = "480p"
        app.update_idletasks()
        app.update()

        def wait_for(predicate, timeout=6.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                app.tasks._poll()
                app.update_idletasks()
                app.update()
                if predicate():
                    return True
                time.sleep(0.01)
            return predicate()

        def buttons_in(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    yield child
                yield from buttons_in(child)

        def menu_buttons(menu):
            return list(buttons_in(menu))

        captured = []
        monkeypatch.setattr(
            PopupMenu, "show_at", lambda menu, _x, _y: captured.append(menu),
        )
        dialog_defaults = []

        def fake_show(dialog):
            dialog_defaults.append((
                dialog.format_var.get(), dialog.bitrate_var.get(),
            ))
            dialog.destroy()
            return {"format": "m4a", "bitrate": 256}

        monkeypatch.setattr(dialogs.AudioConvertDialog, "show", fake_show)

        # Downloads panel: a local video in the downloads folder can be
        # converted via its shared right-click menu into Downloads/Audio.
        root = app.settings.effective_download_dir
        root.mkdir(parents=True, exist_ok=True)
        local_video = root / "Downloaded Movie.mp4"
        local_video.write_bytes(b"downloaded-video")
        local_outputs = []

        def fake_convert(source, output_dir, audio_format="mp3", bitrate=192, *,
                         on_progress=None, control=None, output_stem=None):
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            out = audio_convert.unique_output_path(
                output_dir, output_stem or Path(source).stem, ".mp3",
            )
            out.write_bytes(b"local-audio")
            local_outputs.append((Path(source), output_dir, out))
            if on_progress is not None:
                on_progress(100.0)
            return out

        monkeypatch.setattr(
            "aurorax.ui.main_window.convert_to_audio", fake_convert,
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.source_thumbnail_bytes",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail",
            lambda _uri: None,
        )
        downloads_panel = app._ensure_panel("Downloads")
        downloads_panel.refresh()
        index = next(
            i for i, item in enumerate(downloads_panel.list_view.items)
            if item.title == "Downloaded Movie"
        )
        downloads_panel.list_view.reveal_index(index)
        downloads_panel.list_view._on_right_click(
            SimpleNamespace(
                x=120, y=22 + index * 44, x_root=20, y_root=20,
            )
        )
        labels = [button.cget("text") for button in menu_buttons(captured[-1])]
        assert "Convert to audio…" in labels
        next(
            button for button in menu_buttons(captured[-1])
            if button.cget("text") == "Convert to audio…"
        ).invoke()
        assert wait_for(lambda: len(local_outputs) == 1 and not app._audio_jobs)
        assert local_outputs[0] == (
            local_video, root / "Audio", root / "Audio" / "Downloaded Movie.mp3",
        )
        assert local_outputs[0][2].read_bytes() == b"local-audio"
        assert local_video.read_bytes() == b"downloaded-video"
        downloads_panel.refresh()
        converted_item = next(
            item for item in downloads_panel.list_view.items
            if item.title == "Downloaded Movie"
            and item.group == "Audio"
        )
        assert converted_item.uri == str(root / "Audio" / "Downloaded Movie.mp3")

        # YouTube results: right-click conversion calls yt-dlp audio extraction,
        # uses the selected M4A/256 kbps options, and keeps collision-safe names.
        monkeypatch.setattr(
            "aurorax.ui.main_window.ytdlp_command", lambda: ["yt-dlp"],
        )
        yt_calls = []

        def fake_download(
            url, folder, quality, *, kind="video", audio_format=None,
            audio_bitrate=None, on_progress=None, control=None,
            output_template=None,
        ):
            yt_calls.append({
                "url": url, "folder": Path(folder), "quality": quality,
                "kind": kind, "format": audio_format,
                "bitrate": audio_bitrate, "template": output_template,
            })
            if on_progress is not None:
                on_progress(100.0)
            fmt = audio_convert.format_for(audio_format)
            target = Path(output_template.replace("%(ext)s", fmt.extension.lstrip(".")))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"yt-audio")
            return target

        monkeypatch.setattr(
            "aurorax.ui.main_window.download_youtube", fake_download,
        )
        youtube = app._ensure_panel("YouTube")
        app._select_section("YouTube")
        app.update_idletasks()
        app.update()
        first_yt = MediaItem.from_uri(
            "https://www.youtube.com/watch?v=vid12345678", "YouTube Clip",
            kind=MediaKind.VIDEO,
        )
        playlist = MediaItem.from_uri(
            "https://www.youtube.com/playlist?list=PLabc", "Mix Playlist",
        )
        second_yt = MediaItem.from_uri(
            "https://www.youtube.com/watch?v=vid87654321", "Second YT",
            kind=MediaKind.VIDEO,
        )
        youtube._set_results((first_yt, playlist, second_yt))
        app.update_idletasks()
        app.update()

        # Playlist rows are not direct videos and do not offer conversion.
        youtube.list_view.set_selected_indices([1])
        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=66, x_root=20, y_root=20),
        )
        playlist_labels = [
            button.cget("text") for button in menu_buttons(captured[-1])
        ]
        assert not any(
            label.startswith("Convert to audio")
            or label.startswith("Convert 1 video")
            for label in playlist_labels
        )

        youtube.list_view.set_selected_indices([0])
        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20),
        )
        labels = [button.cget("text") for button in menu_buttons(captured[-1])]
        assert "Convert to audio…" in labels
        next(
            button for button in menu_buttons(captured[-1])
            if button.cget("text") == "Convert to audio…"
        ).invoke()
        assert wait_for(lambda: len(yt_calls) == 1 and not app._audio_jobs)
        assert yt_calls[0] == {
            "url": first_yt.uri,
            "folder": downloads / "Audio",
            "quality": "480p",
            "kind": "audio_only",
            "format": "m4a",
            "bitrate": 256,
            "template": str(downloads / "Audio" / "YouTube Clip.%(ext)s"),
        }
        yt_output = downloads / "Audio" / "YouTube Clip.m4a"
        assert yt_output.read_bytes() == b"yt-audio"
        assert "Converted: YouTube Clip.m4a" in app.header_subtitle.full_text

        # A second conversion picks a collision-safe output template.
        youtube.list_view.set_selected_indices([0])
        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20),
        )
        next(
            button for button in menu_buttons(captured[-1])
            if button.cget("text") == "Convert to audio…"
        ).invoke()
        assert wait_for(lambda: len(yt_calls) == 2 and not app._audio_jobs)
        assert yt_calls[1]["template"] == str(
            downloads / "Audio" / "YouTube Clip (2).%(ext)s"
        )
        assert (downloads / "Audio" / "YouTube Clip (2).m4a").read_bytes() == (
            b"yt-audio"
        )

        # Multi-selected video results queue together and ignore the playlist.
        youtube.list_view.set_selected_indices([0, 1, 2])
        youtube.list_view._on_right_click(
            SimpleNamespace(x=120, y=22, x_root=20, y_root=20),
        )
        labels = [button.cget("text") for button in menu_buttons(captured[-1])]
        assert "Convert 2 videos to audio…" in labels
        next(
            button for button in menu_buttons(captured[-1])
            if button.cget("text") == "Convert 2 videos to audio…"
        ).invoke()
        assert wait_for(
            lambda: len(yt_calls) == 4 and not app._audio_jobs
            and not app._audio_queue,
        )
        assert [call["url"] for call in yt_calls[2:]] == [
            first_yt.uri, second_yt.uri,
        ]
        assert (downloads / "Audio" / "YouTube Clip (3).m4a").is_file()
        assert (downloads / "Audio" / "Second YT.m4a").is_file()
        assert dialog_defaults == [("MP3", "192 kbps")] * 4
    finally:
        app._on_close()
        gc.unfreeze()


def test_audio_conversion_progress_thumbnail_and_cached_cover(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import io
    import threading
    import time
    from pathlib import Path

    from PIL import Image

    from aurorax.core.models import MediaItem, PlaybackStatus
    from aurorax.services import audio_convert
    from aurorax.services.thumbnails import cached_thumbnail
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.settings.show_audio_art = True
        downloads = tmp_path / "downloads"
        downloads.mkdir()
        app.settings.download_dir = str(downloads)
        media = tmp_path / "media"
        media.mkdir()
        source_video = media / "Trip Clip.mp4"
        source_bytes = b"original-source-video"
        source_video.write_bytes(source_bytes)

        buffer = io.BytesIO()
        Image.new("RGB", (320, 180), (18, 110, 190)).save(buffer, format="PNG")
        thumbnail_bytes = buffer.getvalue()
        thumb_sources = []

        def fake_source_thumbnail(item, **_kwargs):
            thumb_sources.append(item.uri)
            return thumbnail_bytes

        monkeypatch.setattr(
            "aurorax.ui.main_window.ffmpeg_executable",
            lambda: "/usr/bin/ffmpeg",
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.source_thumbnail_bytes",
            fake_source_thumbnail,
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.fetch_thumbnail",
            lambda _uri: None,
        )

        def fake_show(dialog):
            dialog.destroy()
            return {"format": "mp3", "bitrate": 192}

        monkeypatch.setattr(dialogs.AudioConvertDialog, "show", fake_show)
        errors = []
        monkeypatch.setattr(
            dialogs, "show_error",
            lambda _parent, title, message: errors.append((title, message)),
        )

        release = threading.Event()

        def fake_convert(
            source, output_dir, audio_format="mp3", bitrate=192, *,
            on_progress=None, control=None, output_stem=None,
        ):
            if on_progress is not None:
                on_progress(35.0)
            release.wait(5.0)
            fmt = audio_convert.format_for(audio_format)
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            out = audio_convert.unique_output_path(
                output_dir, output_stem or Path(source).stem, fmt.extension,
            )
            out.write_bytes(b"converted-audio")
            if on_progress is not None:
                on_progress(100.0)
            return out

        monkeypatch.setattr(
            "aurorax.ui.main_window.convert_to_audio", fake_convert,
        )
        app.update_idletasks()
        app.update()

        def pump_until(predicate, timeout=5.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                app.tasks._poll()
                app.update_idletasks()
                app.update()
                if predicate():
                    return True
                time.sleep(0.01)
            return predicate()

        item = MediaItem.from_path(source_video)
        app._convert_items_to_audio((item,))
        assert pump_until(
            lambda: app._audio_jobs
            and any(job.get("thumbnail") is not None for job in app._audio_jobs.values())
        )
        assert thumb_sources == [str(source_video)]
        assert source_video.read_bytes() == source_bytes

        # Creating the Downloads panel lazily while conversion is active picks
        # up the existing conversion job with its thumbnail, percentage and
        # pause/cancel controls.
        panel = app._ensure_panel("Downloads")
        job_id = app._audio_active
        assert job_id in panel._progress_rows
        row = panel._progress_rows[job_id]
        assert row["thumb"] is not None
        assert row["detail"] is not None
        assert "MP3 192 kbps" in row["detail"].cget("text")
        assert row["pause_btn"] is not None and row["cancel_btn"] is not None
        assert pump_until(lambda: row["pct"].cget("text") == "35%")

        release.set()
        out_path = downloads / "Audio" / "Trip Clip.mp3"
        assert pump_until(
            lambda: not app._audio_jobs and out_path.is_file()
            and cached_thumbnail(out_path.name) is not None
        )
        assert not app._audio_queue
        assert errors == []
        assert out_path.read_bytes() == b"converted-audio"
        assert source_video.read_bytes() == source_bytes
        cached = cached_thumbnail(out_path.name)
        with Image.open(cached) as thumb:
            assert thumb.size == (320, 180)
        assert job_id not in panel._progress_rows

        # Downloads rows and lists/player find the cached cover by output name.
        panel.refresh()
        converted = next(
            row for row in panel.list_view.items
            if row.uri == str(out_path)
        )
        assert converted.group == "Audio"
        assert Path(converted.logo) == cached
        assert app.logos.has_artwork(converted) is True
        logo = app.logos.photo(converted, 24)
        assert (logo.width(), logo.height()) == (24, 24)

        app.controller.queue.load([converted])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._current_has_video = False
        app.controller._notify()
        view = app.video_view
        assert pump_until(
            lambda: view._logo_image is not None
            and (view._logo_image.width(), view._logo_image.height())
            == app._stage_cover_size()
        )
        assert view._logo_fill is True
        assert view._art_visible is False
    finally:
        app._on_close()
        gc.unfreeze()


def test_audio_conversion_errors_for_missing_tools_and_invalid_input(
    tmp_path, monkeypatch,
):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import time

    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.services.audio_convert import AudioConversionError
    from aurorax.ui import dialogs
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.settings.download_dir = str(tmp_path / "downloads")
        video = tmp_path / "broken.mp4"
        video.write_bytes(b"not-a-real-video")
        item = MediaItem.from_path(video)
        yt = MediaItem.from_uri(
            "https://www.youtube.com/watch?v=vid12345678", "YT Clip",
            kind=MediaKind.VIDEO,
        )
        app.update_idletasks()
        app.update()

        errors = []
        monkeypatch.setattr(
            dialogs, "show_error",
            lambda _parent, title, message: errors.append((title, message)),
        )
        dialog_calls = []

        def fake_show(dialog):
            dialog_calls.append(dialog)
            dialog.destroy()
            return {"format": "mp3", "bitrate": 192}

        monkeypatch.setattr(dialogs.AudioConvertDialog, "show", fake_show)
        monkeypatch.setattr(
            "aurorax.ui.main_window.source_thumbnail_bytes",
            lambda *_args, **_kwargs: None,
        )

        # ffmpeg missing: clear error before the format dialog or queue opens.
        monkeypatch.setattr(
            "aurorax.ui.main_window.ffmpeg_executable", lambda: None,
        )
        app._convert_items_to_audio((item,))
        assert errors[-1][0] == "Convert to Audio"
        assert "ffmpeg was not found" in errors[-1][1]
        assert dialog_calls == [] and not app._audio_jobs and not app._audio_queue

        # yt-dlp missing: YouTube conversion is refused with install guidance.
        monkeypatch.setattr(
            "aurorax.ui.main_window.ffmpeg_executable", lambda: "/usr/bin/ffmpeg",
        )
        monkeypatch.setattr(
            "aurorax.ui.main_window.ytdlp_command", lambda: None,
        )
        app._convert_items_to_audio((yt,))
        assert errors[-1][0] == "Convert to Audio"
        assert "yt-dlp was not found" in errors[-1][1]
        assert dialog_calls == [] and not app._audio_jobs

        # Non-video items are ignored without error or dialog.
        non_video = MediaItem.from_uri(
            "/music/song.mp3", "Song", kind=MediaKind.AUDIO,
        )
        count = len(errors)
        app._convert_items_to_audio((non_video,))
        assert len(errors) == count and dialog_calls == []

        # Invalid/corrupt input: the service error is shown in a dialog and
        # the failed job is cleared so later conversions can continue.
        monkeypatch.setattr(
            "aurorax.ui.main_window.ytdlp_command", lambda: ["yt-dlp"],
        )

        def fail_convert(*_args, **_kwargs):
            raise AudioConversionError(
                "ffmpeg could not convert that video: "
                "Invalid data found when processing input"
            )

        monkeypatch.setattr(
            "aurorax.ui.main_window.convert_to_audio", fail_convert,
        )
        app._convert_items_to_audio((item,))
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            app.tasks._poll()
            app.update_idletasks()
            app.update()
            if len(errors) == count + 1:
                break
            time.sleep(0.01)
        assert len(errors) == count + 1
        assert errors[-1] == (
            "Convert to Audio",
            "ffmpeg could not convert that video: "
            "Invalid data found when processing input",
        )
        assert not app._audio_jobs and not app._audio_queue
        assert "Conversion failed: broken" in app.header_subtitle.full_text
    finally:
        app._on_close()
        gc.unfreeze()


def test_youtube_select_all_toggles_deselects_and_updates_tooltip(
    tmp_path, monkeypatch,
):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    from aurorax.core.models import MediaItem, MediaKind
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        youtube = app._ensure_panel("YouTube")
        app._select_section("YouTube")
        app.update_idletasks()
        app.update()
        items = tuple(
            MediaItem.from_uri(
                f"https://www.youtube.com/watch?v=vid0000000{n}", f"Result {n}",
                kind=MediaKind.VIDEO,
            )
            for n in (1, 2, 3)
        )
        youtube._set_results(items)
        app.update_idletasks()
        app.update()
        assert youtube.list_view.selected_items() == ()
        assert youtube._select_all_tooltip._text == "Select all results"

        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == items
        assert youtube.status_label.cget("text") == "Selected all 3 results."
        assert youtube._select_all_tooltip._text == "Deselect all results"

        # Clicking again with all results selected clears the selection.
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == ()
        assert youtube.status_label.cget("text") == "Deselected all 3 results."
        assert youtube._select_all_tooltip._text == "Select all results"

        # A partial selection still selects everything on the first click.
        youtube.list_view.set_selected_indices([1])
        assert youtube._select_all_tooltip._text == "Select all results"
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == items
        assert youtube.status_label.cget("text") == "Selected all 3 results."
        assert youtube._select_all_tooltip._text == "Deselect all results"

        # Ctrl+A selects all and refreshes the tooltip; the next click clears.
        youtube.list_view._select_all()
        assert youtube._select_all_tooltip._text == "Deselect all results"
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == ()
        assert youtube.status_label.cget("text") == "Deselected all 3 results."
        assert youtube._select_all_tooltip._text == "Select all results"

        # Empty and single-result lists use correct grammar and reset cleanly.
        youtube._set_results(())
        assert youtube._select_all_tooltip._text == "Select all results"
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == ()
        assert youtube.status_label.cget("text") == "Deselected all 3 results."

        youtube._set_results((items[0],))
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == (items[0],)
        assert youtube.status_label.cget("text") == "Selected all 1 result."
        assert youtube._select_all_tooltip._text == "Deselect all results"
        youtube.btn_select_all.invoke()
        assert youtube.list_view.selected_items() == ()
        assert youtube.status_label.cget("text") == "Deselected all 1 result."
        assert youtube._select_all_tooltip._text == "Select all results"
    finally:
        app._on_close()
        gc.unfreeze()


def test_radio_favicon_stays_unscaled_in_player_stage(tmp_path, monkeypatch):
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    pytest.importorskip("customtkinter")
    pytest.importorskip("mpv")

    monkeypatch.setenv("AURORAX_HOME", str(tmp_path))
    import gc

    from PIL import Image

    from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
    from aurorax.ui.main_window import App

    try:
        app = App(headless=True)
    except Exception as exc:
        if "libmpv" in str(exc) or "mpv could not be started" in str(exc):
            pytest.skip(f"libmpv is not available: {exc}")
        raise
    try:
        app.settings.confirm_exit = False
        app.update_idletasks()
        app.update()
        favicon = tmp_path / "station.png"
        Image.new("RGBA", (48, 48), (220, 60, 60, 255)).save(favicon)
        station = MediaItem.from_uri(
            "https://ice1.somafm.com/groovesalad-128-mp3", "Groove Salad",
            logo=str(favicon), kind=MediaKind.AUDIO,
        )
        app.controller.queue.load([station])
        app.controller._status = PlaybackStatus.PLAYING
        app.controller._audio_only = True
        app.controller._current_has_video = False
        app.controller._notify()
        app.update_idletasks()
        app.update()

        view = app.video_view
        stage_w, stage_h = app._stage_cover_size()
        assert view._logo_image is not None
        assert (view._logo_image.width(), view._logo_image.height()) == (stage_w, stage_h)
        # The native (never-enlarged) renderer was used, not cover_photo.
        keys = list(app.logos._photos)
        assert any(key[0] == "native" and key[1] == str(favicon) for key in keys)
        assert not any(key[0] == "cover" and key[1] == str(favicon) for key in keys)
    finally:
        app._on_close()
        gc.unfreeze()
