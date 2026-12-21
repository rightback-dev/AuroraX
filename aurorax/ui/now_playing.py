"""Compact "now playing" strip for TV and Radio panels.

Shows the active channel/station with its logo and a Locate button that scrolls
the panel's list to the playing row, making it easy to find what is on air even
after scrolling or running a new search.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Sequence

import customtkinter as ctk

from aurorax.core.models import MediaItem, PlaybackStatus
from aurorax.services.controller import PlayerController
from aurorax.services.logos import LogoService
from aurorax.ui import theme
from aurorax.ui.media_list import MediaListView
from aurorax.ui.widgets import ElidedLabel, tool_button


class NowPlayingBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        controller: PlayerController,
        list_view: MediaListView,
        logos: LogoService,
        *,
        icons: dict | None = None,
        kind_label: str = "",
        on_locate: Callable[[], bool] | None = None,
        can_locate: Callable[[MediaItem], bool] | None = None,
    ) -> None:
        super().__init__(
            master, fg_color=theme.SURFACE_2, corner_radius=12,
            border_width=1, border_color=theme.BORDER, height=54,
        )
        self._c = controller
        self._list = list_view
        self._logos = logos
        self._icons = icons or {}
        self._kind_label = kind_label
        self._on_locate = on_locate
        self._can_locate = can_locate
        self._item: MediaItem | None = None
        self._shown_uri: str | None = None
        self._shown_stream_title = ""
        self._logo_img = None
        self._known_uris: set[str] = set()

        self.grid_propagate(False)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._pill = ctk.CTkLabel(
            self, text="ON AIR", width=64, height=22, corner_radius=7,
            fg_color=theme.ACCENT_SOFT, text_color=theme.ACCENT,
            font=theme.font(8, "bold"),
        )
        self._pill.grid(row=0, column=0, padx=(12, 9), pady=10, sticky="w")

        self._logo = tk.Label(
            self, text="", bg=theme.SURFACE_2, fg=theme.TEXT_MUTED,
            bd=0, highlightthickness=0,
        )
        self._logo.grid(row=0, column=1, padx=(0, 8))

        text = ctk.CTkFrame(self, fg_color="transparent")
        text.grid(row=0, column=2, sticky="ew", pady=6)
        text.grid_columnconfigure(0, weight=1)
        self._title = ElidedLabel(
            text, font=theme.font(12, "bold"), text_color=theme.TEXT,
            anchor="w", height=20,
        )
        self._title.grid(row=0, column=0, sticky="ew")
        self._details = ElidedLabel(
            text, font=theme.font(10), text_color=theme.TEXT_MUTED,
            anchor="w", height=16,
        )
        self._details.grid(row=1, column=0, sticky="ew")

        self._locate_btn = tool_button(
            self, self._icons, label="Locate", icon="search",
            command=self.locate, kind="soft", height=30,
            tooltip_text="Scroll the list to the currently playing item",
        )
        self._locate_btn.grid(row=0, column=3, padx=(8, 10))

        self.grid_remove()

    # ------------------------------------------------------------------ data
    @property
    def item(self) -> MediaItem | None:
        return self._item

    def items_changed(self, items: Sequence[MediaItem] = ()) -> None:
        """Remember items this panel has shown, then refresh the strip."""
        for item in items:
            self._known_uris.add(item.uri)
        self.sync()

    def sync(self) -> None:
        """Match the strip to the controller's current item and playback state."""
        current = self._c.current
        status = self._c.status
        if (
            current is None
            or status is PlaybackStatus.STOPPED
            or current.uri not in self._known_uris
        ):
            self._item = None
            self._shown_uri = None
            self._shown_stream_title = ""
            self.grid_remove()
            return
        self._item = current
        stream_title = self._c.stream_title
        new_item = current.uri != self._shown_uri
        if new_item or stream_title != self._shown_stream_title:
            self._shown_stream_title = stream_title
            if new_item:
                self._shown_uri = current.uri
                if self._logos is not None:
                    self._logo_img = self._logos.photo(current, 30, self._on_logo_ready)
                    self._logo.configure(image=self._logo_img, text="")
                else:
                    self._logo.configure(image=None, text="")
            # Promote the live song/programme to the primary line; the channel
            # name moves to the secondary line underneath.
            if stream_title:
                self._title.set_text(stream_title)
                self._title.configure(text_color=theme.TEXT)
                details = [current.title]
                if self._kind_label:
                    details.append(self._kind_label)
                if current.group:
                    details.append(current.group)
            else:
                self._title.set_text(current.title)
                self._title.configure(text_color=theme.TEXT)
                details = []
                if self._kind_label:
                    details.append(self._kind_label)
                if current.group:
                    details.append(current.group)
            self._details.set_text(" · ".join(details))
            self._details.configure(text_color=theme.TEXT_MUTED)
        if status is PlaybackStatus.PAUSED:
            self._pill.configure(
                text="PAUSED", fg_color=theme.SURFACE_3, text_color=theme.TEXT_MUTED,
            )
        else:
            self._pill.configure(
                text="ON AIR", fg_color=theme.ACCENT_SOFT, text_color=theme.ACCENT,
            )
        self._update_locate_state()
        self.grid()

    def _on_logo_ready(self, _path=None) -> None:
        if self._item is None or self._logos is None:
            return
        try:
            self._logo_img = self._logos.photo(self._item, 30, self._on_logo_ready)
            self._logo.configure(image=self._logo_img, text="")
        except tk.TclError:
            pass

    # --------------------------------------------------------------- locating
    def _index_in_list(self) -> int | None:
        if self._item is None:
            return None
        for index, candidate in enumerate(self._list.items):
            if candidate.uri == self._item.uri:
                return index
        return None

    def _is_locatable(self) -> bool:
        if self._item is None:
            return False
        if self._index_in_list() is not None:
            return True
        if self._can_locate is not None:
            try:
                return bool(self._can_locate(self._item))
            except Exception:  # noqa: BLE001 - locating is a convenience
                return False
        return False

    def _update_locate_state(self) -> None:
        try:
            self._locate_btn.configure(state="normal" if self._is_locatable() else "disabled")
        except tk.TclError:
            pass

    def locate(self) -> bool:
        """Select and reveal the playing row, returning True when found."""
        if self._item is None:
            return False
        index = self._index_in_list()
        if index is None and self._on_locate is not None:
            try:
                restored = bool(self._on_locate())
            except Exception:  # noqa: BLE001
                restored = False
            if restored:
                index = self._index_in_list()
        if index is None:
            self._update_locate_state()
            return False
        self._list.reveal_index(index)
        self._update_locate_state()
        return True
