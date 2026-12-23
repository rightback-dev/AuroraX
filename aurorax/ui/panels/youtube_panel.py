"""YouTube search & browsing: videos, music and live streams in one place."""
from __future__ import annotations

import logging
import tkinter as tk

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.services.ytdlp import (
    YtDlpError,
    expand_youtube,
    is_youtube_url,
    normalize_youtube_quality,
    search_youtube,
    ytdlp_command,
)
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import Tooltip, styled_entry, tool_button

log = logging.getLogger(__name__)

_MODE_BY_LABEL = {"Videos": "videos", "Music": "music", "Live": "live"}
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
        self._icons = icons or get_icons()
        self._mode = settings.youtube_search_mode if settings.youtube_search_mode in _MODE_BY_LABEL.values() else "videos"
        self._limit = self._clamp_limit(getattr(settings, "youtube_limit", 20))
        self._quality = normalize_youtube_quality(getattr(settings, "youtube_quality", None))
        self._search_seq = 0
        self._ytdl_available = ytdlp_command() is not None

        self.grid_rowconfigure(5, weight=1)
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
        restored_query = str(getattr(settings, "youtube_last_query", "") or "").strip()
        if restored_query:
            self.search_entry.insert(0, restored_query)
        self.btn_search = tool_button(
            toolbar, self._icons, label="Search", icon="search",
            command=self._search, kind="primary",
            tooltip_text="Search YouTube (Enter)", height=34,
        )
        self.btn_search.grid(row=0, column=1, padx=(5, 0))
        self.btn_clear = ctk.CTkButton(
            toolbar, text="✕", width=34, height=34, corner_radius=10,
            border_spacing=0, font=theme.font(10, "bold"), fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3, text_color=theme.TEXT_MUTED,
            command=self._clear,
        )
        self.btn_clear.grid(row=0, column=2, padx=(6, 0))
        Tooltip(self.btn_clear, "Clear search and results")

        # Row 1: search mode. The segmented control gets its own full-width
        # row so "Videos / Music / Live" is never clipped; "Play all" is the
        # only thing beside it.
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
        self.mode_switch.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.btn_play_all = tool_button(
            controls, self._icons, label="Play all", icon="play",
            command=self._play_all, kind="soft",
            tooltip_text="Play every result from the top", height=32,
        )
        self.btn_play_all.grid(row=0, column=1)
        self.btn_add_one = tool_button(
            controls, self._icons, label="", icon="add",
            command=self._add_selected, kind="secondary",
            tooltip_text="Add selected video(s) to Playlist", width=32, height=32,
        )
        self.btn_add_one.grid(row=0, column=2, padx=(4, 0))
        self.btn_star = tool_button(
            controls, self._icons, label="", icon="star",
            command=self._star_selected, kind="secondary",
            tooltip_text="Add selected video(s) to Favorites", width=32, height=32,
        )
        self.btn_star.grid(row=0, column=3, padx=(4, 0))

        # Row 2: result quantity stepper on the left, actions on the right.
        # The spacer column keeps both groups tidy at any panel width.
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        actions.grid_columnconfigure(4, weight=1)
        ctk.CTkLabel(
            actions, text="Results", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=0, column=0, sticky="w", padx=(3, 5))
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
            actions, width=46, height=30, font_size=11,
            justify="center", textvariable=self.limit_var,
        )
        self.limit_entry.grid(row=0, column=2, padx=(4, 4))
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
        self.btn_add = tool_button(
            actions, self._icons, label="Add all", icon="add",
            command=self._add_all, kind="secondary",
            tooltip_text="Add all results to Playlist", height=30,
        )
        self.btn_add.grid(row=0, column=5, padx=(0, 4))
        self.btn_copy = tool_button(
            actions, self._icons, label="", icon="copy",
            command=self._copy_selected, kind="secondary",
            tooltip_text="Copy selected YouTube link", width=32, height=30,
        )
        self.btn_copy.grid(row=0, column=6, padx=(0, 4))
        self.btn_refresh = tool_button(
            actions, self._icons, label="", icon="refresh",
            command=self._refresh_search, kind="secondary",
            tooltip_text="Refresh current YouTube search", width=32, height=30,
        )
        self.btn_refresh.grid(row=0, column=7)

        # Row 3: playback quality for YouTube videos.
        quality_row = ctk.CTkFrame(self, fg_color="transparent")
        quality_row.grid(row=3, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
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

        # Row 4: status line.
        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM,
            font=theme.font(10), height=18,
        )
        self.status_label.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 4))

        # Row 5: results list (reuses the shared logo/favourite list).
        self.list_view = MediaListView(
            self, self._play_from,
            empty_text="Search YouTube or paste a link.",
            show_search=False, history=history, logos=logos,
            group_min_x=250, group_fraction=0.66,
            group_header="CHANNEL / LENGTH", show_header_count=False,
        )
        self.list_view.grid(row=5, column=0, sticky="nsew")

        self._set_results(())
        controller.subscribe(self._sync_playing_row)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._set_status(self._default_status())

    # ------------------------------------------------------------- public API
    def focus_search(self) -> None:
        self.search_entry.focus_set()
        self.search_entry.icursor("end")

    def apply_settings(self, settings=None) -> None:
        """Adopt defaults changed in Settings (category, limit and quality)."""
        if settings is not None:
            self._settings = settings
        mode = self._settings.youtube_search_mode
        if mode in _MODE_BY_LABEL.values() and mode != self._mode:
            self._mode = mode
            try:
                self.mode_switch.set(_LABEL_BY_MODE[mode])
            except tk.TclError:
                pass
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

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _sync_playing_row(self) -> None:
        self.list_view.set_current_item(self._c.current)

    # --------------------------------------------------------------- controls
    def _set_status(self, text: str) -> None:
        try:
            self.status_label.configure(text=text)
        except tk.TclError:
            pass

    def _set_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        try:
            self.btn_play_all.configure(state=state)
            self.btn_add_one.configure(state=state)
            self.btn_add.configure(state=state)
            self.btn_copy.configure(state=state)
            self.btn_refresh.configure(state="normal" if self.search_entry.get().strip() else state)
        except tk.TclError:
            pass

    def _set_results(self, items) -> None:
        self.list_view.set_items(items)
        self._set_actions_enabled(bool(items))

    def _default_status(self) -> str:
        if not self._ytdl_available:
            return "yt-dlp was not found — install it with: pip install yt-dlp"
        if not self._settings.enable_ytdl:
            return "YouTube support is off — search to turn it on."
        return ""

    def _on_escape(self, _event=None):
        if self.search_entry.get().strip() or self.list_view.items:
            self._clear()
        else:
            try:
                self.winfo_toplevel().focus_set()
            except tk.TclError:
                pass
        return "break"

    def _clear(self) -> None:
        self._search_seq += 1  # ignore any in-flight search result
        self.search_entry.delete(0, "end")
        self._settings.youtube_last_query = ""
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
        self._settings.youtube_limit = limit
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
        self._quality = quality
        self._set_status(f"Video quality set to {value}.")

    def _on_mode_change(self, value: str) -> None:
        mode = _MODE_BY_LABEL.get(value, "videos")
        if mode == self._mode:
            return
        self._mode = mode
        self._settings.youtube_search_mode = mode
        query = self.search_entry.get().strip()
        if query and not is_youtube_url(query):
            self._search()
        elif not query:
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
    def _search(self) -> None:
        query = self.search_entry.get().strip()
        if not query:
            self._set_status("Type something to search for, or paste a YouTube link.")
            self.search_entry.focus_set()
            return
        self._settings.youtube_last_query = query[:200]
        if is_youtube_url(query):
            self._load_url(query)
            return
        if not self._ensure_ytdl_enabled():
            return
        self._search_seq += 1
        seq = self._search_seq
        mode = self._mode
        self._set_results(())
        self._set_status(f"Searching YouTube · {_LABEL_BY_MODE[mode]}…")
        self._tasks.submit(
            lambda: search_youtube(query, mode=mode, limit=self._limit),
            lambda result: self._on_search_loaded(result, seq),
            lambda exc: self._on_search_failed(exc, seq),
        )

    def _load_url(self, url: str) -> None:
        if not self._ensure_ytdl_enabled():
            return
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
        else:
            self._set_status(self._default_status())

    def _play_all(self) -> None:
        items = self.list_view.items
        if not items:
            return
        self._c.play_items(items, start=0)
        self._set_status(f"Playing {len(items)} YouTube result(s).")

    def _add_selected(self) -> None:
        add_selected_to_playlist(self)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _add_all(self) -> None:
        items = self.list_view.items
        if not items or not callable(self._on_add_to_playlist):
            return
        try:
            added = self._on_add_to_playlist(items)
        except Exception as exc:  # noqa: BLE001 - never break the panel
            log.exception("could not add YouTube results to playlist")
            dialogs.show_error(self, "Add to Playlist", f"Could not update the playlist: {exc}")
            return
        count = len(items) if added is None else int(added)
        self._set_status(f"Added {count} item(s) to Playlist.")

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
            "live": ("live stream", "live streams"),
        }[self._mode]
        word = units[0] if len(items) == 1 else units[1]
        self._set_status(f"{len(items)} {word} · “{_elide(result.query)}”")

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
