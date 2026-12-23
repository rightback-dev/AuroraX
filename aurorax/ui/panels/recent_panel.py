"""Recently played items, backed by the SQLite history store.

Supports filtering with the shared search box and removing individual rows.
"""
from __future__ import annotations

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.ui import dialogs
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites
from aurorax.ui.widgets import tool_button


class RecentPanel(ctk.CTkFrame):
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
        tool_button(
            toolbar, self._icons, icon="refresh", command=self.refresh,
            tooltip_text="Refresh history",
        ).pack(side="left", padx=(0, 4))
        tool_button(
            toolbar, self._icons, label="Remove", icon="remove",
            command=self._remove_selected,
            tooltip_text="Remove the selected item from history",
        ).pack(side="left", padx=(0, 4))
        tool_button(
            toolbar, self._icons, label="Clear History", icon="trash",
            command=self._clear, kind="danger",
            tooltip_text="Remove all recently played items",
        ).pack(side="left", padx=(0, 4))
        tool_button(
            toolbar, self._icons, label="", icon="star",
            command=self._star_selected, width=32,
            tooltip_text="Add selected item(s) to Favorites",
        ).pack(side="left")

        self.list_view = MediaListView(
            self, self._play_from, show_search=True, empty_text="Nothing played yet.",
            search_placeholder="Search recent…",
            history=history, logos=logos,
            progress_source=history.resume_info,
        )
        self.list_view.grid(row=1, column=0, sticky="nsew")

    def refresh(self) -> None:
        self.list_view.set_items(self._history.recent())

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _remove_selected(self) -> None:
        items = self.list_view.selected_items()
        if not items:
            return
        for item in items:
            self._history.remove_recent(item.uri)
        self.refresh()

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _reset_position(self, items) -> None:
        """Clear saved resume points so these items start from the beginning."""
        for item in items:
            self._history.clear_position(item.uri)
            if self._c.current is not None and self._c.current.uri == item.uri:
                self._c.seek_absolute(0.0)
        self.refresh()

    def _clear(self) -> None:
        if dialogs.ask_yes_no(self, "Clear History", "Remove all recently played items?"):
            self._history.clear_recent()
            self.refresh()
