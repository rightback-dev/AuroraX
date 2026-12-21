"""Community internet-radio directory. Results reuse the shared MediaItem list."""
from __future__ import annotations

import customtkinter as ctk

from aurorax.core.countries import UnknownCountry
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.services.radio_browser import RadioBrowser
from aurorax.storage.history import HistoryStore
from aurorax.ui import theme
from aurorax.ui.filter_bar import MIN_FILTER_CHARS, RemoteFilterBar
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.now_playing import NowPlayingBar
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import tool_button


class RadioPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, tasks: TaskRunner,
        history: HistoryStore, logos: LogoService, icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._tasks = tasks
        self._icons = icons or get_icons()
        self._browser = RadioBrowser()
        self._search_seq = 0

        self.grid_rowconfigure(4, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        tool_button(
            toolbar, self._icons, label="Refresh", icon="refresh", command=self._search,
            kind="soft", tooltip_text="Refresh the radio directory",
        ).pack(side="left", padx=(0, 4))

        self.filters = RemoteFilterBar(
            self, placeholder="Station name or tag…",
            clear_tooltip="Clear filters and show top stations",
            on_search=self._search, on_clear=self._clear_filters,
        )
        self.filters.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.query = self.filters.query
        self.country = self.filters.country
        self.btn_clear_filters = self.filters.clear_button

        self.status_label = ctk.CTkLabel(
            self, text="", anchor="w", text_color=theme.TEXT_DIM, font=theme.font(10), height=18
        )
        self.status_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 4))

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Search for a station to begin.",
            show_search=False, history=history, logos=logos,
        )
        self.list_view.grid(row=4, column=0, sticky="nsew")
        self.now_playing = NowPlayingBar(
            self, controller, self.list_view, logos, icons=self._icons,
            kind_label="Radio station",
        )
        self.now_playing.grid(row=3, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.now_playing.sync()
        controller.subscribe(self._sync_playing_row)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._search()

    # ------------------------------------------------------------- live search
    def focus_search(self) -> None:
        self.filters.focus_search()

    def _schedule_search(self) -> None:
        self.filters.schedule()

    def _cancel_scheduled(self) -> None:
        self.filters.cancel()

    def _clear_filters(self) -> None:
        self.filters.reset()
        self._search()

    def _search(self) -> None:
        self._cancel_scheduled()
        if self.filters.too_short():
            self.status_label.configure(text=f"Type at least {MIN_FILTER_CHARS} characters to search.")
            return
        query, country = self.filters.values()
        self._search_seq += 1
        seq = self._search_seq
        self.status_label.configure(text="Searching stations…")
        self._tasks.submit(
            lambda: self._search_worker(query, country),
            lambda result: self._on_results(result, seq),
            lambda exc: self._on_error(exc, seq),
        )

    def _search_worker(self, query: str, country: str):
        try:
            return self._browser.search(query, country), ""
        except UnknownCountry as exc:
            # Expected user input error; return it instead of letting the
            # generic task runner log an exception traceback.
            return [], str(exc)

    def _on_results(self, result, seq: int) -> None:
        if seq != self._search_seq:
            return
        items, error = result
        if error:
            self.list_view.set_items([])
            self.now_playing.items_changed()
            self.status_label.configure(text=error)
            return
        self.list_view.set_items(items)
        self.now_playing.items_changed(self.list_view.items)
        if items:
            query, country = self.filters.values()
            suffix = " · ".join(part for part in (query, country) if part)
            label = f"{len(items)} station(s)" + (f" · {suffix}" if suffix else "")
            self.status_label.configure(text=label)
        else:
            self.status_label.configure(text="No stations found in Radio Browser — try another filter.")

    def _on_error(self, exc: Exception, seq: int) -> None:
        if seq != self._search_seq:
            return
        self.status_label.configure(text=f"Radio Browser unavailable: {exc}")

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self._cancel_scheduled()

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _sync_playing_row(self) -> None:
        current = self._c.current
        self.list_view.set_current_item(current)
        self.now_playing.sync()
