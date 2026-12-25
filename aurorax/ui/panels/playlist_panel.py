"""The working playlist: add files, a stream URL, import an M3U, reorder, save, remove."""
from __future__ import annotations

import logging
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from aurorax.core.models import MediaItem, is_stream_uri
from aurorax.core.play_queue import move_item
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.services.network import FetchError, fetch_text
from aurorax.services.ytdlp import YtDlpError, expand_youtube, is_youtube_url
from aurorax.storage.history import HistoryStore
from aurorax.storage.m3u import parse_m3u_file, parse_m3u_text, write_m3u
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import Tooltip, tool_button

log = logging.getLogger(__name__)


class PlaylistPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, settings: Settings,
        tasks: TaskRunner, history: HistoryStore, logos: LogoService,
        icons: dict | None = None, on_download_all=None, on_items_changed=None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._settings = settings
        self._tasks = tasks
        self._history = history
        self._logos = logos
        self._icons = icons or get_icons()
        self._on_download_all = on_download_all
        self._on_items_changed = on_items_changed
        self._playlist_path: Path | None = None

        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, "Files", "add", self._add_files, kind="primary",
                   tooltip="Add media files to the playlist")
        self._tool(toolbar, "URL", "link", self._add_stream_url, kind="soft",
                   tooltip="Add a stream URL or YouTube playlist")
        self.btn_import = self._tool(
            toolbar, "", "import", self._import_playlist,
            tooltip="Import an M3U/M3U8 playlist file or URL",
        )
        self._tool(toolbar, "", "save", self._save_as,
                   tooltip="Save playlist as M3U…")
        self._tool(toolbar, "", "remove", self._remove_selected,
                   tooltip="Remove selected item")
        self._tool(toolbar, "", "trash", self._clear, kind="danger",
                   tooltip="Clear the playlist")

        reorder_bar = ctk.CTkFrame(self, fg_color="transparent")
        reorder_bar.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        self.btn_download_all = tool_button(
            reorder_bar, self._icons, label="Download all", icon="download",
            command=self._download_all, height=30,
            tooltip_text="Download every YouTube video and playlist in the Playlist",
        )
        self.btn_download_all.pack(side="right", padx=(8, 2))
        self.btn_star = tool_button(
            reorder_bar, self._icons, label="", icon="star",
            command=self._star_selected, width=32, height=30,
            tooltip_text="Add selected item(s) to Favorites",
        )
        self.btn_star.pack(side="right")
        move_label = ctk.CTkLabel(
            reorder_bar, text="Move", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        )
        move_label.pack(side="left", padx=(2, 4))
        Tooltip(move_label, "Drag rows to reorder, or use Up / Down (Alt+↑/↓)")
        tool_button(
            reorder_bar, self._icons, label="Up", icon="up",
            command=lambda: self._move_selected(-1), height=30,
            tooltip_text="Move the selected item up (Alt+↑)",
        ).pack(side="left", padx=(0, 3))
        tool_button(
            reorder_bar, self._icons, label="Down", icon="down",
            command=lambda: self._move_selected(1), height=30,
            tooltip_text="Move the selected item down (Alt+↓)",
        ).pack(side="left", padx=(0, 3))

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Add files, a stream URL, or import a playlist.",
            search_placeholder="Search playlist…",
            history=history, logos=logos, on_reorder=self._reorder,
            on_items_changed=self._items_changed,
        )
        self.list_view.grid(row=2, column=0, sticky="nsew")

        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM, font=theme.font(10), height=18
        )
        self.status_label.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))

        controller.subscribe(self._sync_playing_row)

    def _tool(self, parent, text: str, icon: str, command, *, kind: str = "secondary",
              tooltip: str | None = None) -> ctk.CTkButton:
        button = tool_button(
            parent, self._icons, label=text, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or text or None,
        )
        button.pack(side="left", padx=(0, 4))
        return button

    # --------------------------------------------------------------- actions
    def _items_changed(self) -> None:
        """Persist working-playlist edits immediately, not only on close."""
        if callable(self._on_items_changed):
            self._on_items_changed()

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self.winfo_toplevel(), title="Add media files",
            filetypes=[("Media files", "*.mp3 *.wav *.flac *.aac *.ogg *.opus *.m4a *.mp4 *.mkv *.avi *.mov *.webm")],
        )
        if paths:
            self._append([MediaItem.from_path(p) for p in paths])

    def _add_stream_url(self) -> None:
        url = dialogs.TextEntryDialog(
            self, "Add Stream / YouTube URL",
            "Stream URL, YouTube video, or YouTube playlist link:",
        ).show()
        if not url:
            return
        if not is_stream_uri(url):
            dialogs.show_error(self, "Add Stream URL", "That doesn't look like a URL (expected e.g. https://...).")
            return
        if is_youtube_url(url):
            self._add_youtube(url)
            return
        title = dialogs.TextEntryDialog(self, "Add Stream URL", "Title for this stream:", initial=url).show()
        self._append([MediaItem.from_uri(url, title or url)])

    def _import_playlist(self) -> None:
        source = dialogs.ImportPlaylistDialog(self).show()
        if not source:
            return
        if is_stream_uri(source) and is_youtube_url(source):
            self._add_youtube(source)
            return
        self.status_label.configure(text=f"Importing {source}…")
        if is_stream_uri(source):
            self._tasks.submit(lambda: parse_m3u_text(fetch_text(source)), self._on_imported, self._on_import_failed)
        else:
            self._tasks.submit(lambda: parse_m3u_file(source), self._on_imported, self._on_import_failed)

    # ------------------------------------------------------------- YouTube
    def _add_youtube(self, url: str) -> None:
        """Expand a YouTube video/playlist/channel link into individual list rows."""
        if not self._settings.enable_ytdl:
            dialogs.show_error(
                self, "YouTube Link",
                "YouTube support is turned off. Turn on 'YouTube & streaming links' in Settings first.",
            )
            return
        self.status_label.configure(text="Reading YouTube playlist… this can take a moment.")
        self._tasks.submit(
            lambda: expand_youtube(url),
            self._on_youtube_loaded,
            lambda exc: self._on_youtube_failed(url, exc),
        )

    def _on_youtube_loaded(self, result) -> None:
        replace = self._replace_playlist_on_import()
        first_new = 0 if replace else len(self.list_view.items)
        added = self.import_items(result.items, announce=False)
        if added == 1:
            self.status_label.configure(text=f"Added: {result.items[0].title}")
        elif added:
            verb = f"Replaced the playlist with {added} videos" if replace else f"Added {added} videos"
            self.status_label.configure(text=f"{verb} from “{result.title}”. Type above to search them.")
        if added and self.list_view.search_entry is not None and not self.list_view._search_query():
            self.list_view.reveal_index(first_new)

    def _on_youtube_failed(self, _url: str, exc: Exception) -> None:
        self.status_label.configure(text="")
        message = str(exc) if isinstance(exc, YtDlpError) else f"Could not read that YouTube link: {exc}"
        dialogs.show_error(self, "YouTube Link", message)

    def _replace_playlist_on_import(self) -> bool:
        return getattr(self._settings, "playlist_import_mode", "append") == "replace"

    def import_items(self, items, *, skipped: int = 0, announce: bool = True) -> int:
        """Add a loaded playlist using the append/replace setting."""
        incoming = list(items)
        if not incoming:
            if announce:
                self.status_label.configure(text="That playlist contained no playable entries.")
            return 0
        replace = self._replace_playlist_on_import()
        if replace:
            self.list_view.set_items(incoming)
        else:
            self._append(incoming)
        if announce:
            noun = "entry" if len(incoming) == 1 else "entries"
            if replace:
                message = f"Replaced playlist with {len(incoming)} {noun}."
            else:
                message = f"Imported {len(incoming)} {noun}."
            if skipped:
                message += f" Skipped {skipped} (file not found)."
            self.status_label.configure(text=message)
        return len(incoming)

    def _on_imported(self, result) -> None:
        self.import_items(result.items, skipped=result.skipped_count)

    def _on_import_failed(self, exc: Exception) -> None:
        message = str(exc) if isinstance(exc, FetchError) else f"Could not read that playlist: {exc}"
        self.status_label.configure(text="")
        dialogs.show_error(self, "Import Playlist", message)

    def _save_as(self) -> None:
        if not self.list_view.items:
            dialogs.show_info(self, "Save Playlist", "The playlist is empty.")
            return
        initial_dir = self._settings.playlist_dir or None
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(), title="Save Playlist", defaultextension=".m3u",
            filetypes=[("M3U playlist", "*.m3u *.m3u8")], initialdir=initial_dir,
        )
        if not path:
            return
        try:
            write_m3u(path, self.list_view.items)
        except OSError as exc:
            dialogs.show_error(self, "Save Playlist", f"Could not save the playlist: {exc}")
            return
        self._playlist_path = Path(path)
        self._settings.playlist_dir = str(self._playlist_path.parent)
        self.status_label.configure(text=f"Saved to {path}")

    def _remove_selected(self) -> None:
        selected = set(self.list_view.selected_indices())
        if not selected:
            return
        count = len(selected)
        items = [
            item for index, item in enumerate(self.list_view.items)
            if index not in selected
        ]
        self.list_view.set_items(items)
        self.status_label.configure(
            text=f"Removed {count} item." if count == 1 else f"Removed {count} items."
        )

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _download_all(self) -> None:
        """Download every YouTube video and playlist in the working Playlist."""
        items = tuple(
            item for item in self.list_view.items if is_youtube_url(item.uri)
        )
        if not items:
            self.status_label.configure(
                text="No YouTube videos or playlists to download in the Playlist."
            )
            return
        if not callable(self._on_download_all):
            self.status_label.configure(text="Downloads are not available right now.")
            return
        noun = "item" if len(items) == 1 else "items"
        self.status_label.configure(
            text=f"Preparing downloads for {len(items)} YouTube {noun}…"
        )
        self._on_download_all(items)

    def _move_selected(self, step: int) -> None:
        """Move the selected row one visible position up (-1) or down (+1)."""
        self.list_view._reorder_selected(step)

    def _reorder(self, from_index: int, to_index: int) -> None:
        """Apply a drag or keyboard move to the working playlist."""
        before = self.list_view.items
        if not (0 <= from_index < len(before)):
            return
        moved = before[from_index]
        after = move_item(before, from_index, to_index)
        if after == list(before):
            return
        new_index = max(0, min(int(to_index), len(after) - 1))
        self.list_view.set_items(after)
        self.list_view.reveal_index(new_index)
        self.status_label.configure(
            text=f"Moved “{moved.title}” to position {new_index + 1} of {len(after)}."
        )

    def _clear(self) -> None:
        if self._settings.confirm_clear_queue and self.list_view.items:
            if not dialogs.ask_yes_no(
                self, "Clear Playlist", "Remove every item from the playlist?",
            ):
                return
        self.list_view.set_items([])
        self.status_label.configure(text="")

    def add_items(self, items) -> int:
        """Append items (e.g. YouTube search results) to the working playlist."""
        added = list(items)
        if not added:
            return 0
        self._append(added)
        noun = "item" if len(added) == 1 else "items"
        self.status_label.configure(text=f"Added {len(added)} {noun}.")
        return len(added)

    def _append(self, new_items) -> None:
        self.list_view.set_items(list(self.list_view.items) + list(new_items))

    # ------------------------------------------------------------------ sync
    def _sync_playing_row(self) -> None:
        self.list_view.set_current_item(self._c.current)
