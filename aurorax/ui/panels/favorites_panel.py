"""Saved favourites. Backed by the SQLite favourites table; the star in any list toggles membership."""
from __future__ import annotations

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.ui import dialogs
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.widgets import tool_button


class FavoritesPanel(ctk.CTkFrame):
    def __init__(self, master, controller: PlayerController, history: HistoryStore,
                 logos: LogoService, icons: dict | None = None) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._history = history
        self._icons = icons or get_icons()

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, "", "refresh", self.refresh, tooltip="Refresh favourites")
        self._tool(toolbar, "Remove", "remove", self._remove_selected,
                   tooltip="Remove the selected favourite")
        self._tool(toolbar, "Clear All", "trash", self._clear_all, kind="danger",
                   tooltip="Remove all saved favourites")

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Star a channel to save it here.",
            search_placeholder="Search favorites…",
            history=history, logos=logos, on_favorite_changed=self.refresh,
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
        self.list_view.set_items(self._history.favorites())

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _remove_selected(self) -> None:
        index = self.list_view.selected_index()
        if index is None:
            return
        item = self.list_view.items[index]
        self._history.set_favorite(item, False)
        self.refresh()

    def _clear_all(self) -> None:
        if not self.list_view.items:
            return
        if dialogs.ask_yes_no(self, "Clear Favourites", "Remove all saved favourites?"):
            self._history.clear_favorites()
            self.refresh()
