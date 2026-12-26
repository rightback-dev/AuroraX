"""YouTube search & browsing: videos, music and playlists in one place."""
from __future__ import annotations

import logging
import tkinter as tk
from dataclasses import replace

import customtkinter as ctk

from aurorax.core.metadata import track_search_query
from aurorax.core.models import MediaItem, MediaKind, PlaybackStatus
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.services.ytdlp import (
    YtDlpError,
    expand_youtube,
    is_youtube_playlist_url,
    is_youtube_url,
    normalize_youtube_quality,
    search_youtube,
    search_youtube_playlists,
    ytdlp_command,
)
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import ElidedLabel, Tooltip, styled_entry, tool_button

log = logging.getLogger(__name__)

_MODE_BY_LABEL = {"Videos": "videos", "Music": "music", "Playlists": "playlists"}
_LABEL_BY_MODE = {value: label for label, value in _MODE_BY_LABEL.items()}
_QUALITY_BY_LABEL = {
    "360p": "360p", "480p": "480p", "720p": "720p", "1080p": "1080p", "Best": "best",
}
_LABEL_BY_QUALITY = {value: label for label, value in _QUALITY_BY_LABEL.items()}

def _elide(text: str, limit: int = 36) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class YouTubePanel(ctk.CTkFrame):
    def __init__(
        self,
        master,
        controller: PlayerController,
        settings: Settings,
        tasks: TaskRunner,
        history: HistoryStore,
        logos: LogoService,
        *,
        on_add_to_playlist=None,
        on_enable_ytdl=None,
        on_saved_changed=None,
        on_download=None,
        on_download_playlists=None,
        on_save_later=None,
        on_settings_changed=None,
        icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._settings = settings
        self._tasks = tasks
        self._history = history
        self._logos = logos
        self._on_add_to_playlist = on_add_to_playlist
        self._on_enable_ytdl = on_enable_ytdl
        self._on_saved_changed = on_saved_changed
        self._on_download = on_download
        self._on_download_playlists = on_download_playlists
        self._on_save_later = on_save_later
        self._on_settings_changed = on_settings_changed
        self._icons = icons or get_icons()
        self._mode = settings.youtube_search_mode if settings.youtube_search_mode in _MODE_BY_LABEL.values() else "videos"
        self._limit = self._clamp_limit(getattr(settings, "youtube_limit", 20))
        self._quality = normalize_youtube_quality(getattr(settings, "youtube_quality", None))
        self._search_seq = 0
        self._ytdl_available = ytdlp_command() is not None
        # View state: "results" (search/video list), "saved" (saved playlists)
        # or "playlist" (drilled into one playlist's videos).
        self._view = "results"
        self._current_playlist: MediaItem | None = None
        self._drill_return_view = "results"
        self._drill_return_items: tuple[MediaItem, ...] = ()
        self._drill_return_status = ""

        self.grid_rowconfigure(8, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # Row 0: search box (also accepts a pasted YouTube video/playlist URL).
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        toolbar.grid_columnconfigure(0, weight=1)
        self.search_entry = styled_entry(
            toolbar, placeholder_text="Search YouTube or paste a link…",
            height=34, font_size=12,
        )
        self.search_entry.grid(row=0, column=0, sticky="ew")
        self.search_entry.bind("<Return>", lambda _e: self._search())
        self.search_entry.bind("<KP_Enter>", lambda _e: self._search())
        self.search_entry.bind("<Escape>", self._on_escape)
        restored_query = ""
        cleared_stale_query = False
        if getattr(settings, "youtube_remember_query", True):
            restored_query = str(getattr(settings, "youtube_last_query", "") or "").strip()
        else:
            restored_query = ""
            if getattr(settings, "youtube_last_query", ""):
                settings.youtube_last_query = ""
                cleared_stale_query = True
        if restored_query:
            self.search_entry.insert(0, restored_query)
        self.btn_search = tool_button(
            toolbar, self._icons, label="Search", icon="search",
            command=self._search, kind="primary",
            tooltip_text="Search YouTube (Enter)", height=34,
        )
        self.btn_search.grid(row=0, column=1, padx=(5, 0))
        self.btn_current_track = tool_button(
            toolbar, self._icons, label="", icon="music",
            command=self._search_current_track, kind="secondary",
            tooltip_text="Search the song / track playing on radio, TV or audio",
            width=34, height=34,
        )
        self.btn_current_track.grid(row=0, column=2, padx=(5, 0))
        self.btn_clear = ctk.CTkButton(
            toolbar, text="✕", width=34, height=34, corner_radius=10,
            border_spacing=0, font=theme.font(10, "bold"), fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3, text_color=theme.TEXT_MUTED,
            command=self._clear,
        )
        self.btn_clear.grid(row=0, column=3, padx=(6, 0))
        Tooltip(self.btn_clear, "Clear search and results")

        # Row 1: search mode. The segmented control gets its own full-width
        # row so "Videos / Music / Playlists" is never clipped at 372 px.
        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        controls.grid_columnconfigure(0, weight=1)
        self.mode_switch = ctk.CTkSegmentedButton(
            controls, values=list(_MODE_BY_LABEL), command=self._on_mode_change,
            height=32, corner_radius=9, font=theme.font(11),
            fg_color=theme.SURFACE_2, selected_color=theme.ACCENT_SOFT,
            selected_hover_color=theme.ACCENT_SOFT_HOVER,
            unselected_color=theme.SURFACE_2,
            unselected_hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        )
        self.mode_switch.set(_LABEL_BY_MODE[self._mode])
        self.mode_switch.grid(row=0, column=0, sticky="ew")

        # Row 2: main playback and batch actions grouped together:
        # Play all, Add all, Add selected, Star.
        playback_actions = ctk.CTkFrame(self, fg_color="transparent")
        playback_actions.grid(row=2, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.btn_play_all = tool_button(
            playback_actions, self._icons, label="Play all", icon="play",
            command=self._play_all, kind="soft",
            tooltip_text="Play every result from the top", height=32,
        )
        self.btn_play_all.grid(row=0, column=0)
        self.btn_add = tool_button(
            playback_actions, self._icons, label="Add all", icon="add",
            command=self._add_all, kind="secondary",
            tooltip_text="Add all results to Playlist", height=32,
        )
        self.btn_add.grid(row=0, column=1, padx=(4, 0))
        self.btn_add_one = tool_button(
            playback_actions, self._icons, label="", icon="add",
            command=self._add_selected, kind="secondary",
            tooltip_text="Add selected item(s) to Playlist", width=32, height=32,
        )
        self.btn_add_one.grid(row=0, column=2, padx=(4, 0))
        self.btn_star = tool_button(
            playback_actions, self._icons, label="", icon="star",
            command=self._star_selected, kind="secondary",
            tooltip_text="Add selected item(s) to Favorites", width=32, height=32,
        )
        self.btn_star.grid(row=0, column=3, padx=(4, 0))
        self.btn_download = tool_button(
            playback_actions, self._icons, label="", icon="download",
            command=self._download_selected, kind="secondary",
            tooltip_text="Download selected video(s) or playlist(s)", width=32, height=32,
        )
        self.btn_download.grid(row=0, column=4, padx=(4, 0))

        # Row 3: result quantity stepper on the left, Copy and Refresh on the
        # right. The flexible spacer keeps them apart at the 372 px panel width.
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        actions.grid_columnconfigure(4, weight=1)
        ctk.CTkLabel(
            actions, text="Results", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=0, column=0, sticky="w", padx=(3, 3))
        self.btn_limit_minus = ctk.CTkButton(
            actions, text="−", width=28, height=30, corner_radius=9,
            font=theme.font(12, "bold"), fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3, text_color=theme.TEXT,
            command=lambda: self._step_limit(-1),
        )
        self.btn_limit_minus.grid(row=0, column=1)
        Tooltip(self.btn_limit_minus, "Fetch fewer results")
        self.limit_var = ctk.StringVar(value=str(self._limit))
        self.limit_entry = styled_entry(
            actions, width=42, height=30, font_size=11,
            justify="center", textvariable=self.limit_var,
        )
        self.limit_entry.grid(row=0, column=2, padx=(3, 3))
        self.limit_entry.bind("<Return>", lambda _e: self._commit_limit_entry())
        self.limit_entry.bind("<KP_Enter>", lambda _e: self._commit_limit_entry())
        self.limit_entry.bind("<FocusOut>", lambda _e: self._commit_limit_entry())
        Tooltip(self.limit_entry, "Number of results per search (1–100)")
        self.btn_limit_plus = ctk.CTkButton(
            actions, text="+", width=28, height=30, corner_radius=9,
            font=theme.font(12, "bold"), fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3, text_color=theme.TEXT,
            command=lambda: self._step_limit(1),
        )
        self.btn_limit_plus.grid(row=0, column=3)
        Tooltip(self.btn_limit_plus, "Fetch more results")
        self.btn_select_all = tool_button(
            actions, self._icons, label="", icon="select_all",
            command=self._select_all_rows, kind="secondary",
            width=32, height=30,
        )
        self._select_all_tooltip = Tooltip(
            self.btn_select_all, "Select all results",
        )
        self.btn_select_all._tooltip = self._select_all_tooltip
        self.btn_select_all.grid(row=0, column=5, sticky="e", padx=(0, 3))
        self.btn_watch_later = tool_button(
            actions, self._icons, label="", icon="bookmark",
            command=self._save_selected_for_later, kind="secondary",
            tooltip_text="Save selected item(s) to Watch Later", width=32, height=30,
        )
        self.btn_watch_later.grid(row=0, column=6)
        self.btn_copy = tool_button(
            actions, self._icons, label="", icon="copy",
            command=self._copy_selected, kind="secondary",
            tooltip_text="Copy selected YouTube link", width=32, height=30,
        )
        self.btn_copy.grid(row=0, column=7, padx=(3, 0))
        self.btn_refresh = tool_button(
            actions, self._icons, label="", icon="refresh",
            command=self._refresh_search, kind="secondary",
            tooltip_text="Refresh current YouTube search", width=32, height=30,
        )
        self.btn_refresh.grid(row=0, column=8, padx=(3, 0))
        # Row 4: playlist-only save toggle and saved-playlists view button.
        self.playlist_row = ctk.CTkFrame(self, fg_color="transparent")
        self.playlist_row.grid(row=4, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.btn_save_playlist = tool_button(
            self.playlist_row, self._icons, label="Save", icon="save",
            command=self._toggle_saved_playlist, kind="soft",
            tooltip_text="Save or remove the selected playlist", height=30,
        )
        self.btn_save_playlist.grid(row=0, column=0, sticky="w")
        self.btn_saved = tool_button(
            self.playlist_row, self._icons, label="Saved playlists", icon="playlist",
            command=self._show_saved_playlists, kind="secondary",
            tooltip_text="Show saved YouTube playlists", height=30,
        )
        self.btn_saved.grid(row=0, column=1, padx=(6, 0), sticky="w")

        # Row 5: playback quality for YouTube videos.
        quality_row = ctk.CTkFrame(self, fg_color="transparent")
        quality_row.grid(row=5, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        quality_row.grid_columnconfigure(1, weight=1)
        quality_label = ctk.CTkLabel(
            quality_row, text="Quality", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        )
        quality_label.grid(row=0, column=0, sticky="w", padx=(3, 6))
        Tooltip(quality_label, "YouTube playback quality; applies immediately")
        self.quality_switch = ctk.CTkSegmentedButton(
            quality_row, values=list(_QUALITY_BY_LABEL),
            command=self._on_quality_change, height=30, corner_radius=9,
            font=theme.font(10), fg_color=theme.SURFACE_2,
            selected_color=theme.ACCENT_SOFT, selected_hover_color=theme.ACCENT_SOFT_HOVER,
            unselected_color=theme.SURFACE_2, unselected_hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        )
        self.quality_switch.set(_LABEL_BY_QUALITY[self._quality])
        self.quality_switch.grid(row=0, column=1, sticky="ew")

        # Row 6: status line.
        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM,
            font=theme.font(10), height=18,
        )
        self.status_label.grid(row=6, column=0, sticky="ew", padx=12, pady=(0, 4))

        # Row 7: back button + breadcrumb while browsing one playlist.
        self.back_row = ctk.CTkFrame(self, fg_color="transparent")
        self.back_row.grid(row=7, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        self.back_row.grid_columnconfigure(1, weight=1)
        self.btn_back = tool_button(
            self.back_row, self._icons, label="Playlists", icon="back",
            command=self._back_to_playlists, kind="soft",
            tooltip_text="Back to playlists", height=28,
        )
        self.btn_back.grid(row=0, column=0, sticky="w")
        self.crumb_label = ElidedLabel(
            self.back_row, text="", anchor="w", font=theme.font(11, "bold"),
            text_color=theme.TEXT, height=26,
        )
        self.crumb_label.grid(row=0, column=1, sticky="ew", padx=(8, 4))
        self.back_row.grid_remove()

        # Row 8: results list (reuses the shared logo/favourite list).
        self.list_view = MediaListView(
            self, self._play_from,
            empty_text="Search YouTube or paste a link.",
            show_search=False, history=history, logos=logos,
            group_min_x=250, group_fraction=0.66,
            group_header="CHANNEL / LENGTH", show_header_count=False,
        )
        self.list_view.grid(row=8, column=0, sticky="nsew")
        self.list_view.on_selection_changed = self._on_list_selection

        self._set_results(())
        self._update_mode_controls()
        if self._mode == "playlists":
            self._show_saved_playlists(clear_query=False, update_status=True)
        else:
            self._set_status(self._default_status())
        controller.subscribe(self._sync_playing_row)
        self.bind("<Destroy>", self._on_destroy, add="+")
        if cleared_stale_query:
            self._settings_changed()

    # ------------------------------------------------------------- public API
    def _settings_changed(self) -> None:
        if callable(self._on_settings_changed):
            self._on_settings_changed()

    def focus_search(self) -> None:
        self.search_entry.focus_set()
        self.search_entry.icursor("end")

    def apply_settings(self, settings=None) -> None:
        """Adopt defaults changed in Settings (category, limit and quality)."""
        if settings is not None:
            self._settings = settings
        if (
            not getattr(self._settings, "youtube_remember_query", True)
            and self._settings.youtube_last_query
        ):
            self._settings.youtube_last_query = ""
            self._settings_changed()
        mode = self._settings.youtube_search_mode
        if mode in _MODE_BY_LABEL.values() and mode != self._mode:
            self._apply_mode(mode, persist=False)
        limit = self._clamp_limit(getattr(self._settings, "youtube_limit", self._limit))
        if limit != self._limit:
            self._limit = limit
            self._set_limit_text(limit)
        quality = normalize_youtube_quality(
            getattr(self._settings, "youtube_quality", self._quality)
        )
        if quality != self._quality:
            self._quality = quality
            try:
                self.quality_switch.set(_LABEL_BY_QUALITY[quality])
            except tk.TclError:
                pass
        self._ytdl_available = ytdlp_command() is not None
        try:
            if not self.list_view.items:
                self._set_status(self._default_status())
        except tk.TclError:
            pass

    def refresh_saved(self) -> None:
        """Re-read saved playlists (e.g. after Watch Later removed one)."""
        if self._mode == "playlists" and self._view == "saved":
            self._show_saved_playlists(clear_query=False, update_status=True)
        else:
            self._update_save_button()

    def _play_from(self, index: int) -> None:
        items = self.list_view.items
        if not (0 <= index < len(items)):
            return
        item = items[index]
        if (
            self._mode == "playlists"
            and self._view != "playlist"
            and is_youtube_playlist_url(item.uri)
        ):
            self._open_playlist(item)
            return
        self._c.play_items(items, start=index)

    def _sync_playing_row(self) -> None:
        self.list_view.set_current_item(self._c.current)

    # --------------------------------------------------------------- controls
    def _set_status(self, text: str) -> None:
        try:
            self.status_label.configure(text=text)
        except tk.TclError:
            pass

    def _set_empty_text(self, text: str) -> None:
        self.list_view.set_empty_text(text)

    def _set_group_header(self, text: str) -> None:
        self.list_view.set_group_header(text)

    def _set_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        try:
            self.btn_play_all.configure(state=state)
            self.btn_add_one.configure(state=state)
            self.btn_add.configure(state=state)
            self.btn_download.configure(state=state)
            self.btn_select_all.configure(state=state)
            self.btn_watch_later.configure(state=state)
            self.btn_copy.configure(state=state)
            self.btn_refresh.configure(state="normal" if self.search_entry.get().strip() else state)
        except tk.TclError:
            pass
        self._update_save_button(enabled)

    def _set_results(self, items) -> None:
        self.list_view.set_items(items)
        self._set_actions_enabled(bool(items))
        self._refresh_select_all_tooltip()

    def _default_status(self) -> str:
        if not self._ytdl_available:
            return "yt-dlp was not found — install it with: pip install yt-dlp"
        if not self._settings.enable_ytdl:
            return "YouTube support is off — search to turn it on."
        if self._mode == "playlists":
            return ""
        return ""

    def _saved_youtube_playlists(self) -> tuple[MediaItem, ...]:
        try:
            saved = self._history.saved_playlists()
        except Exception:  # noqa: BLE001 - a broken DB must not break the panel
            log.debug("could not read saved playlists", exc_info=True)
            return ()
        return tuple(item for item in saved if is_youtube_playlist_url(item.uri))

    def _playlist_target(self) -> MediaItem | None:
        """Playlist row relevant to Save / Play all / Add all in playlists view."""
        if self._mode != "playlists":
            return None
        if self._view == "playlist":
            return self._current_playlist
        for item in self.list_view.selected_items():
            if is_youtube_playlist_url(item.uri):
                return item
        for item in self.list_view.items:
            if is_youtube_playlist_url(item.uri):
                return item
        return None

    def _update_save_button(self, enabled: bool | None = None) -> None:
        if not hasattr(self, "btn_save_playlist"):
            return
        target = self._playlist_target()
        has_items = bool(self.list_view.items) if hasattr(self, "list_view") else False
        if enabled is None:
            enabled = has_items
        if self._mode != "playlists" or not enabled or target is None:
            label, state = "Save", "disabled"
        else:
            try:
                saved = self._history.is_playlist_saved(target.uri)
            except Exception:  # noqa: BLE001
                saved = False
            label, state = ("Saved" if saved else "Save"), "normal"
        try:
            self.btn_save_playlist.configure(text=label, state=state)
        except tk.TclError:
            pass

    def _on_list_selection(self) -> None:
        self._update_save_button()
        self._refresh_select_all_tooltip()

    def _all_results_selected(self) -> bool:
        count = len(self.list_view.items)
        if not count:
            return False
        selected = getattr(self.list_view, "_selected_set", ())
        return len(selected) >= count and all(0 <= index < count for index in selected)

    def _refresh_select_all_tooltip(self) -> None:
        tooltip = getattr(self, "_select_all_tooltip", None)
        if tooltip is None:
            return
        tooltip.update(
            "Deselect all results" if self._all_results_selected()
            else "Select all results"
        )

    def _update_mode_controls(self) -> None:
        show_playlists = self._mode == "playlists"
        try:
            if show_playlists:
                self.playlist_row.grid()
            else:
                self.playlist_row.grid_remove()
        except tk.TclError:
            pass
        self._update_save_button()

    def _update_back_bar(self) -> None:
        if self._view == "playlist" and self._current_playlist is not None:
            title = self._current_playlist.title or "Playlist"
            group = self._current_playlist.group or ""
            self.crumb_label.set_text(f"{title} · {group}" if group else title)
            try:
                self.back_row.grid()
            except tk.TclError:
                pass
        else:
            self.crumb_label.set_text("")
            try:
                self.back_row.grid_remove()
            except tk.TclError:
                pass

    def _on_escape(self, _event=None):
        if (
            self.search_entry.get().strip()
            or (self._view == "playlist" and self.list_view.items)
            or (self._view == "results" and self.list_view.items)
        ):
            self._clear()
        else:
            try:
                self.winfo_toplevel().focus_set()
            except tk.TclError:
                pass
        return "break"

    def _clear_search_entry(self) -> None:
        # Deleting while CTkEntry only shows its placeholder would wipe the
        # placeholder itself; get() returns "" in that state.
        try:
            if self.search_entry.get():
                self.search_entry.delete(0, "end")
        except tk.TclError:
            pass

    def _clear(self) -> None:
        self._search_seq += 1  # ignore any in-flight search result
        self._clear_search_entry()
        if self._settings.youtube_last_query:
            self._settings.youtube_last_query = ""
            self._settings_changed()
        self._current_playlist = None
        self._view = "results"
        self._update_back_bar()
        if self._mode == "playlists":
            self._show_saved_playlists(clear_query=False, update_status=True)
        else:
            self._set_empty_text("Search YouTube or paste a link.")
            self._set_group_header("CHANNEL / LENGTH")
            self._set_results(())
            self._set_status(self._default_status())
        self.search_entry.focus_set()

    @staticmethod
    def _clamp_limit(value) -> int:
        try:
            limit = int(value)
        except (TypeError, ValueError):
            limit = 20
        return max(1, min(100, limit))

    def _set_limit_text(self, limit: int) -> None:
        try:
            self.limit_var.set(str(limit))
        except tk.TclError:
            pass

    def _typed_limit(self) -> int | None:
        raw = self.limit_var.get().strip()
        if not raw.isdigit():
            return None
        return self._clamp_limit(int(raw))

    def _apply_limit(self, value: int) -> None:
        limit = self._clamp_limit(value)
        if limit != self._settings.youtube_limit:
            self._settings.youtube_limit = limit
            self._settings_changed()
        if limit == self._limit:
            self._set_limit_text(limit)
            return
        self._limit = limit
        self._set_limit_text(limit)
        query = self.search_entry.get().strip()
        if query and not is_youtube_url(query):
            self._search()

    def _step_limit(self, delta: int) -> None:
        base = self._typed_limit()
        if base is None:
            base = self._limit
        self._apply_limit(base + delta)

    def _commit_limit_entry(self) -> None:
        limit = self._typed_limit()
        if limit is None:
            self._set_limit_text(self._limit)
            return
        self._apply_limit(limit)

    def _on_quality_change(self, value: str) -> None:
        quality = _QUALITY_BY_LABEL.get(value, "720p")
        if quality == self._quality:
            return
        self._c.set_ytdl_quality(quality)
        self._settings.youtube_quality = quality
        self._settings_changed()
        self._quality = quality
        self._set_status(f"Video quality set to {value}.")

    def _on_mode_change(self, value: str) -> None:
        mode = _MODE_BY_LABEL.get(value, "videos")
        self._apply_mode(mode, persist=True)

    def _apply_mode(self, mode: str, *, persist: bool) -> None:
        if mode not in _MODE_BY_LABEL.values() or mode == self._mode:
            self._update_mode_controls()
            return
        self._mode = mode
        if persist:
            self._settings.youtube_search_mode = mode
            self._settings_changed()
        try:
            self.mode_switch.set(_LABEL_BY_MODE[mode])
        except tk.TclError:
            pass
        self._search_seq += 1
        self._current_playlist = None
        self._view = "results"
        self._update_back_bar()
        self._update_mode_controls()
        query = self.search_entry.get().strip()
        if mode == "playlists":
            self._set_empty_text("Search YouTube for playlists, or paste a playlist link.")
            self._set_group_header("CHANNEL / VIDEOS")
            if query and not is_youtube_url(query):
                self._search()
            else:
                self._show_saved_playlists(clear_query=False, update_status=True)
        else:
            self._set_empty_text("Search YouTube or paste a link.")
            self._set_group_header("CHANNEL / LENGTH")
            if query and not is_youtube_url(query):
                self._search()
            else:
                self._set_results(())
                self._set_status(self._default_status())

    def _ensure_ytdl_enabled(self) -> bool:
        if ytdlp_command() is None:
            self._ytdl_available = False
            self._set_status(self._default_status())
            dialogs.show_error(
                self, "yt-dlp Not Found",
                "YouTube support needs yt-dlp, which was not found on this system.\n\n"
                "Install it with: pip install -r requirements.txt (or pip install yt-dlp), "
                "then restart AuroraX.",
            )
            return False
        self._ytdl_available = True
        if self._settings.enable_ytdl:
            return True
        if not callable(self._on_enable_ytdl):
            dialogs.show_error(
                self, "YouTube",
                "YouTube support is turned off. Turn on 'YouTube & streaming links' in Settings first.",
            )
            return False
        choice = dialogs.MessageDialog(
            self, "Enable YouTube",
            "Searching and playing YouTube needs yt-dlp. Turn on YouTube support now?",
            kind="question", icon="youtube",
            choices=[("Cancel", "cancel"), ("Enable YouTube", "enable")],
        ).show()
        if choice != "enable":
            return False
        self._on_enable_ytdl()
        if not self._settings.enable_ytdl:
            return False
        self._set_status("")
        return True

    # ---------------------------------------------------------------- actions
    def _current_track_query(self) -> str:
        """YouTube query for the radio/audio track currently playing, if any."""
        if self._c.status is PlaybackStatus.STOPPED:
            return ""
        current = self._c.current
        if current is None:
            return ""
        return track_search_query(
            self._c.stream_title,
            current.title,
            is_audio=current.kind is MediaKind.AUDIO or self._c.audio_only,
        )

    def _search_current_track(self) -> None:
        if self._c.current is None or self._c.status is PlaybackStatus.STOPPED:
            self._set_status("Nothing is playing — start a radio, TV or audio track first.")
            return
        query = self._current_track_query()
        if not query:
            self._set_status("No song information is available for what is playing yet.")
            return
        self._clear_search_entry()
        self.search_entry.insert(0, query)
        self._search()

    def _search(self) -> None:
        query = self.search_entry.get().strip()
        if not query:
            self._set_status("Type something to search for, or paste a YouTube link.")
            self.search_entry.focus_set()
            return
        remembered = (
            query[:200] if getattr(self._settings, "youtube_remember_query", True) else ""
        )
        if remembered != self._settings.youtube_last_query:
            self._settings.youtube_last_query = remembered
            self._settings_changed()
        if is_youtube_url(query):
            if is_youtube_playlist_url(query) and self._mode == "playlists":
                item = MediaItem.from_uri(query, title="YouTube playlist")
                self._open_playlist(item, from_url=True)
                return
            self._exit_drill_state()
            self._load_url(query)
            return
        if not self._ensure_ytdl_enabled():
            return
        self._exit_drill_state()
        self._view = "results"
        self._search_seq += 1
        seq = self._search_seq
        mode = self._mode
        self._set_results(())
        if mode == "playlists":
            self._set_empty_text("Search YouTube for playlists, or paste a playlist link.")
            self._set_group_header("CHANNEL / VIDEOS")
            self._set_status("Searching YouTube · Playlists…")
            self._tasks.submit(
                lambda: search_youtube_playlists(query, limit=self._limit),
                lambda result: self._on_playlist_search_loaded(result, seq),
                lambda exc: self._on_search_failed(exc, seq),
            )
            return
        self._set_empty_text("Search YouTube or paste a link.")
        self._set_group_header("CHANNEL / LENGTH")
        self._set_status(f"Searching YouTube · {_LABEL_BY_MODE[mode]}…")
        self._tasks.submit(
            lambda: search_youtube(query, mode=mode, limit=self._limit),
            lambda result: self._on_search_loaded(result, seq),
            lambda exc: self._on_search_failed(exc, seq),
        )

    def _load_url(self, url: str) -> None:
        if not self._ensure_ytdl_enabled():
            return
        self._view = "results"
        self._current_playlist = None
        self._update_back_bar()
        self._update_mode_controls()
        self._search_seq += 1
        seq = self._search_seq
        self._set_results(())
        self._set_status("Loading YouTube link…")
        self._tasks.submit(
            lambda: expand_youtube(url),
            lambda result: self._on_url_loaded(result, seq),
            lambda exc: self._on_url_failed(exc, seq),
        )

    def _copy_selected(self) -> None:
        items = self.list_view.items
        if not items:
            return
        index = self.list_view.selected_index()
        item = items[index] if index is not None and 0 <= index < len(items) else items[0]
        try:
            top = self.winfo_toplevel()
            top.clipboard_clear()
            top.clipboard_append(item.uri)
            top.update_idletasks()
        except tk.TclError:
            dialogs.show_error(self, "Copy Link", "The YouTube link could not be copied to the clipboard.")
            return
        self._set_status(f"Copied: {_elide(item.title)}")

    def _refresh_search(self) -> None:
        query = self.search_entry.get().strip()
        if query:
            self._search()
        elif self._mode == "playlists":
            self._show_saved_playlists(clear_query=False, update_status=True)
        else:
            self._set_status(self._default_status())

    def _play_all(self) -> None:
        items = self.list_view.items
        if not items:
            return
        if self._mode == "playlists" and self._view != "playlist":
            target = self._playlist_target()
            if target is not None:
                self._open_playlist(target, autoplay=True)
            return
        self._c.play_items(items, start=0)
        if self._mode == "playlists" and self._view == "playlist":
            self._set_status(f"Playing {len(items)} video(s) from the playlist.")
        else:
            self._set_status(f"Playing {len(items)} YouTube result(s).")

    def _add_selected(self) -> None:
        add_selected_to_playlist(self)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _download_selected(self) -> None:
        """Download selected YouTube video(s) and/or playlist(s)."""
        selected = self.list_view.selected_items()
        if not selected:
            self._set_status("Select a video or playlist to download first.")
            return
        playlists = tuple(
            item for item in selected if is_youtube_playlist_url(item.uri)
        )
        videos = tuple(
            item for item in selected
            if is_youtube_url(item.uri) and not is_youtube_playlist_url(item.uri)
        )
        if not playlists and not videos:
            self._set_status("Select a YouTube video or playlist to download.")
            return
        started = False
        if playlists and callable(self._on_download_playlists):
            self._on_download_playlists(playlists)
            started = True
        if videos and callable(self._on_download):
            self._on_download(videos)
            started = True
        if not started:
            self._set_status("Downloads are not available right now.")
            return
        count = len(playlists) + len(videos)
        noun = "item" if count == 1 else "items"
        self._set_status(f"Preparing download for {count} selected {noun}…")

    def _select_all_rows(self) -> None:
        """Select every result, or clear the selection when all are selected."""
        count = len(self.list_view.items)
        if not count:
            self._refresh_select_all_tooltip()
            return
        noun = "result" if count == 1 else "results"
        if self._all_results_selected():
            self.list_view.set_selected_indices(())
            self._set_status(f"Deselected all {count} {noun}.")
        else:
            self.list_view.set_selected_indices(range(count))
            self._set_status(f"Selected all {count} {noun}.")
        self._refresh_select_all_tooltip()

    def _save_selected_for_later(self) -> None:
        """Save selected result(s) to Watch Later."""
        selected = self.list_view.selected_items()
        if not selected:
            self._set_status("Select a video or playlist to save for later first.")
            return
        if not callable(self._on_save_later):
            self._set_status("Watch Later is not available right now.")
            return
        try:
            saved = {item.uri for item in self._history.saved_playlists()}
        except Exception:  # noqa: BLE001 - a broken DB must not break the panel
            saved = set()
        was_saved = all(item.uri in saved for item in selected)
        self._on_save_later(selected)
        noun = "item" if len(selected) == 1 else "items"
        self._set_status(
            f"Removed {len(selected)} {noun} from Watch Later."
            if was_saved else f"Saved {len(selected)} {noun} to Watch Later."
        )

    def _add_items_to_playlist(self, items, label: str | None = None) -> None:
        if not items or not callable(self._on_add_to_playlist):
            return
        try:
            added = self._on_add_to_playlist(items)
        except Exception as exc:  # noqa: BLE001 - never break the panel
            log.exception("could not add YouTube results to playlist")
            dialogs.show_error(self, "Add to Playlist", f"Could not update the playlist: {exc}")
            return
        count = len(items) if added is None else int(added)
        if label:
            self._set_status(f"Added {count} item(s) from “{_elide(label)}” to Playlist.")
        else:
            self._set_status(f"Added {count} item(s) to Playlist.")

    def _add_all(self) -> None:
        items = self.list_view.items
        if not items or not callable(self._on_add_to_playlist):
            return
        if self._mode == "playlists" and self._view != "playlist":
            target = self._playlist_target()
            if target is not None:
                self._expand_playlist_in_background(target, action="add")
            return
        self._add_items_to_playlist(items)

    # ---------------------------------------------------------- saved playlists
    def _show_saved_playlists(self, *, clear_query: bool = True, update_status: bool = True) -> None:
        """Switch the list to saved YouTube playlists (persisted in SQLite)."""
        self._search_seq += 1
        if self._mode != "playlists":
            self._mode = "playlists"
            try:
                self.mode_switch.set(_LABEL_BY_MODE["playlists"])
            except tk.TclError:
                pass
            self._update_mode_controls()
        if clear_query:
            self._clear_search_entry()
            if self._settings.youtube_last_query:
                self._settings.youtube_last_query = ""
                self._settings_changed()
        self._view = "saved"
        self._current_playlist = None
        self._update_back_bar()
        self._set_empty_text("No saved playlists yet — search YouTube for playlists, then press Save.")
        self._set_group_header("CHANNEL / VIDEOS")
        saved = self._saved_youtube_playlists()
        self._set_results(saved)
        if update_status:
            if saved:
                noun = "playlist" if len(saved) == 1 else "playlists"
                self._set_status(f"{len(saved)} saved {noun} · double-click to open")
            else:
                self._set_status(
                    "No saved playlists yet — search YouTube for playlists and press Save."
                    if self._settings.enable_ytdl or not self._ytdl_available
                    else self._default_status()
                )
        self._update_save_button()

    def _toggle_saved_playlist(self) -> None:
        target = self._playlist_target()
        if target is None:
            return
        try:
            saving = not self._history.is_playlist_saved(target.uri)
            self._history.set_playlist_saved(target, on=saving)
        except Exception as exc:  # noqa: BLE001 - report instead of crashing
            log.exception("could not update saved playlists")
            dialogs.show_error(self, "Saved Playlists", f"Could not update saved playlists: {exc}")
            return
        if callable(self._on_saved_changed):
            try:
                self._on_saved_changed()
            except Exception:  # noqa: BLE001
                log.debug("saved playlists callback failed", exc_info=True)
        if self._view == "saved" and not saving:
            self._show_saved_playlists(clear_query=False, update_status=False)
            self._set_status(f"Removed from saved playlists: {_elide(target.title)}")
        else:
            self._set_status(
                f"Saved playlist: {_elide(target.title)}" if saving
                else f"Removed from saved playlists: {_elide(target.title)}"
            )
        self._update_save_button()

    # ---------------------------------------------------------- playlist drill
    def _exit_drill_state(self) -> None:
        self._view = "results"
        self._current_playlist = None
        self._update_back_bar()

    def _open_playlist(
        self, playlist_item: MediaItem, *, autoplay: bool = False, from_url: bool = False,
    ) -> None:
        if not self._ensure_ytdl_enabled():
            return
        if self._view != "playlist":
            self._drill_return_view = self._view
            self._drill_return_items = tuple(self.list_view.items)
            try:
                self._drill_return_status = self.status_label.cget("text")
            except tk.TclError:
                self._drill_return_status = ""
        self._search_seq += 1
        seq = self._search_seq
        self._view = "playlist"
        self._current_playlist = playlist_item
        self._update_back_bar()
        self._set_empty_text("This playlist has no playable videos.")
        self._set_group_header("CHANNEL / DETAILS")
        self._set_results(())
        self._update_save_button(False)
        self._set_status(f"Loading playlist · {_elide(playlist_item.title)}…")
        self._tasks.submit(
            lambda: expand_youtube(playlist_item.uri),
            lambda result: self._on_playlist_loaded(result, seq, autoplay, from_url),
            lambda exc: self._on_playlist_failed(exc, seq),
        )

    def _on_playlist_loaded(self, result, seq: int, autoplay: bool, from_url: bool) -> None:
        if seq != self._search_seq:
            return
        items = tuple(result.items)
        title = str(getattr(result, "title", "") or "").strip()
        if self._current_playlist is not None and title and (
            from_url or not self._current_playlist.title
            or self._current_playlist.title == "YouTube playlist"
        ):
            self._current_playlist = replace(self._current_playlist, title=title)
        self._update_back_bar()
        self._set_results(items)
        if not items:
            self._set_status("That playlist did not contain any playable videos.")
            return
        self.list_view.reveal_index(0)
        current_title = self._current_playlist.title if self._current_playlist else (title or "playlist")
        if autoplay:
            self._c.play_items(items, start=0)
            self._set_status(f"Playing {len(items)} video(s) from “{_elide(current_title)}”")
        else:
            noun = "video" if len(items) == 1 else "videos"
            self._set_status(f"{len(items)} {noun} · “{_elide(current_title)}”")

    def _on_playlist_failed(self, exc: Exception, seq: int) -> None:
        if seq != self._search_seq:
            return
        self._set_status("")
        self._restore_drill_return()
        message = str(exc) if isinstance(exc, YtDlpError) else f"Could not read that playlist: {exc}"
        dialogs.show_error(self, "YouTube Playlist", message)

    def _restore_drill_return(self) -> None:
        self._current_playlist = None
        origin = self._drill_return_view
        if origin == "saved":
            self._show_saved_playlists(clear_query=False, update_status=True)
            return
        self._view = "results"
        self._update_back_bar()
        if self._mode == "playlists":
            self._set_empty_text("Search YouTube for playlists, or paste a playlist link.")
            self._set_group_header("CHANNEL / VIDEOS")
        else:
            self._set_empty_text("Search YouTube or paste a link.")
            self._set_group_header("CHANNEL / LENGTH")
        self._set_results(self._drill_return_items)
        self._set_status(self._drill_return_status or self._default_status())

    def _back_to_playlists(self) -> None:
        self._search_seq += 1
        self._restore_drill_return()

    def _expand_playlist_in_background(self, playlist_item: MediaItem, *, action: str) -> None:
        if not self._ensure_ytdl_enabled():
            return
        self._search_seq += 1
        seq = self._search_seq
        self._set_status(f"Loading playlist · {_elide(playlist_item.title)}…")
        self._tasks.submit(
            lambda: expand_youtube(playlist_item.uri),
            lambda result: self._on_playlist_action_loaded(result, seq, playlist_item, action),
            lambda exc: self._on_playlist_action_failed(exc, seq, action),
        )

    def _on_playlist_action_loaded(self, result, seq: int, playlist_item, action: str) -> None:
        if seq != self._search_seq:
            return
        items = tuple(result.items)
        if not items:
            self._set_status("That playlist did not contain any playable videos.")
            return
        title = str(getattr(result, "title", "") or playlist_item.title)
        if action == "add":
            self._add_items_to_playlist(items, title)
        elif action == "play":
            self._c.play_items(items, start=0)
            self._set_status(f"Playing {len(items)} video(s) from “{_elide(title)}”")
        elif action == "open":
            self._on_playlist_loaded(result, seq, False, False)

    def _on_playlist_action_failed(self, exc: Exception, seq: int, action: str) -> None:
        if seq != self._search_seq:
            return
        self._set_status("")
        message = str(exc) if isinstance(exc, YtDlpError) else f"Could not read that playlist: {exc}"
        title = "YouTube Playlist" if action == "add" else "YouTube"
        dialogs.show_error(self, title, message)

    # ----------------------------------------------------------- async results
    def _on_search_loaded(self, result, seq: int) -> None:
        if seq != self._search_seq:
            return
        items = tuple(result.items)
        self._set_results(items)
        if not items:
            self._set_status("No results found.")
            return
        units = {
            "videos": ("video", "videos"),
            "music": ("song", "songs"),
        }.get(self._mode, ("video", "videos"))
        word = units[0] if len(items) == 1 else units[1]
        self._set_status(f"{len(items)} {word} · “{_elide(result.query)}”")

    def _on_playlist_search_loaded(self, result, seq: int) -> None:
        if seq != self._search_seq:
            return
        items = tuple(playlist.to_item() for playlist in result.playlists)
        self._view = "results"
        self._set_group_header("CHANNEL / VIDEOS")
        self._set_results(items)
        if not items:
            self._set_status("No YouTube playlists were found.")
            return
        noun = "playlist" if len(items) == 1 else "playlists"
        self._set_status(f"{len(items)} {noun} · “{_elide(result.query)}”")

    def _on_search_failed(self, exc: Exception, seq: int) -> None:
        if seq != self._search_seq:
            return
        self._set_results(())
        self._set_status("Search failed.")
        message = str(exc) if isinstance(exc, YtDlpError) else f"YouTube search failed: {exc}"
        dialogs.show_error(self, "YouTube Search", message)

    def _on_url_loaded(self, result, seq: int) -> None:
        if seq != self._search_seq:
            return
        items = tuple(result.items)
        self._set_results(items)
        if not items:
            self._set_status("That link did not contain a playable video.")
            return
        self.list_view.reveal_index(0)
        if len(items) == 1:
            self._c.play_items(items, start=0)
            self._set_status(f"Playing: {_elide(items[0].title)}")
        else:
            self._set_status(f"Loaded {len(items)} videos from “{_elide(result.title)}”")

    def _on_url_failed(self, exc: Exception, seq: int) -> None:
        if seq != self._search_seq:
            return
        self._set_results(())
        self._set_status("")
        message = str(exc) if isinstance(exc, YtDlpError) else f"Could not read that YouTube link: {exc}"
        dialogs.show_error(self, "YouTube Link", message)

    # ---------------------------------------------------------------- cleanup
    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self._search_seq += 1
