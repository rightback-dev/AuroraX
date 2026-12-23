"""Non-modal 'Up Next' view of the playback queue with jump, remove and reorder."""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.ui import dialogs, theme
from aurorax.ui.media_list import MediaListView
from aurorax.ui.widgets import Tooltip, tool_button


class QueueDialog(ctk.CTkToplevel):
    def __init__(
        self,
        owner: tk.Misc,
        controller: PlayerController,
        icons: dict,
        history: HistoryStore,
        logos: LogoService,
    ) -> None:
        super().__init__(owner)
        self._c = controller
        self.title("Up Next · Playback Queue")
        self.configure(fg_color=theme.SURFACE, border_width=1, border_color=theme.BORDER)
        self.geometry("460x520")
        self.minsize(360, 300)
        self.transient(owner)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, icons, "Play", "play", self._play_selected, kind="soft",
                   tooltip="Play the selected queue item")
        self._tool(toolbar, icons, "Up", "up", lambda: self._move_selected(-1),
                   tooltip="Move the selected item up")
        self._tool(toolbar, icons, "Down", "down", lambda: self._move_selected(1),
                   tooltip="Move the selected item down")
        self._tool(toolbar, icons, "Remove", "remove", self._remove_selected,
                   tooltip="Remove selected item(s) from the queue")
        close = ctk.CTkButton(
            toolbar, text="✕", width=32, height=32, corner_radius=10,
            border_spacing=0, font=theme.font(10, "bold"),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT_MUTED, command=self.destroy,
        )
        close.pack(side="right")
        Tooltip(close, "Close the queue view")

        self.list_view = MediaListView(
            self, self._play_selected, empty_text="The playback queue is empty.",
            show_search=False, history=history, logos=logos,
            on_reorder=controller.move_queue_item,
        )
        self.list_view.grid(row=1, column=0, sticky="nsew")
        self.list_view.on_delete = lambda _items: self._remove_selected()

        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM,
            font=theme.font(10), height=18,
        )
        self.status_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Destroy>", self._on_destroy, add="+")
        controller.subscribe(self._sync)
        self._sync()
        dialogs._centre(self, owner)

    def _tool(self, parent, icons, label, icon, command, *, kind="secondary", tooltip=None):
        button = tool_button(
            parent, icons, label=label, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or label or None,
        )
        button.pack(side="left", padx=(0, 4))
        return button

    def _sync(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        items = self._c.queue.items
        self.list_view.set_items(items)
        self.list_view.set_current_item(self._c.current)
        self.status_label.configure(
            text=f"{len(items)} item" if len(items) == 1 else f"{len(items)} items in queue"
        )

    def _play_selected(self, index: int) -> None:
        self._c.play_queue_item(index)

    def _move_selected(self, step: int) -> None:
        self.list_view._reorder_selected(step)

    def _remove_selected(self) -> None:
        index = self.list_view.selected_index()
        if index is not None:
            self._c.remove_queue_item(index)

    def _on_destroy(self, _event=None) -> None:
        self._c.unsubscribe(self._sync)
        self.list_view.shutdown()
