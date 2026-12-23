"""Browse a local folder and play it as a queue (local video/music library)."""
from __future__ import annotations

from tkinter import filedialog

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.library import scan_folder
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import tool_button


class FolderPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, settings: Settings,
        tasks: TaskRunner, history: HistoryStore, logos: LogoService,
        icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._settings = settings
        self._tasks = tasks
        self._history = history
        self._icons = icons or get_icons()
        self._folder: str | None = None

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        tool_button(
            toolbar, self._icons, label="Open Folder", icon="folder",
            command=self._open_folder, kind="primary",
            tooltip_text="Browse a local folder of music or video",
        ).pack(side="left", padx=(0, 10))
        self.recursive_var = ctk.BooleanVar(value=settings.scan_subfolders)
        ctk.CTkCheckBox(
            toolbar, text="Include subfolders", variable=self.recursive_var,
            command=self._on_recursive_toggle, font=theme.font(11),
            fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            checkmark_color=theme.ACCENT_FG, text_color=theme.TEXT,
        ).pack(side="left")
        tool_button(
            toolbar, self._icons, label="", icon="star",
            command=self._star_selected, width=32,
            tooltip_text="Add selected item(s) to Favorites",
        ).pack(side="left", padx=(8, 0))

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Open a folder of music or video.",
            search_placeholder="Search folder…",
            history=history, logos=logos,
        )
        self.list_view.grid(row=1, column=0, sticky="nsew")
        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM, font=theme.font(10), height=18
        )
        self.status_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        controller.subscribe(self._sync_playing_row)
        if settings.last_folder:
            self._scan(settings.last_folder)

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _open_folder(self) -> None:
        folder = filedialog.askdirectory(
            parent=self.winfo_toplevel(), title="Open Folder",
            initialdir=self._settings.last_folder or None,
        )
        if folder:
            self._scan(folder)

    def apply_settings(self, settings=None) -> None:
        """Sync the subfolder toggle with the Settings dialog."""
        if settings is not None:
            self._settings = settings
        enabled = bool(self._settings.scan_subfolders)
        if bool(self.recursive_var.get()) != enabled:
            self.recursive_var.set(enabled)
            if self._folder:
                self._scan(self._folder)

    def _on_recursive_toggle(self) -> None:
        self._settings.scan_subfolders = self.recursive_var.get()
        if self._folder:
            self._scan(self._folder)

    def _scan(self, folder: str) -> None:
        self._folder = folder
        self._settings.last_folder = folder
        self.status_label.configure(text=f"Scanning {folder}…")
        recursive = self._settings.scan_subfolders
        self._tasks.submit(lambda: scan_folder(folder, recursive=recursive), self._on_scanned, self._on_scan_failed)

    def _on_scanned(self, items) -> None:
        self.list_view.set_items(items)
        self.status_label.configure(text=f"{len(items)} item(s) in {self._folder}")

    def _on_scan_failed(self, exc: Exception) -> None:
        self.status_label.configure(text="")
        dialogs.show_error(self, "Open Folder", f"Could not read that folder: {exc}")

    def _sync_playing_row(self) -> None:
        self.list_view.set_current_item(self._c.current)
