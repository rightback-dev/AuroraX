"""Saved stream/playlist links ('Watch Later'), backed by the SQLite saved_playlists table."""
from __future__ import annotations

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.ui import dialogs
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.widgets import tool_button


class WatchLaterPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, history: HistoryStore,
        logos: LogoService, *, on_add_to_playlist=None, icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._history = history
        self._on_add_to_playlist = on_add_to_playlist
        self._icons = icons or get_icons()

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, "Add", "add", self._add_selected,
                   tooltip="Add selected link(s) to Playlist")
        self._tool(toolbar, "", "star", self._star_selected,
                   tooltip="Add selected link(s) to Favorites")
        self._tool(toolbar, "Remove", "remove", self._remove_selected,
                   tooltip="Remove selected link(s) from Watch Later")
        self._tool(toolbar, "Clear", "trash", self._clear, kind="danger",
                   tooltip="Clear all saved links")

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Right-click any link and choose Save for Later.",
            search_placeholder="Search saved links…",
            history=history, logos=logos,
        )
        self.list_view.grid(row=1, column=0, sticky="nsew")

    def _tool(self, parent, text: str, icon: str, command, *, kind: str = "secondary",
              tooltip: str | None = None) -> ctk.CTkButton:
        button = tool_button(
            parent, self._icons, label=text, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or text or None,
        )
        button.pack(side="left", padx=(0, 4))
        return button

    def refresh(self) -> None:
        self.list_view.set_items(self._history.saved_playlists())

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _add_selected(self) -> None:
        add_selected_to_playlist(self)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _remove_selected(self) -> None:
        items = self.list_view.selected_items()
        if not items:
            return
        for item in items:
            self._history.set_playlist_saved(item, False)
        self.refresh()

    def _clear(self) -> None:
        if not self.list_view.items:
            return
        if dialogs.ask_yes_no(self, "Clear Watch Later", "Remove every saved link?"):
            self._history.clear_saved_playlists()
            self.refresh()
