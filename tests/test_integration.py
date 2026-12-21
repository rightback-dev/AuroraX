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

        engine.set_ytdl_quality("1080p")
        assert mpv["ytdl-format"] == ytdl_format_for_quality("1080p")
        engine.set_hardware_decoding(False)
        assert mpv["hwdec"] in ("no", ["no"])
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
