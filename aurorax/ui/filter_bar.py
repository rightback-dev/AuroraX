"""Shared debounced search/filter bar for remote repository panels.

Radio and TV use the same controls, placeholders, timing and clear behaviour so
the two sections feel identical.
"""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from aurorax.ui import theme
from aurorax.ui.widgets import Tooltip, styled_entry

DEBOUNCE_MS = 450
MIN_FILTER_CHARS = 2


class RemoteFilterBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        *,
        placeholder: str,
        clear_tooltip: str,
        on_search,
        on_clear,
        debounce_ms: int = DEBOUNCE_MS,
        min_chars: int = MIN_FILTER_CHARS,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._on_search = on_search
        self._on_clear = on_clear
        self._debounce_ms = int(debounce_ms)
        self.min_chars = int(min_chars)
        self._after_id: str | None = None

        self.grid_columnconfigure(0, weight=1)
        self.query = styled_entry(
            self, placeholder_text=placeholder, height=34, font_size=12,
        )
        self.query.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.query.bind("<Return>", lambda _e: self.trigger())
        self.query.bind("<KeyRelease>", self._on_key)

        self.country = styled_entry(
            self, placeholder_text="Country…", height=34, font_size=12, width=118,
        )
        self.country.grid(row=0, column=1, padx=(0, 6))
        self.country.bind("<Return>", lambda _e: self.trigger())
        self.country.bind("<KeyRelease>", self._on_key)
        Tooltip(self.country, "Country name (e.g. Italy) or 2-letter code (IT)")

        self.clear_button = ctk.CTkButton(
            self, text="✕", width=34, height=34, corner_radius=10,
            border_spacing=0, font=theme.font(10, "bold"),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT_MUTED, command=self.clear,
        )
        self.clear_button.grid(row=0, column=2)
        Tooltip(self.clear_button, clear_tooltip)
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ------------------------------------------------------------- public API
    def focus_search(self) -> None:
        self.query.focus_set()
        self.query.icursor("end")

    def values(self) -> tuple[str, str]:
        return self.query.get().strip(), self.country.get().strip()

    def too_short(self) -> bool:
        query, country = self.values()
        return bool(
            (query and len(query) < self.min_chars)
            or (country and len(country) < self.min_chars)
        )

    def schedule(self) -> None:
        self.cancel()
        try:
            self._after_id = self.after(self._debounce_ms, self._fire)
        except tk.TclError:
            self._after_id = None

    def cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def trigger(self) -> None:
        self.cancel()
        if self._on_search is not None:
            self._on_search()

    def reset(self) -> None:
        """Clear both entries without triggering a search."""
        self.cancel()
        # CTkEntry.get() returns "" while only the placeholder is displayed;
        # calling delete() in that state erases the placeholder until refocus.
        if self.query.get():
            self.query.delete(0, "end")
        if self.country.get():
            self.country.delete(0, "end")

    def clear(self) -> None:
        self.reset()
        if self._on_clear is not None:
            self._on_clear()

    # -------------------------------------------------------------- internals
    def _fire(self) -> None:
        self._after_id = None
        if self._on_search is not None:
            self._on_search()

    def _on_key(self, event) -> None:
        if event.keysym in ("Return", "KP_Enter"):
            return
        if event.keysym == "Escape":
            if self.query.get() or self.country.get():
                self.clear()
            try:
                self.winfo_toplevel().focus_set()
            except tk.TclError:
                pass
            return "break"
        self.schedule()

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self.cancel()
