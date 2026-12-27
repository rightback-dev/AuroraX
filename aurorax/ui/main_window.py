"""The application window: wires the engine, controller, storage and panels together."""
from __future__ import annotations

import gc
import io
import logging
import os
import re
import sys
import tkinter as tk
from collections import deque
from pathlib import Path
from queue import Empty, SimpleQueue
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import customtkinter as ctk
from PIL import Image, ImageTk

from aurorax import config
from aurorax.config import MEDIA_EXTS, PLAYLIST_EXTS
from aurorax.core.models import MediaItem, PlaybackStatus, is_radio_stream, is_stream_uri
from aurorax.engine.mpv_engine import MpvEngine, MpvEngineError
from aurorax.services.audio_convert import (
    AudioConversionError,
    ConversionCancelled,
    ConversionInterrupted,
    audio_output_dir,
    convert_to_audio,
    ffmpeg_executable,
    format_for,
    is_convertible_video_item,
    is_youtube_video_item,
    local_path_from_uri,
    normalize_audio_format,
    normalize_bitrate,
    unique_output_path,
)
from aurorax.services.controller import PlayerController
from aurorax.services.downloads import (
    DownloadCancelled,
    DownloadControl,
    DownloadInterrupted,
    cleanup_partial_downloads,
    clear_incomplete_downloads,
    download_youtube,
    fetch_thumbnail,
    safe_folder_name,
)
from aurorax.services.epg import EpgService
from aurorax.services.logos import LogoService
from aurorax.services.now_playing import NowPlayingService
from aurorax.services.thumbnails import source_thumbnail_bytes, store_thumbnail
from aurorax.services.ytdlp import (
    YtDlpError,
    expand_youtube,
    is_youtube_playlist_url,
    is_youtube_url,
    ytdlp_command,
)
from aurorax.storage.download_queue import (
    QueuedDownload,
    load_download_queue,
    save_download_queue,
)
from aurorax.storage.history import HistoryStore
from aurorax.storage.m3u import parse_m3u_file
from aurorax.storage.playlist_state import load_playlist, save_playlist
from aurorax.storage.settings import (
    MINI_MAX_HEIGHT,
    MINI_MAX_WIDTH,
    MINI_MIN_HEIGHT,
    MINI_MIN_WIDTH,
    SettingsStore,
    clamp_mini_size,
)
from aurorax.ui import dialogs, theme
from aurorax.ui.controls import ControlBar
from aurorax.ui.icons import load_icons
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.panels.downloads_panel import DownloadsPanel
from aurorax.ui.panels.favorites_panel import FavoritesPanel
from aurorax.ui.panels.folder_panel import FolderPanel
from aurorax.ui.panels.playlist_panel import PlaylistPanel
from aurorax.ui.panels.radio_panel import RadioPanel
from aurorax.ui.panels.recent_panel import RecentPanel
from aurorax.ui.panels.tv_panel import TVPanel
from aurorax.ui.panels.watch_later_panel import WatchLaterPanel
from aurorax.ui.panels.youtube_panel import YouTubePanel
from aurorax.ui.popup_menu import PopupMenu
from aurorax.ui.queue_dialog import QueueDialog
from aurorax.ui.sidebar import SECTIONS, LibrarySidebar, NavigationSidebar
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.video_view import VideoView, art_size_for_stage, cover_size_for_stage
from aurorax.ui.widgets import ElidedLabel, Tooltip, _tinted_icon
from aurorax.ui.window_shape import install_x_error_guard

log = logging.getLogger(__name__)

try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow 9.0
    _LANCZOS = Image.LANCZOS

_PUMP_MS = 100
_SYSTEM_THEME_POLL_MS = 15_000  # check OS theme a few times a minute

_SHORTCUTS = (
    ("Space", "Play / pause"),
    ("← / →", "Seek backward / forward"),
    ("Shift + ← / →", "Long seek backward / forward"),
    ("Ctrl + ↑ / ↓", "Volume up / down"),
    ("M", "Mute / unmute"),
    ("F / F11", "Toggle full screen"),
    ("Esc", "Exit full screen"),
    ("Double-click", "Toggle full screen on video"),
    ("Alt + 1…9", "Switch library section"),
    ("Ctrl + F", "Focus the list search box"),
    ("↑ / ↓", "Move selection in a list"),
    ("Ctrl / Shift + Click", "Select multiple items in a list"),
    ("Shift + ↑ / ↓", "Extend selection in a list"),
    ("Ctrl + A", "Select all visible items in a list"),
    ("Alt + ↑ / ↓", "Move the selected row up / down (Playlist, Favorites, Downloads, Queue)"),
    ("Ctrl + Shift + ↑ / ↓", "Move selected playlist rows as a block"),
    ("Drag rows", "Reorder rows in Playlist, Favorites, Downloads or Queue"),
    ("Delete", "Remove selected item(s)"),
    ("F2", "Rename the selected download"),
    ("S / A", "Star / add selected item(s) to Playlist"),
    ("Right-click", "Context menu for selected row(s)"),
    ("Q", "Open the Up Next queue"),
    ("Ctrl + Shift + M", "Toggle the mini player at the center of the screen"),
    ("Drop files / links", "Add media, M3U or stream URLs to the playlist"),
    ("Enter", "Play the selected item"),
)


class App(ctk.CTk):
    def __init__(self, *, headless: bool = False) -> None:
        # Load settings and select the palette before creating the Tk root, so
        # every widget starts with the saved theme instead of flashing dark.
        config.ensure_app_dirs()
        settings_store = SettingsStore(config.config_dir() / "settings.json")
        settings = settings_store.load()
        queue_path = config.data_dir() / "download_queue.json"
        saved_downloads = load_download_queue(queue_path)
        downloads_root = settings.effective_download_dir
        pending_folders = {Path(entry.folder).expanduser() for entry in saved_downloads}
        cleanup_partial_downloads(downloads_root)
        for folder in pending_folders:
            if folder != downloads_root.expanduser():
                cleanup_partial_downloads(folder)
        # Clean abandoned playlist subfolders too, while keeping .incomplete for
        # any saved queue entry that will resume from that exact folder.
        try:
            child_folders = [
                path for path in downloads_root.expanduser().iterdir()
                if path.is_dir() and not path.name.startswith(".")
            ]
        except OSError:
            child_folders = []
        for child in child_folders:
            cleanup_partial_downloads(child)
            if child not in pending_folders:
                clear_incomplete_downloads(child)
        # Keep .incomplete only for a saved queue that will resume from it.
        if downloads_root.expanduser() not in pending_folders:
            clear_incomplete_downloads(downloads_root)
        theme.apply_theme(settings.theme_mode)

        super().__init__()
        install_x_error_guard()
        self._dnd_available = self._load_tkdnd()
        self._settings_store = settings_store
        self.settings = settings
        self.configure(fg_color=theme.BG)
        self.title(config.APP_NAME)
        self.minsize(880, 600)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        width = max(880, min(self.settings.window_width, self.winfo_screenwidth() - 40))
        height = max(560, min(self.settings.window_height, self.winfo_screenheight() - 90))
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        # Tk's tk::PlaceWindow can put the window partly off-screen or behind
        # the desktop panel on some WMs; centre it ourselves inside the area
        # above the usual bottom panel.
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 18)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.history = HistoryStore(config.data_dir() / "history.db")
        self.tasks = TaskRunner(self)
        self.logos = LogoService(self.tasks)
        self.epg = EpgService()
        self.tasks.submit(
            self.epg.prune_cache, lambda _result: None, lambda _exc: None,
        )
        self.now_playing = NowPlayingService(epg=self.epg)
        icons = load_icons()
        self._icons = icons
        self._shown_error: str | None = None
        self._player_fullscreen = False
        self._mini_mode = False
        self._mini_saved_geometry: str | None = None
        self._mini_bar: ctk.CTkFrame | None = None
        self._mini_btn_play: ctk.CTkButton | None = None
        self._mini_btn_mute: ctk.CTkButton | None = None
        self._mini_btn_audio_only: ctk.CTkButton | None = None
        self._saved_geometry: str | None = None
        self._stage_resize_after: str | None = None
        self._last_art_size: int | None = None
        self._last_cover_size: tuple[int, int] | None = None
        self._mini_save_after: str | None = None
        self._state_key = None
        self._header_key = None
        self._copy_after: str | None = None
        self._download_progress: "SimpleQueue[tuple[str, float]]" = SimpleQueue()
        self._download_thumb_results: "SimpleQueue[tuple[str, bytes]]" = SimpleQueue()
        self._audio_progress: "SimpleQueue[tuple[str, float]]" = SimpleQueue()
        self._audio_thumb_results: "SimpleQueue[tuple[str, bytes]]" = SimpleQueue()
        self._audio_queue: deque[dict] = deque()
        self._audio_jobs: dict[str, dict] = {}
        self._audio_active: str | None = None
        self._audio_active_task: dict | None = None
        self._audio_seq = 0
        self._download_jobs: dict[str, dict] = {}
        self._download_thumbs: dict[str, object] = {}
        self._download_queue: deque[dict] = deque()
        self._download_active: str | None = None
        self._download_active_task: dict | None = None
        self._download_queue_path = queue_path
        self._download_seq = 0
        self._download_folder_overrides: dict[str, Path] | None = None
        self._focus_after: str | None = None
        self._shortcut_overlay = None
        self._app_focused = True
        self._pump_id: str | None = None
        self._theme_poll_id: str | None = None
        self._closing = False
        self._nav_compact: bool | None = None
        self._playlist_state_path = config.data_dir() / "playlist.json"

        self._build_header(icons)
        self._build_content(icons, headless)
        self.video_view.bind("<Configure>", self._on_stage_configure, add="+")
        self.video_view.on_context_menu = self._show_video_context_menu
        self._build_transport(icons)
        self._build_mini_bar(icons)
        self._register_drop_target()

        self.bind("<Configure>", self._on_root_configure, add="+")
        self._bind_shortcuts()
        self._apply_window_preferences(startup=True)
        self.after_idle(lambda: self._sync_nav_width(self.winfo_width()))
        self._on_state_changed()
        self._pump()
        self._schedule_theme_poll()
        if saved_downloads:
            self._restore_download_queue(saved_downloads)
        # Tkinter creates thousands of long-lived widgets. Freezing them out of
        # the cyclic GC avoids scanning them on every collection, which keeps
        # the UI thread free for mpv callbacks on slow machines.
        gc.collect()
        gc.freeze()

    def _apply_window_preferences(self, *, startup: bool = False) -> None:
        """Apply always-on-top (and, at launch, start-maximized)."""
        try:
            self.attributes("-topmost", bool(self.settings.always_on_top))
        except tk.TclError:
            pass
        if startup and self.settings.start_maximized:
            try:
                self.state("zoomed")
            except tk.TclError:
                try:
                    self.attributes("-zoomed", True)
                except tk.TclError:
                    pass

    # ------------------------------------------------------------------ layout
    def _build_header(self, icons: dict) -> None:
        header = ctk.CTkFrame(self, height=60, corner_radius=0, fg_color=theme.SURFACE)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(2, weight=1)

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(16, 10), pady=10, sticky="w")
        brand_image = self.logos.app_icon(32)
        self.brand_logo = tk.Label(
            brand, image=brand_image, bg=theme.SURFACE, bd=0,
        )
        # Keep a widget-local reference: LogoService's cache is an LRU, so an
        # evicted PhotoImage would otherwise be GC'd and blank this label.
        self.brand_logo.image = brand_image
        self.brand_logo.pack(side="left", padx=(0, 10))
        ctk.CTkLabel(
            brand, text="Aurora", font=theme.font(18, "bold"), text_color=theme.TEXT,
        ).pack(side="left")
        ctk.CTkLabel(
            brand, text="X", font=theme.font(18, "bold"), text_color=theme.ACCENT,
        ).pack(side="left")

        ctk.CTkFrame(header, width=1, height=28, fg_color=theme.BORDER).grid(
            row=0, column=1, padx=(4, 14),
        )

        now = ctk.CTkFrame(header, fg_color="transparent")
        now.grid(row=0, column=2, sticky="ew", padx=(0, 8), pady=8)
        now.grid_columnconfigure(1, weight=1)
        # Keep the label exactly the size of the 40 px artwork it displays;
        # a smaller box clips the right/bottom edge of channel logos and the
        # app icon instead of letting them sit cleanly in the header.
        self.header_logo = tk.Label(
            now, image="", width=40, height=40, bg=theme.SURFACE, bd=0,
            highlightthickness=0,
        )
        self.header_logo.grid(row=0, column=0, rowspan=2, padx=(0, 10))
        self.header_info = ctk.CTkFrame(now, fg_color="transparent")
        self.header_info.grid(row=0, column=1, rowspan=2, sticky="ew")
        self.header_info.grid_columnconfigure(0, weight=1)
        self.header_title = ElidedLabel(
            self.header_info, text="Nothing playing", font=theme.font(13, "bold"),
            text_color=theme.TEXT, height=20,
        )
        self.header_title.grid(row=0, column=0, sticky="ew")
        self.header_subtitle = ElidedLabel(
            self.header_info, text="Ready for playback", font=theme.font(10),
            text_color=theme.TEXT_MUTED, height=16,
        )
        self.header_subtitle.grid(row=1, column=0, sticky="ew")

        actions = ctk.CTkFrame(header, fg_color="transparent")
        actions.grid(row=0, column=3, padx=(0, 14), sticky="e")
        self.btn_mini = ctk.CTkButton(
            actions, text="Mini", image=icons["collapse"], compound="left",
            width=78, height=34, corner_radius=9, border_width=1, border_color=theme.BORDER,
            font=theme.font(11), fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._toggle_mini_mode,
        )
        self.btn_mini.pack(side="left", padx=(0, 6))
        Tooltip(self.btn_mini, "Mini player at the center of the screen (Ctrl+Shift+M)")
        self.btn_queue = ctk.CTkButton(
            actions, text="Queue", image=icons["playlist"], compound="left",
            width=88, height=34, corner_radius=9, border_width=1, border_color=theme.BORDER,
            font=theme.font(11), fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._open_queue,
        )
        self.btn_queue.pack(side="left", padx=(0, 6))
        Tooltip(self.btn_queue, "Show the playback queue (Up Next)")
        self.btn_copy = ctk.CTkButton(
            actions, text="Copy link", image=icons["copy"], compound="left",
            width=96, height=34, corner_radius=9, border_width=1, border_color=theme.BORDER,
            font=theme.font(11), fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._copy_link,
        )
        self.btn_copy.pack(side="left", padx=(0, 6))
        Tooltip(self.btn_copy, "Copy the current stream link")
        self.btn_favorite = ctk.CTkButton(
            actions, text="", image=icons["star_outline"], width=34, height=34,
            corner_radius=9, border_width=1, border_color=theme.BORDER,
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            command=self._toggle_favorite,
        )
        self.btn_favorite.pack(side="left", padx=(0, 8))
        Tooltip(self.btn_favorite, "Toggle favourite")
        self.btn_help = ctk.CTkButton(
            actions, text="?", width=34, height=34, corner_radius=9,
            border_width=1, border_color=theme.BORDER, font=theme.font(12, "bold"),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT,
            command=lambda: dialogs.ShortcutsDialog(self, _SHORTCUTS).show(),
        )
        self.btn_help.pack(side="left", padx=(0, 6))
        Tooltip(self.btn_help, "Keyboard shortcuts")
        self.btn_settings = ctk.CTkButton(
            actions, text="", image=icons["settings"], width=34, height=34,
            corner_radius=9, border_width=1, border_color=theme.BORDER,
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._open_settings,
        )
        self.btn_settings.pack(side="left")
        Tooltip(self.btn_settings, "Settings")
        self.header = header

    def _build_content(self, icons: dict, headless: bool) -> None:
        content = ctk.CTkFrame(self, fg_color="transparent")
        self.content = content
        content.grid(row=1, column=0, sticky="nsew", padx=12, pady=(10, 8))
        content.grid_rowconfigure(0, weight=1)
        content.grid_columnconfigure(0, weight=0)
        content.grid_columnconfigure(1, weight=1, minsize=260)
        content.grid_columnconfigure(2, weight=0)

        self.video_view = VideoView(content)
        self.video_view.apply_settings(self.settings)
        self.video_view.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
        self.video_view.configure(corner_radius=14, border_width=1, border_color=theme.BORDER)
        self.video_view.bind("<Double-Button-1>", lambda _e: self._toggle_player_fullscreen())
        self.video_view.surface.bind("<Double-Button-1>", lambda _e: self._toggle_player_fullscreen())

        try:
            if sys.platform.startswith("win"):
                icon_path = config.resource_dir() / "icons" / "app.ico"
                if icon_path.is_file():
                    self.iconbitmap(str(icon_path))
            elif os.name == "posix":
                icon_path = config.resource_dir() / "icons" / "app_posix.png"
                if icon_path.is_file():
                    self._window_icon = ImageTk.PhotoImage(file=icon_path)
                    self.iconphoto(False, self._window_icon)
        except Exception:  # noqa: BLE001 - a missing/bad icon must never stop the app
            log.debug("could not set the window icon", exc_info=True)

        try:
            self.engine = MpvEngine(
                self.video_view.window_id(),
                volume=self.settings.volume,
                muted=self.settings.muted,
                enable_ytdl=self.settings.enable_ytdl,
                youtube_quality=self.settings.youtube_quality,
                hardware_decoding=self.settings.hardware_decoding,
                speed=self.settings.playback_speed,
                audio_normalize=self.settings.audio_normalize,
                headless=headless,
            )
        except MpvEngineError as exc:
            dialogs.show_error(self, config.APP_NAME, str(exc))
            self.history.close()
            self.destroy()
            raise

        self.controller = PlayerController(
            self.engine, self.settings, self.history, now_playing=self.now_playing,
        )
        self.controller.subscribe(self._on_state_changed)

        nav = NavigationSidebar(content, on_select=self._select_section)
        nav.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        self.nav = nav

        tabs = LibrarySidebar(content)
        tabs.grid(row=0, column=2, sticky="ns")
        self.tabs = tabs
        self._tab_frames = {name: tabs.add_tab(name) for name, _glyph, _hint in SECTIONS}

        # Only build the Playlist tab at startup. Other tabs parse/scan/fetch
        # in their constructors, so creating them lazily on first click keeps
        # the app responsive and memory-light on slow, 4 GB machines.
        self._panels: dict[str, ctk.CTkFrame] = {}
        self._restoring_playlist = False
        self.playlist_panel = PlaylistPanel(
            self._tab_frames["Playlist"], self.controller, self.settings,
            self.tasks, self.history, self.logos, icons=icons,
            on_download_all=self._download_playlist_items,
            on_items_changed=self._save_playlist_state,
        )
        self.playlist_panel.grid(row=0, column=0, sticky="nsew")
        self._wire_list_view(self.playlist_panel)
        self._panels["Playlist"] = self.playlist_panel
        tabs.set("Playlist")
        nav.set_active("Playlist")
        self._restore_playlist()

    def _restore_playlist(self) -> None:
        state = load_playlist(self._playlist_state_path)
        if not state.items:
            return
        self._restoring_playlist = True
        try:
            self.playlist_panel.list_view.set_items(state.items)
        finally:
            self._restoring_playlist = False
        start = next(
            (index for index, item in enumerate(state.items) if item.uri == state.current_uri),
            0,
        )
        self.controller.queue.load(state.items, start=start)
        current = state.items[start]
        if (
            state.current_uri == current.uri
            and not current.is_stream
            and state.position > 1.0
        ):
            self.controller.set_resume(current.uri, state.position)

    def _on_root_configure(self, event) -> None:
        if getattr(event, "widget", None) is not self:
            return
        width = int(getattr(event, "width", 0) or 0)
        self._sync_nav_width(width)
        if self._mini_mode and not self._closing and width > 1:
            height = int(getattr(event, "height", 0) or 0)
            if height > 1:
                self._remember_mini_size(width, height)

    def _on_stage_configure(self, event=None) -> None:
        """Coalesce stage resizes before recomputing responsive artwork."""
        if self._closing:
            return
        view = getattr(self, "video_view", None)
        if event is not None and view is not None:
            # CTkFrame forwards bind() to its internal CTkCanvas, so the
            # Configure event's widget is the canvas rather than the frame.
            widget = getattr(event, "widget", None)
            if widget is not view and widget is not getattr(view, "_canvas", None):
                return
        if self._stage_resize_after is not None:
            return
        try:
            self._stage_resize_after = self.after_idle(self._apply_stage_art_size)
        except tk.TclError:
            self._stage_resize_after = None

    def _apply_stage_art_size(self) -> None:
        self._stage_resize_after = None
        if self._closing:
            return
        if (
            self._audio_art_size() != self._last_art_size
            or self._stage_cover_size() != self._last_cover_size
        ):
            self._refresh_video()

    def _remember_mini_size(self, width, height) -> None:
        """Clamp and persist the mini player's live size."""
        try:
            width, height = int(width), int(height)
        except (TypeError, ValueError):
            return
        if width <= 1 or height <= 1:
            return
        try:
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
        except tk.TclError:
            screen_w = screen_h = None
        width, height = clamp_mini_size(
            width, height, screen_w=screen_w, screen_h=screen_h,
        )
        if (width, height) == (
            self.settings.mini_width, self.settings.mini_height,
        ):
            return
        self.settings.mini_width = width
        self.settings.mini_height = height
        if self._closing or self._mini_save_after is not None:
            return
        try:
            self._mini_save_after = self.after(400, self._save_mini_size)
        except tk.TclError:
            self._mini_save_after = None

    def _save_mini_size(self) -> None:
        self._mini_save_after = None
        if self._closing:
            return
        if not self._settings_store.save():
            log.warning("Could not save mini player size")

    def _sync_nav_width(self, width: int) -> None:
        nav = getattr(self, "nav", None)
        if nav is None or self._closing or self._player_fullscreen or width <= 1:
            return
        compact = width < 1060
        if compact != self._nav_compact:
            self._nav_compact = compact
            nav.set_compact(compact)

    def _ensure_panel(self, name: str) -> ctk.CTkFrame | None:
        panel = self._panels.get(name)
        if panel is not None:
            return panel
        frame = self._tab_frames.get(name)
        if frame is None:
            return None
        icons = self._icons
        if name == "TV":
            panel = TVPanel(
                frame, self.controller, self.settings, self.tasks, self.history, self.logos,
                on_path_changed=lambda: self._settings_store.save(),
                on_add_to_playlist=self._add_to_playlist, epg=self.epg, icons=icons,
            )
            self.tv_panel = panel
        elif name == "Folder":
            panel = FolderPanel(
                frame, self.controller, self.settings, self.tasks, self.history, self.logos,
                icons=icons,
            )
            self.folder_panel = panel
        elif name == "Recent":
            panel = RecentPanel(frame, self.controller, self.history, self.logos, icons=icons)
            self.recent_panel = panel
        elif name == "Favorites":
            panel = FavoritesPanel(
                frame, self.controller, self.history, self.logos,
                tasks=self.tasks, icons=icons,
            )
            self.favorites_panel = panel
        elif name == "Watch Later":
            panel = WatchLaterPanel(
                frame, self.controller, self.history, self.logos,
                settings=self.settings, tasks=self.tasks,
                on_add_to_playlist=self._add_to_playlist,
                on_enable_ytdl=self._enable_youtube, icons=icons,
            )
            self.watch_later_panel = panel
        elif name == "Downloads":
            panel = DownloadsPanel(
                frame, self.controller, self.settings, self.history, self.logos,
                on_add_to_playlist=self._add_to_playlist, icons=icons,
                on_pause_download=self._toggle_pause_download,
                on_cancel_download=self._cancel_download,
                on_settings_changed=lambda: self._settings_store.save(),
            )
            self.downloads_panel = panel
            panel.update_progress({**self._download_jobs, **self._audio_jobs})
        elif name == "Radio":
            panel = RadioPanel(
                frame, self.controller, self.tasks, self.history, self.logos,
                settings=self.settings, on_add_to_playlist=self._add_to_playlist,
                on_settings_changed=lambda: self._settings_store.save(), icons=icons,
            )
            self.radio_panel = panel
        elif name == "YouTube":
            panel = YouTubePanel(
                frame, self.controller, self.settings, self.tasks, self.history, self.logos,
                on_add_to_playlist=self._add_to_playlist,
                on_enable_ytdl=self._enable_youtube,
                on_saved_changed=self._refresh_watch_later,
                on_download=self._download_items,
                on_download_playlists=self._download_playlists,
                on_save_later=self._save_for_later,
                on_settings_changed=lambda: self._settings_store.save(), icons=icons,
            )
            self.youtube_panel = panel
        else:
            return None
        panel.grid(row=0, column=0, sticky="nsew")
        self._wire_list_view(panel)
        self._panels[name] = panel
        return panel

    def _wire_list_view(self, panel) -> None:
        """Attach context-menu / keyboard batch actions to a panel's list."""
        list_view = getattr(panel, "list_view", None)
        if list_view is None:
            return
        list_view.on_favorite_changed = self._on_favorite_changed
        list_view.on_add_to_playlist = lambda items, p=panel: add_selected_to_playlist(p, items)
        list_view.on_add_to_favorites = lambda items, p=panel: add_selected_to_favorites(p, items)
        if callable(getattr(panel, "_remove_selected", None)):
            list_view.on_delete = lambda _items, p=panel: p._remove_selected()
        if callable(getattr(panel, "_reset_position", None)):
            list_view.on_reset_position = lambda items, p=panel: p._reset_position(items)
        list_view.on_save_later = self._save_for_later
        list_view.on_download = self._download_items
        list_view.on_download_playlists = self._download_playlists
        list_view.on_convert_to_audio = self._convert_items_to_audio
        if callable(getattr(panel, "_rename_selected", None)):
            list_view.on_rename = lambda items, p=panel: p._rename_selected(items)

    def _save_for_later(self, items) -> None:
        """Save stream/playlist links to Watch Later (or remove if all saved)."""
        if not items:
            return
        saved = {item.uri for item in self.history.saved_playlists()}
        new_uris = {item.uri for item in items}
        remove = new_uris <= saved
        for item in items:
            self.history.set_playlist_saved(item, not remove)
        watch_later = self._panels.get("Watch Later")
        if watch_later is not None:
            watch_later.refresh()
        verb = "Removed" if remove else "Saved"
        noun = "item" if len(items) == 1 else "items"
        self.header_subtitle.set_text(f"{verb} {len(items)} {noun} {'from' if remove else 'in'} Watch Later")
        self.header_subtitle.configure(text_color=theme.ACCENT)
        if self._copy_after is not None:
            try:
                self.after_cancel(self._copy_after)
            except tk.TclError:
                pass
        try:
            self._copy_after = self.after(2500, self._restore_header)
        except tk.TclError:
            self._copy_after = None

    def _refresh_watch_later(self) -> None:
        watch_later = self._panels.get("Watch Later")
        if watch_later is not None:
            watch_later.refresh()

    def _build_transport(self, icons: dict) -> None:
        self.control_bar = ControlBar(
            self, self.controller, icons, self.settings,
            on_fullscreen=self._toggle_player_fullscreen,
            history=self.history, on_favorite_changed=self._on_favorite_changed,
            logos=self.logos, show_now=False,
        )
        self.control_bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))

    def _build_mini_bar(self, icons: dict) -> None:
        """Compact transport docked inside the mini window, below the video.

        Being a normal child widget (rather than a floating toplevel) means it
        moves with the window natively — no separate window, no lag, no shape
        syncing and no square backing around rounded corners over the video.
        """
        from aurorax.ui.widgets import tool_button

        bar = ctk.CTkFrame(
            self, fg_color=theme.SURFACE_2, corner_radius=12,
            border_width=1, border_color=theme.BORDER,
        )
        self._mini_bar = bar
        bar.grid(row=2, column=0, sticky="ew", padx=8, pady=(8, 8))
        bar.grid_remove()
        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(expand=True)
        for icon, command in (
            ("volume_on", self.controller.toggle_mute),
            ("prev", self.controller.previous_track),
            ("play_dark", self.controller.toggle_pause),
            ("next", self.controller.next_track),
        ):
            button = tool_button(
                inner, icons, label="", icon=icon, command=command,
                width=32, height=30,
                tooltip_text={
                    "volume_on": "Mute / unmute",
                    "prev": "Previous", "next": "Next",
                }.get(icon, "Play / pause"),
            )
            if icon == "play_dark":
                self._mini_btn_play = button
            elif icon == "volume_on":
                self._mini_btn_mute = button
            button.pack(side="left", padx=(3, 3), pady=3)
        self._mini_btn_audio_only = tool_button(
            inner, icons, label="", icon="headset",
            command=self.controller.toggle_audio_only, width=32, height=30,
        )
        self._mini_audio_tooltip = Tooltip(self._mini_btn_audio_only, "Audio only")
        self._mini_btn_audio_only.pack(side="left", padx=(3, 3), pady=3)
        tool_button(
            inner, icons, label="", icon="expand", command=self._exit_mini_mode,
            width=32, height=30, tooltip_text="Restore the full window",
        ).pack(side="left", padx=(3, 3), pady=3)
        self.controller.subscribe(self._sync_mini_bar)

    def _sync_mini_bar(self) -> None:
        if self._mini_btn_play is None or self._closing:
            return
        playing = self.controller.status is PlaybackStatus.PLAYING
        override = self.controller.audio_only_override
        can_toggle = self.controller.can_toggle_audio_only
        if override:
            hint = "Back to video + audio" if can_toggle else "Back to video for the next item"
        elif can_toggle:
            hint = "Audio only (hide video)"
        else:
            hint = "Audio only (no video available)"
        self._mini_audio_tooltip.update(hint)
        try:
            self._mini_btn_play.configure(
                image=self._icons["pause_dark" if playing else "play_dark"]
            )
            if self._mini_btn_mute is not None:
                self._mini_btn_mute.configure(
                    image=self._icons["volume_off" if self.controller.muted else "volume_on"]
                )
            if self._mini_btn_audio_only is not None:
                self._mini_btn_audio_only.configure(
                    image=self._icons["video" if override else "headset"],
                    state="normal" if can_toggle else "disabled",
                    fg_color=theme.ACCENT_SOFT if override else theme.SURFACE_3,
                    hover_color=theme.ACCENT_SOFT_HOVER if override else theme.BORDER,
                )
        except tk.TclError:
            pass

    def _toggle_mini_mode(self) -> None:
        if self._mini_mode:
            self._exit_mini_mode()
        else:
            self._enter_mini_mode()

    def _mini_position(self, mini_w: int, mini_h: int) -> tuple[int, int]:
        """Centre the mini window on the virtual screen, clamped inside it."""
        try:
            self.update_idletasks()
            vx, vy = self.winfo_vrootx(), self.winfo_vrooty()
            vw, vh = self.winfo_vrootwidth(), self.winfo_vrootheight()
        except tk.TclError:
            return 0, 0
        if vw <= 1 or vh <= 1:
            vx = vy = 0
            try:
                vw, vh = self.winfo_screenwidth(), self.winfo_screenheight()
            except tk.TclError:
                return 0, 0
        x = int(vx) + max(0, (int(vw) - int(mini_w)) // 2)
        y = int(vy) + max(0, (int(vh) - int(mini_h)) // 2)
        return x, y

    def _enter_mini_mode(self) -> None:
        if self._player_fullscreen:
            self._exit_player_fullscreen()
        if self._mini_mode:
            return
        self._mini_mode = True
        self._mini_saved_geometry = self.geometry()
        self.header.grid_remove()
        self.nav.grid_remove()
        self.tabs.grid_remove()
        self.control_bar.grid_remove()
        self.content.grid_configure(padx=0, pady=0)
        self.content.grid_columnconfigure(0, weight=0, minsize=0)
        self.content.grid_columnconfigure(1, weight=1, minsize=0)
        self.content.grid_columnconfigure(2, weight=0, minsize=0)
        # Keep VideoView and mpv's surface mapped; just give it the whole window.
        self.video_view.grid_configure(column=0, columnspan=3, padx=0, sticky="nsew")
        self.video_view.configure(corner_radius=0, border_width=0)
        try:
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
        except tk.TclError:
            screen_w = screen_h = None
        mini_w, mini_h = clamp_mini_size(
            self.settings.mini_width, self.settings.mini_height,
            screen_w=screen_w, screen_h=screen_h,
        )
        self.settings.mini_width, self.settings.mini_height = mini_w, mini_h
        x, y = self._mini_position(mini_w, mini_h)
        self.minsize(MINI_MIN_WIDTH, MINI_MIN_HEIGHT)
        max_w = MINI_MAX_WIDTH if screen_w is None else max(
            MINI_MIN_WIDTH, min(MINI_MAX_WIDTH, int(screen_w))
        )
        max_h = MINI_MAX_HEIGHT if screen_h is None else max(
            MINI_MIN_HEIGHT, min(MINI_MAX_HEIGHT, int(screen_h))
        )
        self.maxsize(max_w, max_h)
        self.geometry(f"{mini_w}x{mini_h}+{x}+{y}")
        self.resizable(True, True)
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self._mini_bar.grid()
        self._sync_mini_bar()
        self.update_idletasks()
        self._refresh_video()

    def _exit_mini_mode(self) -> None:
        if not self._mini_mode:
            return
        self._mini_mode = False
        if self._mini_bar is not None:
            self._mini_bar.grid_remove()
        self.header.grid()
        self.nav.grid()
        self.tabs.grid()
        self.control_bar.grid()
        self.content.grid_configure(padx=12, pady=(10, 8))
        self.content.grid_columnconfigure(0, weight=0, minsize=0)
        self.content.grid_columnconfigure(1, weight=1, minsize=260)
        self.content.grid_columnconfigure(2, weight=0, minsize=0)
        self.video_view.grid_configure(column=1, columnspan=1, padx=(0, 10), sticky="nsew")
        self.video_view.configure(
            corner_radius=14, border_width=1, border_color=theme.BORDER,
        )
        self.minsize(880, 600)
        try:
            self.maxsize(self.winfo_screenwidth(), self.winfo_screenheight())
        except tk.TclError:
            pass
        self.resizable(True, True)
        try:
            self.attributes("-topmost", bool(self.settings.always_on_top))
        except tk.TclError:
            pass
        if self._mini_saved_geometry:
            self.geometry(self._mini_saved_geometry)
            self._mini_saved_geometry = None
        self.update_idletasks()
        self._refresh_video()
        self.after_idle(lambda: self._sync_nav_width(self.winfo_width()))

    # ------------------------------------------------------------------ state
    def _on_state_changed(self) -> None:
        current = self.controller.current
        error = self.controller.last_error
        header_key = (
            current, self.controller.status, error, self.controller.stream_title,
            self.controller.resume_notice,
        )
        if header_key != self._header_key:
            self._header_key = header_key
            self._refresh_header()
        visual_key = (current, self.controller.status, self.controller.audio_only, error)
        if visual_key != self._state_key:
            self._state_key = visual_key
            self._refresh_video()
        recent = self._panels.get("Recent")
        if recent is not None and self.tabs.get() == "Recent":
            recent.refresh()
        if error and error != self._shown_error:
            self._shown_error = error
            self.after(0, lambda message=error: self._show_playback_error(message))
        elif not error:
            self._shown_error = None

    def _refresh_header(self) -> None:
        current = self.controller.current
        error = self.controller.last_error
        stream_title = self.controller.stream_title
        self.title(f"{current.title} — {config.APP_NAME}" if current else config.APP_NAME)
        if current:
            group = current.group or ("LIVE STREAM" if current.is_stream else "LOCAL FILE")
            if error:
                self.header_title.set_text(current.title)
                self.header_subtitle.set_text("Playback error")
                self.header_subtitle.configure(text_color=theme.ERROR_TEXT)
            elif stream_title:
                # Radio/TV streams can report the current song or programme
                # through metadata; show it prominently with the channel name
                # and state underneath.
                self.header_title.set_text(stream_title)
                self.header_subtitle.set_text(
                    f"{current.title}  ·  {group}  ·  {self.controller.status.value.upper()}"
                )
                self.header_subtitle.configure(text_color=theme.TEXT_MUTED)
            else:
                self.header_title.set_text(current.title)
                self.header_subtitle.set_text(f"{group}  ·  {self.controller.status.value.upper()}")
                self.header_subtitle.configure(text_color=theme.TEXT_MUTED)
            notice = self.controller.resume_notice
            if notice and not error:
                self.header_subtitle.set_text(f"{self.header_subtitle.full_text}  ·  {notice}")
                self.header_subtitle.configure(text_color=theme.ACCENT)
            self.title(f"{stream_title or current.title} — {config.APP_NAME}")
            image = self.logos.photo(current, 40, lambda _p: self._refresh_header())
            self.header_logo.configure(image=image)
            self.header_logo.image = image
            self._set_header_favorite(self.history.is_favorite(current.uri))
        else:
            self.header_title.set_text("Nothing playing")
            self.header_subtitle.set_text("Ready for playback")
            self.header_subtitle.configure(text_color=theme.TEXT_MUTED)
            image = self.logos.app_icon(40)
            self.header_logo.configure(image=image)
            self.header_logo.image = image
            self._set_header_favorite(False)

    def _set_header_favorite(self, favourite: bool) -> None:
        self.btn_favorite.configure(
            image=self._icons["star_active" if favourite else "star_outline"],
            fg_color=theme.STAR if favourite else theme.SURFACE_2,
            hover_color=theme.STAR_HOVER if favourite else theme.SURFACE_3,
            border_color=theme.STAR if favourite else theme.BORDER,
        )

    def _audio_art_size(self) -> int:
        """Fixed small size for placeholder and animated GIF artwork."""
        view = getattr(self, "video_view", None)
        width = height = 0
        if view is not None:
            try:
                width, height = view.winfo_width(), view.winfo_height()
            except tk.TclError:
                width = height = 0
        return art_size_for_stage(
            width, height,
            fullscreen=self._player_fullscreen, mini=self._mini_mode,
        )

    def _stage_cover_size(self) -> tuple[int, int]:
        """Stage pixel size that real cover artwork is fitted inside."""
        view = getattr(self, "video_view", None)
        width = height = 0
        if view is not None:
            try:
                width, height = view.winfo_width(), view.winfo_height()
            except tk.TclError:
                width = height = 0
        return cover_size_for_stage(
            width, height,
            fullscreen=self._player_fullscreen, mini=self._mini_mode,
        )

    def _stage_cover_radius(self) -> int:
        view = getattr(self, "video_view", None)
        if view is None:
            return 0
        try:
            return max(0, int(view.cget("corner_radius") or 0))
        except (tk.TclError, TypeError, ValueError):
            return 0

    def _refresh_video(self) -> None:
        current = self.controller.current
        audio_active = (
            self.controller.audio_only and self.controller.status is not PlaybackStatus.STOPPED
        )
        has_cover = self.logos.has_artwork(current)
        art_size = self._audio_art_size()
        self._last_art_size = art_size
        cover_w, cover_h = self._stage_cover_size()
        self._last_cover_size = (cover_w, cover_h)
        self.video_view.set_art_max_size(art_size)
        # The animated visual is the fallback when audio has no cover art;
        # a real station/channel logo still wins.
        show_art = bool(
            audio_active and self.settings.show_audio_art
            and current is not None and not has_cover
        )
        cover_fill = False
        if current is not None and audio_active:
            if show_art:
                logo_image = None
            elif has_cover:
                # Radio station logos are small favicons: show them at their
                # native resolution rather than upscaling them to the stage.
                render = (
                    self.logos.native_photo if is_radio_stream(current)
                    else self.logos.cover_photo
                )
                logo_image = render(
                    current, cover_w, cover_h, self._stage_cover_radius(),
                    lambda _p: self._refresh_video(),
                    placeholder_size=art_size,
                )
                cover_fill = (
                    logo_image.width() == cover_w
                    and logo_image.height() == cover_h
                )
            else:
                logo_image = self.logos.photo_default(art_size)
        else:
            logo_image = None
        if logo_image is not None:
            self.video_view.show_logo(logo_image, fill=cover_fill)
            self.video_view.show_art(False)
            self.video_view.set_animating(False)
        else:
            self.video_view.show_logo(None)
            self.video_view.show_art(show_art)
            self.video_view.set_animating(
                show_art
                and self._app_focused
                and self.controller.status is PlaybackStatus.PLAYING
            )
        idle = (
            not audio_active
            and logo_image is None
            and not show_art
            and (
                current is None
                or self.controller.status is PlaybackStatus.STOPPED
            )
        )
        self.video_view.show_idle(idle, current.title if (idle and current is not None) else None)

    def _show_playback_error(self, message: str) -> None:
        item = self.controller.current
        reason = message.split(": ", 1)[-1]
        choice = dialogs.PlaybackErrorDialog(self, f"Can't play {item.title if item else 'media'}", reason).show()
        if choice == "retry":
            self.controller.play_current()
        elif choice == "next":
            self.controller.next_track()

    def _open_settings(self) -> None:
        changes = dialogs.SettingsDialog(self, settings=self.settings).show()
        if changes is None:
            return
        self._apply_settings_changes(changes)
        if not self._settings_store.save():
            dialogs.show_error(self, "Settings", "Could not write settings to disk.")

    def _apply_settings_changes(self, changes: dict) -> None:
        """Copy dialog values into live settings and apply their effects."""
        s = self.settings
        s.confirm_exit = bool(changes["confirm_exit"])
        s.confirm_clear_queue = bool(changes["confirm_clear_queue"])
        import_mode = changes.get("playlist_import_mode", s.playlist_import_mode)
        s.playlist_import_mode = import_mode if import_mode in ("append", "replace") else "append"
        s.scan_subfolders = bool(changes["scan_subfolders"])
        s.seek_step = max(1, min(120, int(changes["seek_step"])))
        s.seek_step_long = max(1, min(600, int(changes["seek_step_long"])))
        s.youtube_limit = max(1, min(100, int(changes["youtube_limit"])))
        mode = changes["youtube_search_mode"]
        s.youtube_search_mode = mode if mode in ("videos", "music", "playlists") else "videos"
        s.youtube_remember_query = bool(
            changes.get("youtube_remember_query", s.youtube_remember_query)
        )
        if not s.youtube_remember_query:
            s.youtube_last_query = ""
        quality = changes.get("youtube_quality", s.youtube_quality)
        from aurorax.services.ytdlp import normalize_youtube_quality
        quality = normalize_youtube_quality(quality)
        if quality != s.youtube_quality:
            self.controller.set_ytdl_quality(quality)
        else:
            s.youtube_quality = quality
        s.show_audio_art = bool(changes["show_audio_art"])
        s.always_on_top = bool(changes["always_on_top"])
        s.start_maximized = bool(changes["start_maximized"])
        s.remember_window_size = bool(changes["remember_window_size"])
        s.overlay_timeout_ms = max(800, min(15_000, int(changes["overlay_timeout_ms"])))
        s.overlay_opacity = max(40, min(100, int(changes["overlay_opacity"])))

        enable_ytdl = bool(changes["enable_ytdl"])
        if enable_ytdl != s.enable_ytdl:
            self.controller.set_ytdl_enabled(enable_ytdl)
        else:
            s.enable_ytdl = enable_ytdl
        speed = float(changes.get("playback_speed", s.playback_speed))
        if abs(speed - s.playback_speed) > 0.01:
            self.controller.set_speed(speed)
        else:
            s.playback_speed = speed
        normalize = bool(changes.get("audio_normalize", s.audio_normalize))
        if normalize != s.audio_normalize:
            self.controller.set_audio_normalize(normalize)
        else:
            s.audio_normalize = normalize
        s.resume_playback = bool(changes.get("resume_playback", s.resume_playback))
        s.download_dir = str(changes.get("download_dir", s.download_dir) or "").strip()
        s.download_quality_mode = changes.get("download_quality", s.download_quality_mode)
        if s.download_quality_mode not in ("ask", "youtube"):
            s.download_quality_mode = "ask"
        raw_mini_w = changes.get("mini_width", s.mini_width)
        raw_mini_h = changes.get("mini_height", s.mini_height)
        try:
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
        except tk.TclError:
            screen_w = screen_h = None
        mini_w, mini_h = clamp_mini_size(
            raw_mini_w, raw_mini_h, screen_w=screen_w, screen_h=screen_h,
        )
        mini_changed = (mini_w, mini_h) != (s.mini_width, s.mini_height)
        s.mini_width, s.mini_height = mini_w, mini_h
        if mini_changed and self._mini_mode and not self._closing:
            x, y = self._mini_position(mini_w, mini_h)
            self.geometry(f"{mini_w}x{mini_h}+{x}+{y}")
            self.update_idletasks()
        downloads = self._panels.get("Downloads")
        if downloads is not None:
            downloads.refresh()
        hardware = bool(changes["hardware_decoding"])
        if hardware != s.hardware_decoding:
            self.controller.set_hardware_decoding(hardware)
        else:
            s.hardware_decoding = hardware

        folder = self._panels.get("Folder")
        apply_folder = getattr(folder, "apply_settings", None)
        if callable(apply_folder):
            apply_folder(self.settings)
        youtube = self._panels.get("YouTube")
        apply_youtube = getattr(youtube, "apply_settings", None)
        if callable(apply_youtube):
            apply_youtube(self.settings)
        self._apply_window_preferences()
        self.video_view.apply_settings(self.settings)
        self._refresh_video()

        theme_mode = changes.get("theme_mode", s.theme_mode)
        if theme_mode in theme.THEME_MODES and theme_mode != s.theme_mode:
            self._apply_theme_mode(theme_mode)

    # ------------------------------------------------------------- appearance
    def _apply_theme_mode(self, mode: str) -> None:
        """Switch theme live without restarting playback."""
        if self._closing:
            return
        mode = mode if mode in theme.THEME_MODES else "dark"
        self.settings.theme_mode = mode
        if Tooltip._open is not None:
            Tooltip._open._hide()
        theme.apply_theme(mode, root=self)
        dialogs.clear_icon_cache()
        self._refresh_icons_for_theme()
        self.tabs.refresh_theme()
        nav = getattr(self, "nav", None)
        if nav is not None:
            nav.refresh_theme()
        self._refresh_header()
        self._refresh_video()
        control_bar = getattr(self, "control_bar", None)
        if control_bar is not None:
            control_bar.refresh()
        video_view = getattr(self, "video_view", None)
        if video_view is not None:
            video_view.refresh_control_bar()
        for panel in self._panels.values():
            list_view = getattr(panel, "list_view", None)
            request_paint = getattr(list_view, "_request_paint", None)
            if callable(request_paint):
                request_paint()
        self._schedule_theme_poll()

    def _refresh_icons_for_theme(self) -> None:
        """Regenerate tinted icons and swap existing image widgets in place."""
        old_icons = dict(self._icons)
        new_icons = load_icons()
        self._icons.update(new_icons)
        replacements = {
            id(old): new_icons[name]
            for name, old in old_icons.items()
            if name in new_icons
        }
        if not replacements:
            return

        def walk(widget) -> None:
            try:
                image = getattr(widget, "_image", None)
                replacement = replacements.get(id(image)) if image is not None else None
                if replacement is not None:
                    widget.configure(image=replacement)
                icon_name = getattr(widget, "_primary_icon_name", None)
                if icon_name:
                    base = new_icons.get(icon_name) or self._icons.get(icon_name)
                    if base is not None:
                        widget.configure(image=_tinted_icon(base, theme.ACCENT_FG))
                for child in widget.winfo_children():
                    walk(child)
            except tk.TclError:
                pass

        walk(self)

    def _schedule_theme_poll(self) -> None:
        if self._theme_poll_id is not None:
            try:
                self.after_cancel(self._theme_poll_id)
            except tk.TclError:
                pass
            self._theme_poll_id = None
        if self._closing or self.settings.theme_mode != "system":
            return
        try:
            self._theme_poll_id = self.after(_SYSTEM_THEME_POLL_MS, self._check_system_theme)
        except tk.TclError:
            self._theme_poll_id = None

    def _check_system_theme(self) -> None:
        self._theme_poll_id = None
        if self._closing:
            return
        if (
            self.settings.theme_mode == "system"
            and theme.resolve_theme("system") != theme.current_resolved()
        ):
            self._apply_theme_mode("system")
        else:
            self._schedule_theme_poll()

    def _copy_link(self) -> None:
        item = self.controller.current
        if item is None:
            dialogs.show_info(self, "Copy Link", "Nothing is playing right now.")
            return
        self.clipboard_clear()
        self.clipboard_append(item.uri)
        self.header_subtitle.set_text("Link copied to clipboard")
        self.header_subtitle.configure(text_color=theme.ACCENT)
        if self._copy_after is not None:
            try:
                self.after_cancel(self._copy_after)
            except tk.TclError:
                pass
        try:
            self._copy_after = self.after(2500, self._restore_header)
        except tk.TclError:
            self._copy_after = None

    def _restore_header(self) -> None:
        self._copy_after = None
        self._refresh_header()

    def _open_queue(self) -> None:
        dialog = getattr(self, "_queue_dialog", None)
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.lift()
                    dialog.focus_force()
                    return
            except tk.TclError:
                pass
        self._queue_dialog = QueueDialog(
            self, self.controller, self._icons, self.history, self.logos,
        )

    def _enable_youtube(self) -> None:
        """Turn on yt-dlp support from the YouTube tab and persist the choice."""
        if self.settings.enable_ytdl:
            return
        self.controller.set_ytdl_enabled(True)
        if not self._settings_store.save():
            dialogs.show_error(self, "Settings", "Could not write settings to disk.")

    # -------------------------------------------------------- audio conversion
    def _show_video_context_menu(self, x_root: int, y_root: int) -> None:
        """Right-click menu on the player stage (currently playing video)."""
        if self._closing:
            return
        current = self.controller.current
        entries: list[tuple[str | None, object]] = []
        if is_convertible_video_item(current):
            entries.append((
                "Convert to audio…",
                lambda item=current: self._convert_items_to_audio((item,)),
            ))
        if not entries:
            return
        menu = PopupMenu(self, entries, width=248)
        menu.show_at(int(x_root), int(y_root))

    def _convert_items_to_audio(self, items) -> None:
        """Ask for format/bitrate and queue video items for audio conversion."""
        if isinstance(items, MediaItem):
            items = (items,)
        candidates = tuple(
            item for item in (items or ()) if is_convertible_video_item(item)
        )
        if not candidates:
            return
        output_dir = audio_output_dir(self.settings.effective_download_dir)
        if not ffmpeg_executable():
            dialogs.show_error(
                self, "Convert to Audio",
                "ffmpeg was not found. Install ffmpeg and make sure it is on PATH.",
            )
            return
        if any(is_youtube_video_item(item) for item in candidates):
            if ytdlp_command() is None:
                dialogs.show_error(
                    self, "Convert to Audio",
                    "yt-dlp was not found — install it with: "
                    "pip install -r requirements.txt",
                )
                return
        title = candidates[0].title if len(candidates) == 1 else None
        options = dialogs.AudioConvertDialog(
            self, count=len(candidates), output_dir=output_dir,
            source_title=title,
        ).show()
        if options is None:
            return
        audio_format = normalize_audio_format(options.get("format"))
        bitrate = normalize_bitrate(audio_format, options.get("bitrate"))
        total = len(candidates)
        for index, item in enumerate(candidates, start=1):
            self._queue_audio_conversion(
                item, output_dir, audio_format, bitrate, index, total,
            )

    def _queue_audio_conversion(
        self, item, output_dir: Path, audio_format: str, bitrate: int,
        index: int, total: int,
    ) -> None:
        self._audio_seq += 1
        job_id = f"audio:{self._audio_seq}:{item.uri}"
        self._audio_queue.append({
            "job_id": job_id, "item": item, "output_dir": Path(output_dir),
            "format": audio_format, "bitrate": bitrate,
            "index": index, "total": total,
        })
        self._start_next_audio_conversion()
        self._sync_audio_progress()

    def _start_next_audio_conversion(self) -> None:
        if (
            self._closing
            or self._audio_active is not None
            or not self._audio_queue
        ):
            return
        task = self._audio_queue.popleft()
        item = task["item"]
        job_id = task["job_id"]
        index, total = task["index"], task["total"]
        audio_format = task["format"]
        bitrate = task["bitrate"]
        output_dir = task["output_dir"]
        fmt = format_for(audio_format)
        control = DownloadControl()
        self._audio_active = job_id
        self._audio_active_task = task
        self._audio_jobs[job_id] = {
            "title": item.title, "percent": 0.0,
            "index": index, "total": total, "control": control,
            "paused": False, "started": False, "cancelling": False,
            "format": fmt.key, "bitrate": bitrate,
            "audio": True,
        }
        self._sync_audio_progress()
        verb = "Converting"
        prefix = f"{verb} {index}/{total}: " if total > 1 else f"{verb}: "
        self._download_status(prefix + item.title)

        def on_progress(percent: float) -> None:
            self._audio_progress.put((job_id, percent))

        def work():
            if control.cancelled:
                raise ConversionCancelled("Conversion cancelled.")
            if control.interrupted:
                raise ConversionInterrupted("Conversion interrupted.")
            youtube = is_youtube_video_item(item)
            source = None
            if not youtube:
                source = local_path_from_uri(item.uri)
                if source is None:
                    raise AudioConversionError(
                        f"Not a local video file: {item.title}"
                    )
            # Preserve a thumbnail for the progress row and the finished
            # audio file without touching the source video.
            thumb_data = None
            try:
                thumb_data = source_thumbnail_bytes(
                    item, ffmpeg=ffmpeg_executable(),
                    fetch_youtube=fetch_thumbnail,
                )
            except Exception:  # noqa: BLE001 - decorative only
                thumb_data = None
            if thumb_data:
                self._audio_thumb_results.put((job_id, thumb_data))
            if control.cancelled:
                raise ConversionCancelled("Conversion cancelled.")
            if control.interrupted:
                raise ConversionInterrupted("Conversion interrupted.")
            if youtube:
                target = unique_output_path(output_dir, item.title, fmt.extension)
                template_name = target.stem.replace("%", "%%")
                template = str(target.parent / f"{template_name}.%(ext)s")
                result = download_youtube(
                    item.uri, output_dir, self.settings.youtube_quality,
                    kind="audio_only", audio_format=fmt.key,
                    audio_bitrate=bitrate, on_progress=on_progress,
                    control=control, output_template=template,
                )
            else:
                result = convert_to_audio(
                    source, output_dir, fmt.key, bitrate,
                    on_progress=on_progress, control=control,
                    output_stem=item.title or source.stem,
                )
            if thumb_data:
                store_thumbnail(Path(result).name, thumb_data)
            return result

        self.tasks.submit(
            work,
            lambda path: self._on_audio_done(path, job_id, item.title, index, total),
            lambda exc: self._on_audio_failed(exc, item.title, job_id),
        )

    def _on_audio_done(
        self, path, job_id: str, title: str, index: int, total: int,
    ) -> None:
        if self._closing:
            return
        if self._audio_active == job_id:
            self._audio_active = None
            self._audio_active_task = None
        self._audio_jobs.pop(job_id, None)
        self._sync_audio_progress()
        prefix = f"Converted {index}/{total}: " if total > 1 else "Converted: "
        self._download_status(f"{prefix}{Path(path).name} → Audio")
        downloads = self._panels.get("Downloads")
        if downloads is not None:
            downloads.refresh()
        self._start_next_audio_conversion()

    def _on_audio_failed(self, exc: Exception, title: str, job_id: str) -> None:
        if self._closing:
            return
        if isinstance(exc, (ConversionInterrupted, DownloadInterrupted)):
            return
        if isinstance(exc, (ConversionCancelled, DownloadCancelled)):
            self._on_audio_cancelled(job_id, title)
            return
        if self._audio_active == job_id:
            self._audio_active = None
            self._audio_active_task = None
        self._audio_jobs.pop(job_id, None)
        self._sync_audio_progress()
        self._download_status(f"Conversion failed: {title}")
        if isinstance(exc, (AudioConversionError, YtDlpError)):
            message = str(exc)
        else:
            message = f"Could not convert “{title}”: {exc}"
        dialogs.show_error(self, "Convert to Audio", message)
        self._start_next_audio_conversion()

    def _on_audio_cancelled(self, job_id: str, title: str) -> None:
        if self._audio_active == job_id:
            self._audio_active = None
            self._audio_active_task = None
        self._audio_jobs.pop(job_id, None)
        self._sync_audio_progress()
        self._download_status(f"Cancelled conversion: {title}")
        self._start_next_audio_conversion()

    def _cancel_audio_conversion(self, job_id: str) -> None:
        job = self._audio_jobs.get(job_id)
        if job is None or job.get("cancelling"):
            return
        job["cancelling"] = True
        control = job.get("control")
        if control is None:
            self._on_audio_cancelled(job_id, job["title"])
            return
        control.cancel()
        self._download_status(f"Cancelling conversion: {job['title']}")
        self._sync_audio_progress()

    def _drain_audio_progress(self) -> None:
        changed = False
        status = None
        while True:
            try:
                job_id, percent = self._audio_progress.get_nowait()
            except Empty:
                break
            job = self._audio_jobs.get(job_id)
            if job is None:
                continue
            job["percent"] = percent
            job["started"] = True
            changed = True
            if not job.get("paused") and not job.get("cancelling"):
                status = f"Converting: {job['title']} · {percent:.0f}%"
        while True:
            try:
                job_id, data = self._audio_thumb_results.get_nowait()
            except Empty:
                break
            job = self._audio_jobs.get(job_id)
            if job is None:
                continue
            thumb = self._make_thumbnail(data, (64, 36))
            if thumb is not None:
                job["thumbnail"] = thumb
                changed = True
        if changed:
            self._sync_audio_progress()
        if status is not None:
            self._download_status(status)

    def _sync_audio_progress(self) -> None:
        active = self._audio_jobs.get(self._audio_active or "")
        if active is not None:
            parts = []
            if active.get("cancelling"):
                parts.append("Cancelling…")
            else:
                control = active.get("control")
                paused = bool(control is not None and control.paused)
                active["paused"] = paused
                if paused:
                    parts.append("Paused")
                elif not active.get("started"):
                    parts.append("Converting…")
                fmt = active.get("format") or "mp3"
                bitrate = active.get("bitrate") or 0
                label = " → " + fmt.upper()
                if bitrate:
                    label += f" {bitrate} kbps"
                parts.append(label.strip())
                total = int(active.get("total", 1))
                if total > 1:
                    parts.append(f"{int(active.get('index', 1))} of {total}")
                queued = len(self._audio_queue)
                if queued:
                    parts.append(f"{queued} queued")
            active["detail"] = " · ".join(parts)
        downloads = self._panels.get("Downloads")
        if downloads is not None:
            downloads.update_progress({**self._download_jobs, **self._audio_jobs})

    def _cancel_audio_for_close(self) -> None:
        """Stop active conversion but keep completed audio files."""
        active_job = self._audio_jobs.get(self._audio_active or "")
        if active_job is not None:
            control = active_job.get("control")
            if not active_job.get("cancelling") and control is not None:
                try:
                    control.interrupt()
                except OSError:
                    pass
        self._audio_jobs.clear()
        self._audio_queue.clear()
        self._audio_active = None
        self._audio_active_task = None

    # -------------------------------------------------------------- downloads
    def _make_thumbnail(self, data: bytes, size: tuple[int, int]):
        """Turn JPEG/PNG bytes into a sharp, HiDPI-friendly CTkImage."""
        try:
            with Image.open(io.BytesIO(data)) as raw:
                image = raw.convert("RGB")
            # Keep up to 3x the display size as source so CustomTkinter can
            # downscale for HiDPI scaling instead of enlarging a tiny bitmap.
            limit = (max(1, int(size[0]) * 3), max(1, int(size[1]) * 3))
            if image.width > limit[0] or image.height > limit[1]:
                image = image.resize(limit, _LANCZOS)
            return ctk.CTkImage(light_image=image, dark_image=image, size=size)
        except Exception:  # noqa: BLE001 - decorative thumbnail only
            return None

    def _download_thumbnails(self, uri: str):
        """Return ``(large, small)`` CTkImages for the options dialog and progress row."""
        data = fetch_thumbnail(uri)
        if data is None:
            return None, None
        return (
            self._make_thumbnail(data, (160, 90)),
            self._make_thumbnail(data, (64, 36)),
        )

    def _choose_download_options(self, videos, *, title: str | None = None):
        """Ask for quality/kind when configured; returns ``None`` if cancelled."""
        quality = self.settings.youtube_quality
        kind = "video"
        if self.settings.download_quality_mode == "ask":
            if title is None:
                title = (
                    f"Download “{videos[0].title}”" if len(videos) == 1
                    else f"Download {len(videos)} videos"
                )
            large_thumb, small_thumb = self._download_thumbnails(videos[0].uri)
            options = dialogs.DownloadOptionsDialog(
                self, title, thumbnail=large_thumb,
            ).show()
            if options is None:
                return None
            quality, kind = options["quality"], options["kind"]
        else:
            small_thumb = None
        return quality, kind, small_thumb

    def _download_items(self, items) -> None:
        """Queue selected YouTube videos to download one at a time."""
        videos = tuple(
            item for item in items
            if is_youtube_url(item.uri) and not is_youtube_playlist_url(item.uri)
        )
        if not videos:
            return
        options = self._choose_download_options(videos)
        if options is None:
            return
        quality, kind, small_thumb = options
        overrides = self._download_folder_overrides or {}
        default_folder = self.settings.effective_download_dir
        for index, item in enumerate(videos, start=1):
            self._queue_download(
                item, overrides.get(item.uri, default_folder),
                quality, kind, index, len(videos),
                small_thumb if index == 1 else None,
            )

    def _playlist_download_folder(
        self, root: Path, title: str, taken: set[str],
    ) -> Path:
        """Choose a playlist-named folder inside the downloads root.

        Existing folders are reused when downloading the same playlist again;
        duplicate names within one batch (or a conflicting file) get `` (2)``,
        `` (3)`` and so on.
        """
        base = safe_folder_name(title, fallback="YouTube Playlist")
        candidate = root / base
        suffix = 2
        while (
            candidate.name.casefold() in taken
            or (candidate.exists() and not candidate.is_dir())
        ):
            candidate = root / f"{base} ({suffix})"
            suffix += 1
        taken.add(candidate.name.casefold())
        return candidate

    def _download_playlist_items(self, items) -> None:
        """Download all YouTube videos and playlists in the working Playlist."""
        playlists = tuple(
            item for item in items if is_youtube_playlist_url(item.uri)
        )
        videos = tuple(
            item for item in items
            if is_youtube_url(item.uri) and not is_youtube_playlist_url(item.uri)
        )
        if playlists:
            self._download_playlists(playlists)
        if videos:
            self._download_items(videos)

    def _download_playlists(self, items) -> None:
        """Expand playlist link(s), saving each into a playlist-named subfolder."""
        playlists = tuple(
            item for item in items if is_youtube_playlist_url(item.uri)
        )
        if not playlists:
            return
        noun = "playlist" if len(playlists) == 1 else "playlists"
        self._download_status(f"Loading {noun}…")

        def work():
            expanded = []
            for playlist in playlists:
                result = expand_youtube(playlist.uri)
                title = str(getattr(result, "title", "") or "").strip()
                generic = {"", "youtube", "youtube playlist", "playlist"}
                if title.casefold() in generic:
                    item_title = (playlist.title or "").strip()
                    if item_title.casefold() not in generic:
                        title = item_title
                expanded.append((
                    title or "YouTube Playlist", tuple(result.items),
                ))
            return tuple(expanded)

        def done(expanded) -> None:
            videos = tuple(
                video for _title, playlist_items in expanded
                for video in playlist_items
            )
            if not videos:
                self._download_status("Nothing to download from that playlist.")
                return
            root = self.settings.effective_download_dir
            taken: set[str] = set()
            folder_overrides: dict[str, Path] = {}
            for title, playlist_items in expanded:
                if not playlist_items:
                    continue
                folder = self._playlist_download_folder(root, title, taken)
                for item in playlist_items:
                    folder_overrides[item.uri] = folder
            # _download_items() asks for quality/kind once and queues the batch;
            # overrides route each video into its playlist's folder.
            self._download_folder_overrides = folder_overrides
            try:
                self._download_items(videos)
            finally:
                self._download_folder_overrides = None

        def failed(exc: Exception) -> None:
            message = (
                str(exc) if isinstance(exc, YtDlpError)
                else f"Could not read that playlist: {exc}"
            )
            self._download_status("Playlist download failed.")
            dialogs.show_error(self, "Download Playlist", message)

        self.tasks.submit(work, done, failed)

    def _queue_download(
        self, item, folder, quality: str, kind: str,
        index: int, total: int, thumb=None, *, resumed: bool = False,
    ) -> None:
        """Add a download to the FIFO queue and start it if nothing is active."""
        self._download_seq += 1
        self._download_queue.append({
            "job_id": f"{self._download_seq}:{item.uri}",
            "item": item, "folder": folder, "quality": quality, "kind": kind,
            "index": index, "total": total, "thumb": thumb, "resumed": resumed,
        })
        self._start_next_download()
        self._sync_download_progress()

    def _restore_download_queue(self, entries) -> None:
        """Re-queue downloads saved before the last close and resume them."""
        for entry in entries:
            item = MediaItem.from_uri(entry.url, entry.title)
            self._queue_download(
                item, entry.folder, entry.quality, entry.kind,
                entry.index, entry.total, None, resumed=entry.active,
            )

    def _download_state_entries(self) -> list[QueuedDownload]:
        """Current active + queued downloads in the order they should run."""
        tasks = []
        if self._download_active_task is not None:
            tasks.append((self._download_active_task, True))
        tasks.extend((task, False) for task in self._download_queue)
        entries = []
        for task, active in tasks:
            item = task.get("item")
            if item is None:
                continue
            entries.append(QueuedDownload(
                url=item.uri,
                title=item.title,
                folder=str(task.get("folder") or ""),
                quality=str(task.get("quality") or "720p"),
                kind=str(task.get("kind") or "video"),
                index=int(task.get("index") or 1),
                total=int(task.get("total") or 1),
                active=active,
            ))
        return [entry for entry in entries if entry.folder]

    def _save_download_queue_state(self) -> None:
        save_download_queue(self._download_queue_path, self._download_state_entries())

    def _start_next_download(self) -> None:
        """Start the next queued download if no download is currently running."""
        if self._download_active is not None or not self._download_queue:
            self._save_download_queue_state()
            return
        task = self._download_queue.popleft()
        item = task["item"]
        job_id = task["job_id"]
        index, total = task["index"], task["total"]
        self._download_active = job_id
        self._download_active_task = task
        self._download_jobs.clear()
        thumb = task.get("thumb")
        control = DownloadControl()
        self._download_jobs[job_id] = {
            "title": item.title, "percent": 0.0, "thumbnail": thumb,
            "index": index, "total": total, "control": control,
            "paused": False, "started": False,
        }
        if thumb is not None:
            self._download_thumbs[job_id] = thumb
        self._sync_download_progress()
        verb = "Resuming" if task.get("resumed") else "Downloading"
        prefix = f"{verb} {index}/{total}: " if total > 1 else f"{verb}: "
        self._download_status(prefix + item.title)
        self._save_download_queue_state()

        def work():
            if control.cancelled:
                raise DownloadCancelled("Download cancelled.")
            if thumb is None:
                data = fetch_thumbnail(item.uri)
                if data and not control.cancelled:
                    self._download_thumb_results.put((job_id, data))
            if control.cancelled:
                raise DownloadCancelled("Download cancelled.")

            def on_progress(percent: float) -> None:
                self._download_progress.put((job_id, percent))

            return download_youtube(
                item.uri, task["folder"], task["quality"],
                kind=task["kind"], on_progress=on_progress, control=control,
            )

        self.tasks.submit(
            work,
            lambda path: self._on_download_done(path, job_id, index, total),
            lambda exc: self._on_download_failed(exc, item.title, job_id),
        )

    def _toggle_pause_download(self, job_id: str) -> None:
        """Pause or resume the active download or audio conversion."""
        if job_id in self._audio_jobs:
            job = self._audio_jobs.get(job_id)
            if job is None or job.get("cancelling"):
                return
            control = job.get("control")
            if control is None:
                return
            if control.paused:
                control.resume()
                self._download_status(f"Resumed: {job['title']}")
            else:
                control.pause()
                self._download_status(f"Paused: {job['title']}")
            self._sync_audio_progress()
            return
        job = self._download_jobs.get(job_id)
        if job is None or job.get("cancelling"):
            return
        control = job.get("control")
        if control is None:
            return
        if control.paused:
            control.resume()
            self._download_status(f"Resumed: {job['title']}")
        else:
            control.pause()
            self._download_status(f"Paused: {job['title']}")
        self._sync_download_progress()

    def _cancel_download(self, job_id: str) -> None:
        """Cancel the active download or conversion (partial files cleaned up)."""
        if job_id in self._audio_jobs:
            self._cancel_audio_conversion(job_id)
            return
        job = self._download_jobs.get(job_id)
        if job is None or job.get("cancelling"):
            return
        job["cancelling"] = True
        control = job.get("control")
        if control is None:
            self._on_download_cancelled(job_id, job["title"])
            return
        control.cancel()
        self._download_status(f"Cancelling: {job['title']}")
        self._sync_download_progress()

    def _on_download_cancelled(self, job_id: str, title: str) -> None:
        if self._download_active == job_id:
            self._download_active = None
            self._download_active_task = None
        self._download_jobs.pop(job_id, None)
        self._download_thumbs.pop(job_id, None)
        self._sync_download_progress()
        self._download_status(f"Cancelled: {title}")
        self._start_next_download()

    def _on_download_done(self, path, job_id: str, index: int, total: int) -> None:
        if self._download_active == job_id:
            self._download_active = None
            self._download_active_task = None
        self._download_jobs.pop(job_id, None)
        self._download_thumbs.pop(job_id, None)
        self._sync_download_progress()
        prefix = f"Downloaded {index}/{total}: " if total > 1 else "Downloaded: "
        self._download_status(prefix + Path(path).name)
        downloads = self._panels.get("Downloads")
        if downloads is not None:
            downloads.refresh()
        self._start_next_download()

    def _on_download_failed(self, exc: Exception, title: str, job_id: str) -> None:
        if isinstance(exc, DownloadCancelled):
            self._on_download_cancelled(job_id, title)
            return
        if isinstance(exc, DownloadInterrupted):
            # _on_close already saved the queue and stopped the process.
            return
        if self._download_active == job_id:
            self._download_active = None
            self._download_active_task = None
        self._download_jobs.pop(job_id, None)
        self._download_thumbs.pop(job_id, None)
        self._sync_download_progress()
        message = (
            str(exc) if isinstance(exc, YtDlpError)
            else f"Could not download “{title}”: {exc}"
        )
        dialogs.show_error(self, "Download", message)
        if self._download_queue:
            self._start_next_download()
        else:
            self._save_download_queue_state()
            self._restore_header()

    def _sync_download_progress(self) -> None:
        active = self._download_jobs.get(self._download_active or "")
        if active is not None:
            parts = []
            if active.get("cancelling"):
                parts.append("Cancelling…")
            else:
                control = active.get("control")
                paused = bool(control is not None and control.paused)
                active["paused"] = paused
                if paused:
                    parts.append("Paused")
                elif not active.get("started"):
                    parts.append("Starting…")
                total = int(active.get("total", 1))
                if total > 1:
                    parts.append(f"{int(active.get('index', 1))} of {total}")
                queued = len(self._download_queue)
                if queued:
                    parts.append(f"{queued} queued")
            active["detail"] = " · ".join(parts)
        downloads = self._panels.get("Downloads")
        if downloads is not None:
            downloads.update_progress({**self._download_jobs, **self._audio_jobs})

    def _download_status(self, text: str) -> None:
        self.header_subtitle.set_text(text)
        self.header_subtitle.configure(text_color=theme.ACCENT)
        if self._copy_after is not None:
            try:
                self.after_cancel(self._copy_after)
            except tk.TclError:
                pass
        try:
            self._copy_after = self.after(2500, self._restore_header)
        except tk.TclError:
            self._copy_after = None

    def _drain_download_progress(self) -> None:
        changed = False
        status = None
        while True:
            try:
                job_id, percent = self._download_progress.get_nowait()
            except Empty:
                break
            job = self._download_jobs.get(job_id)
            if job is None:
                continue
            job["percent"] = percent
            job["started"] = True
            changed = True
            if not job.get("paused") and not job.get("cancelling"):
                status = f"Downloading: {job['title']} · {percent:.0f}%"
        while True:
            try:
                job_id, data = self._download_thumb_results.get_nowait()
            except Empty:
                break
            job = self._download_jobs.get(job_id)
            if job is None:
                continue
            thumb = self._make_thumbnail(data, (64, 36))
            if thumb is not None:
                job["thumbnail"] = thumb
                self._download_thumbs[job_id] = thumb
                changed = True
        if changed:
            self._sync_download_progress()
        if status is not None:
            self._download_status(status)

    def _add_to_playlist(self, items) -> int:
        panel = self._ensure_panel("Playlist")
        add_items = getattr(panel, "add_items", None)
        if not callable(add_items):
            return 0
        return add_items(items)

    # ----------------------------------------------------------- drag & drop
    def _load_tkdnd(self) -> bool:
        """Load the bundled tkdnd extension into this Tk interpreter."""
        try:
            from tkinterDnD.dnd import DnDWrapper
            from tkinterDnD.tk import _init_tkdnd
        except ImportError:
            return False
        try:
            _init_tkdnd(self)
            self._subst_format_dnd = DnDWrapper._subst_format_dnd
            self._subst_format_str_dnd = DnDWrapper._subst_format_str_dnd
            for name in (
                "_substitute_dnd", "_dnd_bind", "dnd_bind",
                "register_drop_target", "unregister_drop_target",
            ):
                setattr(self, name, getattr(DnDWrapper, name).__get__(self, type(self)))
            return True
        except Exception:  # noqa: BLE001 - drag & drop is optional
            log.debug("could not load tkdnd", exc_info=True)
            return False

    def _register_drop_target(self) -> None:
        """Accept files, M3U playlists and stream links dropped onto the window."""
        if self._dnd_available:
            try:
                self.register_drop_target("DND_Files DND_Text")
                self.dnd_bind("<<Drop:File>>", self._on_drop)
                self.dnd_bind("<<Drop:Text>>", self._on_drop)
                self.dnd_bind("<<DragEnter>>", self._on_drag_enter)
                self.dnd_bind("<<DropLeave>>", self._on_drag_leave)
                return
            except (tk.TclError, AttributeError):
                log.debug("tkdnd registration failed", exc_info=True)
        registered = False
        for kind in ("DND_FILES", "DND_TEXT"):
            try:
                self.drop_target_register(kind)
                registered = True
            except (tk.TclError, AttributeError):
                log.debug("drag-and-drop (%s) unavailable on this platform", kind)
        if registered:
            try:
                self.dnd_bind("<<Drop>>", self._on_drop)
                self.dnd_bind("<<DragEnter>>", self._on_drag_enter)
                self.dnd_bind("<<DragLeave>>", self._on_drag_leave)
            except (tk.TclError, AttributeError):
                log.debug("could not bind drag-and-drop events")

    def _on_drag_enter(self, _event=None) -> None:
        if self._closing:
            return
        try:
            self.tabs.configure(border_color=theme.ACCENT, border_width=2)
        except tk.TclError:
            pass

    def _on_drag_leave(self, _event=None) -> None:
        try:
            self.tabs.configure(border_color=theme.BORDER, border_width=1)
        except tk.TclError:
            pass

    @staticmethod
    def _decode_drop_entry(raw) -> list[str]:
        """Turn a dropped file URI / newline text into plain local paths or URLs."""
        value = str(raw).strip()
        if not value:
            return []
        parts = (
            [part.strip() for part in value.splitlines() if part.strip()]
            if "\n" in value or "\r" in value else [value]
        )
        decoded: list[str] = []
        for part in parts:
            if part.lower().startswith("file://"):
                parsed = urlparse(part)
                path = url2pathname(unquote(parsed.path))
                if parsed.netloc and parsed.netloc.lower() != "localhost":
                    path = f"//{parsed.netloc}{path}"
                part = path
            decoded.append(part)
        return decoded

    def _on_drop(self, event) -> None:
        self._on_drag_leave()
        try:
            raw_entries = self.tk.splitlist(event.data)
        except tk.TclError:
            raw_entries = [event.data]
        entries: list[str] = []
        for raw in raw_entries:
            entries.extend(self._decode_drop_entry(raw))
        items: list[MediaItem] = []
        for value in entries:
            if is_stream_uri(value):
                from aurorax.services.ytdlp import is_youtube_url
                if is_youtube_url(value) and self.settings.enable_ytdl:
                    self.playlist_panel._add_youtube(value)
                else:
                    items.append(MediaItem.from_uri(value, title=value))
                continue
            path = Path(value).expanduser()
            if path.suffix.lower() in PLAYLIST_EXTS and path.is_file():
                self._submit_dropped_playlist(path)
                continue
            if path.suffix.lower() in MEDIA_EXTS or path.is_file():
                items.append(MediaItem.from_path(path))
        if items:
            self.playlist_panel.add_items(items)
            self._select_section("Playlist")

    def _submit_dropped_playlist(self, path: Path) -> None:
        panel = getattr(self, "playlist_panel", None)
        if panel is not None:
            try:
                panel.status_label.configure(text=f"Importing {path.name}…")
            except tk.TclError:
                pass
        self.tasks.submit(
            lambda p=path: parse_m3u_file(p),
            lambda result, name=path.name: self._on_drop_imported(result, name),
            lambda exc, name=path.name: self._on_drop_import_failed(exc, name),
        )

    def _on_drop_imported(self, result, source: str | None = None) -> None:
        if result.items:
            self.playlist_panel.import_items(
                result.items, skipped=getattr(result, "skipped_count", 0),
            )
            self._select_section("Playlist")
        else:
            try:
                self.playlist_panel.status_label.configure(text="")
            except tk.TclError:
                pass
            dialogs.show_info(self, "Drop Playlist", "That playlist contained no playable entries.")

    def _on_drop_import_failed(self, exc: Exception, source: str | None = None) -> None:
        panel = getattr(self, "playlist_panel", None)
        if panel is not None:
            try:
                panel.status_label.configure(text="")
            except tk.TclError:
                pass
        dialogs.show_error(self, "Drop Playlist", f"Could not read that playlist: {exc}")

    def _on_favorite_changed(self) -> None:
        current = self.controller.current
        if current is not None:
            self._set_header_favorite(self.history.is_favorite(current.uri))
        control_bar = getattr(self, "control_bar", None)
        if control_bar is not None:
            control_bar.refresh()
        video_view = getattr(self, "video_view", None)
        if video_view is not None:
            video_view.refresh_control_bar()
        favorites = self._panels.get("Favorites")
        if favorites is not None:
            favorites.refresh()
        for panel in self._panels.values():
            list_view = getattr(panel, "list_view", None)
            if list_view is not None:
                list_view.refresh_favorites()

    def _toggle_favorite(self) -> None:
        current = self.controller.current
        if current is None:
            return
        self.history.set_favorite(current, not self.history.is_favorite(current.uri))
        self._on_favorite_changed()

    def _on_tab_changed(self) -> None:
        tab = self.tabs.get()
        if not tab:
            return
        nav = getattr(self, "nav", None)
        if nav is not None and nav.get() != tab:
            nav.set_active(tab)
        panel = self._ensure_panel(tab)
        if tab == "Recent" and panel is not None:
            panel.refresh()
        elif tab in ("Favorites", "Watch Later", "Downloads") and panel is not None:
            panel.refresh()

    def _select_section(self, name: str) -> None:
        if self._player_fullscreen:
            return
        if name != self.tabs.get():
            self.tabs.set(name)
            self._on_tab_changed()

    def _focus_search(self) -> None:
        tab = self.tabs.get()
        if not tab:
            return
        panel = self._ensure_panel(tab)
        list_view = getattr(panel, "list_view", None)
        if list_view is None:
            return
        focus_panel = getattr(panel, "focus_search", None)
        if callable(focus_panel):
            focus_panel()
        elif getattr(list_view, "search_entry", None) is not None:
            list_view.focus_search()
        else:
            entry = getattr(panel, "query", None)
            if entry is not None:
                entry.focus_set()

    # --------------------------------------------------- player full screen
    def _toggle_player_fullscreen(self) -> None:
        if self._mini_mode:
            self._exit_mini_mode()
        if self._player_fullscreen:
            self._exit_player_fullscreen()
        else:
            self._saved_geometry = self.geometry()
            self._player_fullscreen = True
            self.header.grid_remove()
            self.nav.grid_remove()
            self.tabs.grid_remove()
            self.control_bar.grid_remove()
            self.content.grid_configure(padx=0, pady=0)
            self.content.grid_columnconfigure(0, weight=0, minsize=0)
            self.content.grid_columnconfigure(1, weight=1, minsize=0)
            self.content.grid_columnconfigure(2, weight=0, minsize=0)
            # Keep VideoView and mpv's native child surface in grid throughout
            # the transition. Unmapping/reparenting the surface can make mpv
            # stop rendering when normal mode is restored.
            self.video_view.grid_configure(column=0, columnspan=3, padx=0, sticky="nsew")
            self.video_view.configure(corner_radius=0, border_width=0)
            self.attributes("-fullscreen", True)
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
            self.video_view.update_idletasks()
            self.after_idle(self._fit_fullscreen_player)
            self.video_view.set_fullscreen_controls(
                True, self.controller, self._icons, self._exit_player_fullscreen, self.settings,
                history=self.history, on_favorite_changed=self._on_favorite_changed,
                logos=self.logos,
            )
            overlay = getattr(self.video_view, "_overlay_window", None)
            if overlay is not None and overlay is not self._shortcut_overlay:
                self._bind_shortcut_keys(overlay)
                self._shortcut_overlay = overlay

    def _exit_player_fullscreen(self) -> None:
        if not self._player_fullscreen:
            return
        self._player_fullscreen = False
        self.video_view.set_fullscreen_controls(
            False, self.controller, self._icons, self._exit_player_fullscreen, self.settings,
            history=self.history, on_favorite_changed=self._on_favorite_changed,
            logos=self.logos,
        )
        self.attributes("-fullscreen", False)
        self.geometry(self._saved_geometry or "1000x600")
        self.header.grid()
        self.nav.grid()
        self.tabs.grid()
        self.control_bar.grid()
        self.content.grid_configure(padx=12, pady=(10, 8))
        self.content.grid_columnconfigure(0, weight=0, minsize=0)
        self.content.grid_columnconfigure(1, weight=1, minsize=260)
        self.content.grid_columnconfigure(2, weight=0, minsize=0)
        self.video_view.grid_configure(column=1, columnspan=1, padx=(0, 10), sticky="nsew")
        self.video_view.configure(corner_radius=14, border_width=1, border_color=theme.BORDER)
        self.video_view.update_idletasks()
        self.after_idle(self._fit_normal_player)
        self.after_idle(lambda: self._sync_nav_width(self.winfo_width()))

    def _fit_fullscreen_player(self) -> None:
        if not self._player_fullscreen or self._closing:
            return
        self.content.grid_columnconfigure(0, weight=0, minsize=0)
        self.content.grid_columnconfigure(1, weight=1, minsize=0)
        self.content.grid_columnconfigure(2, weight=0, minsize=0)
        self.content.grid_rowconfigure(0, weight=1, minsize=0)
        self.video_view.grid_configure(column=0, row=0, columnspan=3, rowspan=1,
                                       padx=0, pady=0, sticky="nsew")
        self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self._refresh_video()

    def _fit_normal_player(self) -> None:
        if self._player_fullscreen or self._closing:
            return
        self.content.grid_columnconfigure(0, weight=0, minsize=0)
        self.content.grid_columnconfigure(1, weight=1, minsize=260)
        self.content.grid_columnconfigure(2, weight=0, minsize=0)
        self.video_view.grid_configure(column=1, row=0, columnspan=1,
                                       padx=(0, 10), pady=0, sticky="nsew")
        self._refresh_video()

    # -------------------------------------------------------------- shortcuts
    @staticmethod
    def _is_text_input(widget) -> bool:
        current = widget
        while current is not None:
            try:
                if isinstance(current, (tk.Entry, tk.Text, ctk.CTkEntry, ctk.CTkTextbox)):
                    return True
                if current.winfo_class() in ("Entry", "TEntry", "Text", "Spinbox", "TCombobox"):
                    return True
                current = getattr(current, "master", None)
            except (tk.TclError, AttributeError):
                return False
        return False

    def _on_any_click(self, event) -> None:
        """Return focus to the window after clicking a non-input surface.

        Tk frames/canvases/buttons do not always take keyboard focus on click,
        leaving the search box focused; pressing F then typed into the search
        box instead of toggling full screen.
        """
        widget = getattr(event, "widget", None)
        if widget is None:
            return
        try:
            if widget.winfo_toplevel() is not self:
                return
        except (tk.TclError, AttributeError):
            return
        if self._is_text_input(widget):
            return
        try:
            self.after_idle(self._blur_stale_search)
        except tk.TclError:
            pass

    def _blur_stale_search(self) -> None:
        if self._closing:
            return
        try:
            focused = self.focus_get()
        except (tk.TclError, KeyError):
            # Tk can still name a destroyed file dialog (``__tk_filedialog``).
            return
        if focused is None or focused is self:
            return
        if self._is_text_input(focused):
            try:
                self.focus_set()
            except tk.TclError:
                pass

    def _bind_shortcuts(self) -> None:
        self.bind_all("<ButtonPress-1>", self._on_any_click, add="+")
        self.bind("<FocusIn>", self._on_focus_change, add="+")
        self.bind("<FocusOut>", self._on_focus_change, add="+")
        self._bind_shortcut_keys(self)

    def _bind_shortcut_keys(self, target) -> None:
        """Bind playback shortcuts on a toplevel that can own keyboard focus.

        Root bindings cover every child in the main window; the full-screen
        controls live in their own toplevel, so they need the same bindings.
        """
        target.bind("<space>", lambda e: self._key(e, self.controller.toggle_pause))
        target.bind("<Left>", lambda e: self._key(e, lambda: self.controller.seek_by(-self.settings.seek_step)))
        target.bind("<Right>", lambda e: self._key(e, lambda: self.controller.seek_by(self.settings.seek_step)))
        target.bind("<Shift-Left>", lambda e: self._key(e, lambda: self.controller.seek_by(-self.settings.seek_step_long)))
        target.bind("<Shift-Right>", lambda e: self._key(e, lambda: self.controller.seek_by(self.settings.seek_step_long)))
        target.bind("<Control-Up>", lambda e: self._key(e, lambda: self.controller.set_volume(self.controller.volume + 5)))
        target.bind("<Control-Down>", lambda e: self._key(e, lambda: self.controller.set_volume(self.controller.volume - 5)))
        target.bind("m", lambda e: self._key(e, self.controller.toggle_mute))
        target.bind("q", lambda e: self._key(e, self._open_queue))
        target.bind("Q", lambda e: self._key(e, self._open_queue))
        target.bind("f", lambda e: self._key(e, self._toggle_player_fullscreen))
        target.bind("F", lambda e: self._key(e, self._toggle_player_fullscreen))
        target.bind("<F11>", lambda _e: self._toggle_player_fullscreen())
        target.bind("<Escape>", lambda _e: self._exit_player_fullscreen())
        for index, (name, _glyph, _hint) in enumerate(SECTIONS, start=1):
            target.bind(f"<Alt-KeyPress-{index}>", lambda _e, n=name: self._select_section(n))
        target.bind("<Control-f>", lambda e: self._key(e, self._focus_search))
        target.bind("<Control-Shift-M>", lambda e: self._key(e, self._toggle_mini_mode))

    @classmethod
    def _key(cls, event, action) -> None:
        try:
            widget = event.widget.focus_get() if hasattr(event.widget, "focus_get") else None
        except (tk.TclError, KeyError):
            widget = None
        if widget is not None and cls._is_text_input(widget):
            return
        action()

    def _on_focus_change(self, _event=None) -> None:
        """Pause decorative animation while another app (Firefox) has focus."""
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
        try:
            self._focus_after = self.after(80, self._apply_focus_state)
        except tk.TclError:
            self._focus_after = None

    def _apply_focus_state(self) -> None:
        self._focus_after = None
        try:
            focused = self.focus_get() is not None
        except (tk.TclError, KeyError):
            # Stale Tk focus paths (e.g. a closed file dialog) are harmless.
            focused = True
        if focused == self._app_focused:
            return
        self._app_focused = focused
        if focused:
            self._refresh_video()
        else:
            self.video_view.set_animating(False)

    def _pump(self) -> None:
        self._pump_id = None
        if self._closing:
            return
        install_x_error_guard()
        self.controller.pump()
        self._on_state_changed()
        self._drain_download_progress()
        self._drain_audio_progress()
        try:
            self._pump_id = self.after(_PUMP_MS, self._pump)
        except tk.TclError:
            self._pump_id = None

    def _save_playlist_state(self) -> None:
        if getattr(self, "_restoring_playlist", False):
            return
        items = self.playlist_panel.list_view.items
        uris = {item.uri for item in items}
        current = self.controller.current
        in_playlist = current is not None and current.uri in uris
        saved = load_playlist(self._playlist_state_path)
        if in_playlist and not current.is_stream and self.controller.status is not PlaybackStatus.STOPPED:
            position = self.controller.position
        elif in_playlist and current.uri == saved.current_uri:
            position = saved.position  # keep the resume point while stopped
        else:
            position = 0.0
        save_playlist(
            self._playlist_state_path,
            items,
            current.uri if in_playlist else "",
            position,
        )

    # ------------------------------------------------------- error reporting
    def report_callback_exception(self, exc, val, tb) -> None:
        """Log exceptions raised inside Tk button/key callbacks.

        Tkinter catches callback errors and prints them to stderr by default;
        routing them through the logger puts the traceback into aurorax.log too.
        """
        log.error("Unhandled exception in Tkinter callback", exc_info=(exc, val, tb))

    def _cancel_downloads_for_close(self) -> None:
        """Stop downloads but preserve the queue and partial files to resume."""
        active_job = self._download_jobs.get(self._download_active or "")
        if active_job is not None:
            control = active_job.get("control")
            if active_job.get("cancelling") and control is not None and control.cancelled:
                # An explicit Cancel is still in flight: do not resume that job.
                self._download_active_task = None
            elif control is not None:
                control.interrupt()
        self._save_download_queue_state()
        self._download_jobs.clear()
        self._download_thumbs.clear()
        self._download_queue.clear()
        self._download_active = None
        self._download_active_task = None

    # ------------------------------------------------------------------ close
    def _on_close(self) -> None:
        if self._closing:
            return
        if self.settings.confirm_exit and self.controller.status is not PlaybackStatus.STOPPED:
            if not dialogs.ask_yes_no(self, config.APP_NAME, "Something is playing. Quit anyway?"):
                return
        self._closing = True
        self._cancel_downloads_for_close()
        self._cancel_audio_for_close()
        if self._mini_mode:
            try:
                self._remember_mini_size(
                    self.winfo_width(), self.winfo_height(),
                )
            except tk.TclError:
                pass
        # In full screen the window is the display size; remember the normal
        # window's geometry instead so the next launch isn't full-screen sized.
        # Likewise don't persist a maximized window's size, or every launch
        # would start with a near-fullscreen window.
        if self._player_fullscreen and self._saved_geometry:
            geometry = self._saved_geometry
        elif self._mini_mode and self._mini_saved_geometry:
            geometry = self._mini_saved_geometry
        else:
            geometry = self.geometry()
        try:
            window_state = self.state()
        except tk.TclError:
            window_state = "normal"
        try:
            # Tk reports "normal" for _NET_WM_STATE_MAXIMIZED windows under
            # Xfce/openbox; -zoomed reflects the real maximized state.
            maximized = bool(self.attributes("-zoomed"))
        except tk.TclError:
            maximized = False
        if maximized or window_state in ("zoomed", "iconic", "withdrawn"):
            geometry = None
        if self.settings.remember_window_size:
            match = re.match(r"(\d+)x(\d+)", geometry or "") if geometry else None
            if match:
                self.settings.window_width = int(match.group(1))
                self.settings.window_height = int(match.group(2))
        self._settings_store.save()
        self._save_playlist_state()
        if self._pump_id is not None:
            try:
                self.after_cancel(self._pump_id)
            except tk.TclError:
                pass
            self._pump_id = None
        for attr in ("_stage_resize_after", "_mini_save_after"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        if self._copy_after is not None:
            try:
                self.after_cancel(self._copy_after)
            except tk.TclError:
                pass
            self._copy_after = None
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
            self._focus_after = None
        if self._theme_poll_id is not None:
            try:
                self.after_cancel(self._theme_poll_id)
            except tk.TclError:
                pass
            self._theme_poll_id = None
        for panel in self._panels.values():
            list_view = getattr(panel, "list_view", None)
            if list_view is not None:
                list_view.shutdown()
        self.control_bar.shutdown()
        self.video_view.shutdown()
        self.tasks.close()
        self.controller.shutdown()
        self.history.close()
        self.destroy()
