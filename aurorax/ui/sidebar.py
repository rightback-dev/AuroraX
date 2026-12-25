"""Navigation sidebar and the shared library panel.

The app keeps navigation in its own calm column on the left, close to the
familiar desktop player layout. The panel on the right is just the active
section's content card, so tabs and navigation stay independent.
"""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from aurorax.ui import theme
from aurorax.ui.icons import tinted_icon
from aurorax.ui.widgets import Tooltip

SECTIONS = (
    ("Playlist", "playlist", "Your queue, files and stream links (Alt+1)"),
    ("Folder", "folder", "Browse and play a local folder (Alt+2)"),
    ("Recent", "recent", "Recently played items (Alt+3)"),
    ("Favorites", "star", "Starred channels and tracks (Alt+4)"),
    ("Watch Later", "save", "Saved streams and playlists (Alt+5)"),
    ("Downloads", "download", "Downloaded YouTube videos (Alt+6)"),
    ("TV", "tv", "Live TV / IPTV channels (Alt+7)"),
    ("Radio", "radio", "Internet radio directory (Alt+8)"),
    ("YouTube", "youtube", "Search YouTube videos, music and playlists (Alt+9)"),
)

_NAV_GROUPS = (
    ("LIBRARY", ("Playlist", "Folder", "Recent", "Favorites", "Watch Later", "Downloads")),
    ("LIVE & ONLINE", ("TV", "Radio", "YouTube")),
)

_ICON_PX = 18


class NavigationSidebar(ctk.CTkFrame):
    """Vertical section switcher with labelled items grouped by purpose."""

    def __init__(self, master, *, on_select=None, width: int = 168) -> None:
        super().__init__(
            master, width=width, fg_color=theme.SURFACE, corner_radius=14,
            border_width=1, border_color=theme.BORDER,
        )
        self.grid_propagate(False)
        self._full_width = int(width)
        self._compact = False
        self._current: str | None = None
        self._on_select = on_select
        self._glyphs = {name: glyph for name, glyph, _hint in SECTIONS}
        self._hints = {name: hint for name, _glyph, hint in SECTIONS}
        self._icons_idle: dict[str, ctk.CTkImage] = {}
        self._icons_active: dict[str, ctk.CTkImage] = {}
        self._buttons: dict[str, ctk.CTkButton] = {}
        self._headings: list[ctk.CTkLabel] = []

        self._content = ctk.CTkFrame(self, fg_color="transparent")
        self._content.grid(row=0, column=0, sticky="nsew", padx=6, pady=8)
        self._content.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        row = 0
        for heading, names in _NAV_GROUPS:
            label = ctk.CTkLabel(
                self._content, text=heading, anchor="w",
                font=theme.font(9, "bold"), text_color=theme.TEXT_DIM,
            )
            label.grid(row=row, column=0, sticky="ew", padx=9, pady=(8 if row else 2, 5))
            self._headings.append(label)
            row += 1
            for name in names:
                idle = tinted_icon(self._glyphs[name], theme.TEXT_MUTED, (_ICON_PX, _ICON_PX))
                active = tinted_icon(self._glyphs[name], theme.ACCENT, (_ICON_PX, _ICON_PX))
                self._icons_idle[name] = idle
                self._icons_active[name] = active
                button = ctk.CTkButton(
                    self._content, text=name, image=idle, compound="left", anchor="w",
                    width=1, height=36, corner_radius=9, border_spacing=0,
                    font=theme.font(12), fg_color="transparent",
                    hover_color=theme.SURFACE_2, text_color=theme.TEXT_MUTED,
                    command=lambda value=name: self._select(value),
                )
                button.grid(row=row, column=0, sticky="ew", pady=1)
                Tooltip(button, self._hints[name])
                self._buttons[name] = button
                row += 1
        self._content.grid_rowconfigure(row, weight=1)

    def _select(self, name: str) -> None:
        if name == self._current:
            return
        if self._on_select is not None:
            self._on_select(name)

    def set_active(self, name: str) -> None:
        if name not in self._buttons:
            return
        self._current = name
        self._paint_buttons()

    def get(self) -> str | None:
        return self._current

    def _paint_buttons(self) -> None:
        for section, button in self._buttons.items():
            active = section == self._current
            button.configure(
                fg_color=theme.ACCENT_SOFT if active else "transparent",
                hover_color=theme.ACCENT_SOFT_HOVER if active else theme.SURFACE_2,
                text_color=theme.ACCENT if active else theme.TEXT_MUTED,
                image=self._icons_active[section] if active else self._icons_idle[section],
            )

    def set_compact(self, compact: bool) -> None:
        """Collapse to a narrow icon rail on tight windows."""
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        try:
            self.configure(width=64 if compact else self._full_width)
            for heading in self._headings:
                if compact:
                    heading.grid_remove()
                else:
                    heading.grid()
            for name, button in self._buttons.items():
                button.configure(
                    text="" if compact else name,
                    anchor="center" if compact else "w",
                    height=38 if compact else 36,
                    width=40 if compact else 1,
                )
            self._paint_buttons()
        except tk.TclError:
            pass

    def refresh_theme(self) -> None:
        """Re-tint section icons and recolour buttons after a theme change."""
        self.configure(fg_color=theme.SURFACE, border_color=theme.BORDER)
        self._content.configure(fg_color="transparent")
        for label in self._headings:
            label.configure(text_color=theme.TEXT_DIM)
        for name, glyph in self._glyphs.items():
            self._icons_active[name] = tinted_icon(glyph, theme.ACCENT, (_ICON_PX, _ICON_PX))
            self._icons_idle[name] = tinted_icon(glyph, theme.TEXT_MUTED, (_ICON_PX, _ICON_PX))
        self._paint_buttons()


class LibrarySidebar(ctk.CTkFrame):
    """The active section's content card beside the video stage."""

    def __init__(self, master, *, width: int = 372) -> None:
        super().__init__(
            master, width=width, fg_color=theme.SURFACE, corner_radius=14,
            border_width=1, border_color=theme.BORDER,
        )
        self.grid_propagate(False)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._frames: dict[str, ctk.CTkFrame] = {}
        self._current: str | None = None

        # Inset the transparent content wrapper so its rectangular children
        # cannot paint over the outer card's rounded corners and border.
        self._content = ctk.CTkFrame(self, fg_color="transparent")
        self._content.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
        self._content.grid_rowconfigure(0, weight=1)
        self._content.grid_columnconfigure(0, weight=1)

    def add_tab(self, name: str) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self._content, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="nsew")
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        self._frames[name] = frame
        if self._current is None:
            frame.grid_remove()
        return frame

    def get(self) -> str | None:
        return self._current

    def set(self, name: str) -> None:
        if name not in self._frames:
            return
        self._current = name
        for section, frame in self._frames.items():
            if section == name:
                frame.grid()
            else:
                frame.grid_remove()

    def refresh_theme(self) -> None:
        self.configure(fg_color=theme.SURFACE, border_color=theme.BORDER)
        self._content.configure(fg_color="transparent")
