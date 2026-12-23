"""Saved favourites. Backed by the SQLite favourites table; the star in any list toggles membership."""
from __future__ import annotations

from tkinter import filedialog

import customtkinter as ctk

from aurorax.core.play_queue import move_item
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.storage.m3u import parse_m3u_file, write_m3u
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import tool_button


class FavoritesPanel(ctk.CTkFrame):
    def __init__(self, master, controller: PlayerController, history: HistoryStore,
                 logos: LogoService, *, tasks: TaskRunner | None = None,
                 icons: dict | None = None) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._history = history
        self._tasks = tasks
        self._icons = icons or get_icons()

        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, "", "refresh", self.refresh, tooltip="Refresh favourites")
        self._tool(toolbar, "Remove", "remove", self._remove_selected,
                   tooltip="Remove selected favourite(s)")
        self._tool(toolbar, "Clear", "trash", self._clear_all, kind="danger",
                   tooltip="Remove all saved favourites")
        self._tool(toolbar, "", "import", self._import_m3u,
                   tooltip="Import favourites from an M3U playlist")
        self._tool(toolbar, "", "save", self._export_m3u,
                   tooltip="Export favourites to an M3U playlist")

        reorder_bar = ctk.CTkFrame(self, fg_color="transparent")
        reorder_bar.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        ctk.CTkLabel(
            reorder_bar, text="Move", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(3, 6))
        tool_button(
            reorder_bar, self._icons, label="Up", icon="up",
            command=lambda: self._move_selected(-1), height=30,
            tooltip_text="Move the selected favourite up (Alt+↑)",
        ).pack(side="left", padx=(0, 4))
        tool_button(
            reorder_bar, self._icons, label="Down", icon="down",
            command=lambda: self._move_selected(1), height=30,
            tooltip_text="Move the selected favourite down (Alt+↓)",
        ).pack(side="left", padx=(0, 4))
        ctk.CTkLabel(
            reorder_bar, text="or drag rows", anchor="w",
            font=theme.font(10), text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(6, 0))

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Star a channel to save it here.",
            search_placeholder="Search favorites…",
            history=history, logos=logos, on_favorite_changed=self.refresh,
            on_reorder=self._reorder,
        )
        self.list_view.grid(row=2, column=0, sticky="nsew")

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

    def _move_selected(self, step: int) -> None:
        """Move the selected row one visible position up (-1) or down (+1)."""
        self.list_view._reorder_selected(step)

    def _reorder(self, from_index: int, to_index: int) -> None:
        """Apply a drag or keyboard move and persist the new favourites order."""
        before = self.list_view.items
        if not (0 <= from_index < len(before)):
            return
        after = move_item(before, from_index, to_index)
        if after == list(before):
            return
        self._history.set_favorites_order(after)
        self.list_view.set_items(after)
        self.list_view.reveal_index(max(0, min(int(to_index), len(after) - 1)))

    def _remove_selected(self) -> None:
        items = self.list_view.selected_items()
        if not items:
            return
        for item in items:
            self._history.set_favorite(item, False)
        self.refresh()
        callback = getattr(self.list_view, "on_favorite_changed", None)
        if callable(callback):
            callback()

    def _export_m3u(self) -> None:
        items = self._history.favorites()
        if not items:
            dialogs.show_info(self, "Export Favourites", "There are no favourites to export.")
            return
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(), title="Export Favourites as M3U",
            defaultextension=".m3u", filetypes=[("M3U playlist", "*.m3u *.m3u8")],
        )
        if not path:
            return
        try:
            write_m3u(path, items)
        except OSError as exc:
            dialogs.show_error(self, "Export Favourites", f"Could not write that file: {exc}")
            return
        callback = getattr(self.list_view, "on_favorite_changed", None)
        if callable(callback):
            callback()
        dialogs.show_info(self, "Export Favourites", f"Exported {len(items)} favourites to:\n{path}")

    def _import_m3u(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(), title="Import Favourites from M3U",
            filetypes=[("M3U playlists", "*.m3u *.m3u8"), ("All files", "*.*")],
        )
        if not path:
            return
        if self._tasks is not None:
            self._tasks.submit(
                lambda: parse_m3u_file(path), self._on_m3u_imported, self._on_m3u_failed,
            )
        else:
            try:
                self._on_m3u_imported(parse_m3u_file(path))
            except OSError as exc:
                self._on_m3u_failed(exc)

    def _on_m3u_imported(self, result) -> None:
        for item in result.items:
            self._history.set_favorite(item, True)
        self.refresh()
        callback = getattr(self.list_view, "on_favorite_changed", None)
        if callable(callback):
            callback()
        dialogs.show_info(
            self, "Import Favourites",
            f"Starred {len(result.items)} entries from the playlist.",
        )

    def _on_m3u_failed(self, exc: Exception) -> None:
        dialogs.show_error(self, "Import Favourites", f"Could not read that playlist: {exc}")

    def _clear_all(self) -> None:
        if not self.list_view.items:
            return
        if dialogs.ask_yes_no(self, "Clear Favourites", "Remove all saved favourites?"):
            self._history.clear_favorites()
            self.refresh()
