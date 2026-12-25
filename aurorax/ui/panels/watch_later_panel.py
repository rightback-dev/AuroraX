"""Saved stream/playlist links ('Watch Later'), backed by the SQLite saved_playlists table."""
from __future__ import annotations

import logging
import tkinter as tk
from dataclasses import replace

import customtkinter as ctk

from aurorax.core.models import MediaItem
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.services.ytdlp import (
    YtDlpError,
    expand_youtube,
    is_youtube_playlist_url,
    ytdlp_command,
)
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import ElidedLabel, tool_button

log = logging.getLogger(__name__)

_SAVED_EMPTY = "Right-click any link and choose Save for Later."
_SAVED_GROUP = "GROUP / PATH"


def _elide(text: str, limit: int = 36) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class WatchLaterPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, history: HistoryStore,
        logos: LogoService, *, settings: Settings | None = None,
        tasks: TaskRunner | None = None, on_add_to_playlist=None,
        on_enable_ytdl=None, icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._history = history
        self._logos = logos
        self._settings = settings
        self._tasks = tasks
        self._on_add_to_playlist = on_add_to_playlist
        self._on_enable_ytdl = on_enable_ytdl
        self._icons = icons or get_icons()
        self._view = "saved"  # "saved" or "playlist"
        self._current_playlist: MediaItem | None = None
        self._expand_seq = 0
        self._saved_search = ""
        self._ytdl_available = ytdlp_command() is not None

        self.grid_rowconfigure(3, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self.btn_add = self._tool(
            toolbar, "Add", "add", self._add_selected,
            tooltip="Add selected link(s) to Playlist",
        )
        self.btn_star = self._tool(
            toolbar, "", "star", self._star_selected,
            tooltip="Add selected link(s) to Favorites",
        )
        self.btn_remove = self._tool(
            toolbar, "Remove", "remove", self._remove_selected,
            tooltip="Remove selected link(s) from Watch Later",
        )
        self.btn_clear = self._tool(
            toolbar, "Clear", "trash", self._clear, kind="danger",
            tooltip="Clear all saved links",
        )

        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM,
            font=theme.font(10), height=18,
        )
        self.status_label.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 4))
        self.status_label.grid_remove()

        # Row 2: back button + breadcrumb while browsing a saved playlist.
        self.back_row = ctk.CTkFrame(self, fg_color="transparent")
        self.back_row.grid(row=2, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        self.back_row.grid_columnconfigure(1, weight=1)
        self.btn_back = tool_button(
            self.back_row, self._icons, label="Watch Later", icon="back",
            command=self._back_to_saved, kind="soft",
            tooltip_text="Back to Watch Later", height=28,
        )
        self.btn_back.grid(row=0, column=0, sticky="w")
        self.crumb_label = ElidedLabel(
            self.back_row, text="", anchor="w", font=theme.font(11, "bold"),
            text_color=theme.TEXT, height=26,
        )
        self.crumb_label.grid(row=0, column=1, sticky="ew", padx=(8, 4))
        self.back_row.grid_remove()

        self.list_view = MediaListView(
            self, self._play_from, empty_text=_SAVED_EMPTY,
            search_placeholder="Search saved links…",
            history=history, logos=logos, search_pady=(0, 6),
        )
        self.list_view.grid(row=3, column=0, sticky="nsew")
        self._update_back_bar()

        controller.subscribe(self._sync_playing_row)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _tool(self, parent, text: str, icon: str, command, *, kind: str = "secondary",
              tooltip: str | None = None) -> ctk.CTkButton:
        button = tool_button(
            parent, self._icons, label=text, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or text or None,
        )
        button.pack(side="left", padx=(0, 4))
        return button

    # --------------------------------------------------------------- public API
    def refresh(self) -> None:
        if self._view == "playlist" and self._current_playlist is not None:
            return
        self._show_saved(restore_query=False)

    def focus_search(self) -> None:
        if self.list_view.search_entry is not None:
            self.list_view.focus_search()

    def _show_saved(self, *, restore_query: bool) -> None:
        self._view = "saved"
        self._current_playlist = None
        self._update_back_bar()
        self.list_view.set_empty_text(_SAVED_EMPTY)
        self.list_view.set_group_header(_SAVED_GROUP)
        try:
            saved = self._history.saved_playlists()
        except Exception:  # noqa: BLE001 - a broken DB must not break the panel
            log.debug("could not read saved playlists", exc_info=True)
            saved = []
        self.list_view.set_items(saved)
        query, self._saved_search = self._saved_search, ""
        if restore_query and query and self.list_view.search_entry is not None:
            self.list_view.search_entry.insert(0, query)
            self.list_view._rebuild_rows()
        self._set_status("")

    def _sync_playing_row(self) -> None:
        try:
            self.list_view.set_current_item(self._c.current)
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        try:
            self.status_label.configure(text=text)
            if text:
                self.status_label.grid()
            else:
                self.status_label.grid_remove()
        except tk.TclError:
            pass

    # ------------------------------------------------------------- list actions
    def _play_from(self, index: int) -> None:
        items = self.list_view.items
        if not (0 <= index < len(items)):
            return
        item = items[index]
        if self._view == "saved" and is_youtube_playlist_url(item.uri):
            self._open_playlist(item)
            return
        self._c.play_items(items, start=index)

    def _add_selected(self) -> None:
        add_selected_to_playlist(self)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _remove_selected(self) -> None:
        if self._view != "saved":
            return
        items = self.list_view.selected_items()
        if not items:
            return
        for item in items:
            self._history.set_playlist_saved(item, False)
        self.refresh()

    def _clear(self) -> None:
        if self._view != "saved":
            return
        if not self.list_view.items:
            return
        if dialogs.ask_yes_no(self, "Clear Watch Later", "Remove every saved link?"):
            self._history.clear_saved_playlists()
            self.refresh()

    # ---------------------------------------------------------- playlist drill
    def _ensure_ytdl_enabled(self) -> bool:
        if ytdlp_command() is None:
            self._ytdl_available = False
            dialogs.show_error(
                self, "yt-dlp Not Found",
                "YouTube support needs yt-dlp, which was not found on this system.\n\n"
                "Install it with: pip install -r requirements.txt (or pip install yt-dlp), "
                "then restart AuroraX.",
            )
            return False
        self._ytdl_available = True
        if self._settings is None:
            return True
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
            "Opening this YouTube playlist needs yt-dlp. Turn on YouTube support now?",
            kind="question", icon="youtube",
            choices=[("Cancel", "cancel"), ("Enable YouTube", "enable")],
        ).show()
        if choice != "enable":
            return False
        self._on_enable_ytdl()
        return bool(self._settings.enable_ytdl)

    def _search_query(self) -> str:
        entry = self.list_view.search_entry
        if entry is None:
            return ""
        try:
            return entry.get().strip()
        except tk.TclError:
            return ""

    def _open_playlist(self, playlist_item: MediaItem) -> None:
        if not self._ensure_ytdl_enabled():
            return
        self._expand_seq += 1
        seq = self._expand_seq
        self._saved_search = self._search_query()
        if self._saved_search:
            self.list_view._clear_search()
        self._view = "playlist"
        self._current_playlist = playlist_item
        self._update_back_bar()
        self.list_view.set_empty_text("This playlist has no playable videos.")
        self.list_view.set_group_header("CHANNEL / DETAILS")
        self.list_view.set_items(())
        self._set_status(f"Loading playlist · {_elide(playlist_item.title)}…")
        if self._tasks is None:
            try:
                result = expand_youtube(playlist_item.uri)
            except Exception as exc:  # noqa: BLE001 - reported in the UI
                self._on_playlist_failed(exc, seq)
            else:
                self._on_playlist_loaded(result, seq)
            return
        self._tasks.submit(
            lambda: expand_youtube(playlist_item.uri),
            lambda result: self._on_playlist_loaded(result, seq),
            lambda exc: self._on_playlist_failed(exc, seq),
        )

    def _on_playlist_loaded(self, result, seq: int) -> None:
        if seq != self._expand_seq:
            return
        items = tuple(result.items)
        title = str(getattr(result, "title", "") or "").strip()
        if self._current_playlist is not None and title and (
            not self._current_playlist.title
            or self._current_playlist.title == "YouTube playlist"
        ):
            self._current_playlist = replace(self._current_playlist, title=title)
        self._update_back_bar()
        self.list_view.set_items(items)
        if not items:
            self._set_status("That playlist did not contain any playable videos.")
            return
        self.list_view.reveal_index(0)
        current_title = (
            self._current_playlist.title if self._current_playlist else (title or "playlist")
        )
        noun = "video" if len(items) == 1 else "videos"
        self._set_status(f"{len(items)} {noun} · “{_elide(current_title)}”")

    def _on_playlist_failed(self, exc: Exception, seq: int) -> None:
        if seq != self._expand_seq:
            return
        self._set_status("")
        self._show_saved(restore_query=True)
        message = (
            str(exc) if isinstance(exc, YtDlpError)
            else f"Could not read that playlist: {exc}"
        )
        dialogs.show_error(self, "YouTube Playlist", message)

    def _back_to_saved(self) -> None:
        self._expand_seq += 1
        self._show_saved(restore_query=True)

    def _update_back_bar(self) -> None:
        in_playlist = self._view == "playlist" and self._current_playlist is not None
        if in_playlist:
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
        state = "disabled" if in_playlist else "normal"
        for button in (self.btn_remove, self.btn_clear):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass
        if in_playlist:
            self.list_view.on_delete = None
        elif not callable(self.list_view.on_delete):
            self.list_view.on_delete = lambda _items=None: self._remove_selected()

    # ---------------------------------------------------------------- cleanup
    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self._expand_seq += 1
            self._c.unsubscribe(self._sync_playing_row)
