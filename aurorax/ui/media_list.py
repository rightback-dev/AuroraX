"""Shared list of MediaItems used by every panel.

A Canvas (rather than a Treeview) is used because Tk's Treeview can't put a
per-row image in a chosen column - channel logos need exactly that. Drawing the
rows ourselves also keeps large IPTV lists cheap: only visible rows exist.
"""
from __future__ import annotations

import logging
import math
import tkinter as tk
from typing import Callable, Sequence

import customtkinter as ctk

from aurorax.core.formatting import format_time
from aurorax.core.models import MediaItem
from aurorax.services.audio_convert import is_convertible_video_item
from aurorax.services.logos import LogoService
from aurorax.services.ytdlp import is_youtube_playlist_url, is_youtube_url
from aurorax.storage.history import HistoryStore
from aurorax.ui import theme
from aurorax.ui.popup_menu import PopupMenu
from aurorax.ui.widgets import Tooltip, styled_entry

log = logging.getLogger(__name__)

# Column x offsets (px) are resolved against the current widget width on draw.
_STAR_X = 20
_LOGO_X = 42
_TITLE_X = 78
_GROUP_FRACTION = 0.56
_ROW_H = 44
_MIN_GROUP_X = 220


class MediaListView(ctk.CTkFrame):
    def __init__(
        self,
        master,
        on_activate: Callable[[int], None],
        *,
        show_search: bool = True,
        empty_text: str = "Nothing here yet.",
        search_placeholder: str = "Search…",
        history: HistoryStore | None = None,
        logos: LogoService | None = None,
        on_favorite_changed: Callable[[], None] | None = None,
        favorite_source: Callable[[], set[str]] | None = None,
        on_toggle_favorite: Callable[[MediaItem, bool], None] | None = None,
        on_reorder: Callable[[int, int], None] | None = None,
        on_items_changed: Callable[[], None] | None = None,
        progress_source: Callable[[str], tuple[float, float] | None] | None = None,
        group_min_x: int = _MIN_GROUP_X,
        group_fraction: float = _GROUP_FRACTION,
        group_header: str = "GROUP / PATH",
        show_header_count: bool = True,
        search_pady: tuple[int, int] = (8, 6),
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._on_activate = on_activate
        self._history = history
        self._logos = logos
        self._favorite_source = favorite_source
        self._on_toggle_favorite = on_toggle_favorite
        self._on_reorder = on_reorder
        self._on_items_changed = on_items_changed
        self._progress_source = progress_source
        self._drag_origin: tuple[int, int, int] | None = None  # (item index, start x, start y)
        self._drag_droprow: int | None = None
        self._drag_active = False
        self.on_favorite_changed = on_favorite_changed
        # Optional batch actions supplied by App (context menu + keyboard).
        self.on_add_to_playlist: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_add_to_favorites: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_delete: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_save_later: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_reset_position: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_download: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_download_playlists: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_convert_to_audio: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_choose_video_file: Callable[[], None] | None = None
        self.on_rename: Callable[[tuple[MediaItem, ...]], None] | None = None
        self.on_selection_changed: Callable[[], None] | None = None
        self._group_min_x = int(group_min_x)
        self._group_fraction = float(group_fraction)
        self._show_header_count = bool(show_header_count)
        self._items: list[MediaItem] = []
        self._items_tuple: tuple[MediaItem, ...] = ()
        self._search_blob: list[str] | None = None
        self._index_by_uri: dict[str, int] = {}
        self._visible: list[int] = []  # visible row -> index into self._items
        self._row_of: dict[int, int] = {}  # item index -> visible row
        self._favorites: set[str] = set()
        self._current: int | None = None
        self._selected: int | None = None  # primary selection (anchor for Shift ranges)
        self._selected_set: set[int] = set()
        self._hover: int | None = None
        self._empty_text = empty_text
        self._scrollregion: tuple[int, int, int, int] | None = None
        self._paint_after: str | None = None
        self._trunc_cache: dict[tuple, str] = {}
        # Keep the currently painted row logos alive even if LogoService's LRU
        # evicts a PhotoImage while it is still visible on the canvas.
        self._painted_photos: list = []
        self._tip_after: str | None = None
        self._tip_window: tk.Toplevel | None = None
        self._tip_item: str | None = None

        self.grid_columnconfigure(0, weight=1)
        row = 0
        if show_search:
            # Avoid textvariable: CTkEntry only draws its placeholder when no
            # textvariable is attached, and the placeholder is read as "" by get().
            search_row = ctk.CTkFrame(self, fg_color="transparent")
            search_row.grid(row=row, column=0, columnspan=2, sticky="ew", padx=(8, 8), pady=search_pady)
            search_row.grid_columnconfigure(0, weight=1)
            self.search_entry: ctk.CTkEntry | None = styled_entry(
                search_row, placeholder_text=search_placeholder, height=34, font_size=12,
            )
            self.search_entry.bind("<KeyRelease>", lambda _e: self._rebuild_rows())
            self.search_entry.bind("<Escape>", self._clear_search)
            self.search_entry.grid(row=0, column=0, sticky="ew")
            clear = ctk.CTkButton(
                search_row, text="✕", width=34, height=34, corner_radius=10,
                border_spacing=0, font=theme.font(10, "bold"),
                fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
                text_color=theme.TEXT_MUTED, command=self._clear_search,
            )
            clear.grid(row=0, column=1, padx=(6, 0))
            Tooltip(clear, "Clear search (Esc)")
            row += 1
        else:
            self.search_entry = None

        header = ctk.CTkFrame(self, height=22, fg_color="transparent", corner_radius=0)
        header.grid(row=row, column=0, columnspan=2, sticky="ew", padx=(8, 8))
        header.grid_propagate(False)
        for x, anchor, text in ((_STAR_X, "center", "★"), (_LOGO_X, "w", ""), (_TITLE_X, "w", "TITLE")):
            ctk.CTkLabel(header, text=text, font=theme.font(9, "bold"), text_color=theme.TEXT_DIM,
                         anchor=anchor).place(x=x, rely=0.5, y=0, anchor="w" if anchor == "w" else "center")
        self._header_group = ctk.CTkLabel(
            header, text=group_header, font=theme.font(9, "bold"), text_color=theme.TEXT_DIM,
            anchor="w",
        )
        self._header_group.place(x=self._group_min_x, rely=0.5, y=0, anchor="w")
        self._header_count = ctk.CTkLabel(
            header, text="", font=theme.font(9, "bold"), text_color=theme.TEXT_DIM,
            anchor="e",
        )
        if self._show_header_count:
            self._header_count.place(relx=1.0, x=-8, rely=0.5, y=0, anchor="e")
        row += 1

        self.grid_rowconfigure(row, weight=1)
        self.canvas = tk.Canvas(self, bg=theme.ODD_ROW, highlightthickness=0, bd=0)
        self.canvas.grid(row=row, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        self.scrollbar = ctk.CTkScrollbar(self, orientation="vertical", command=self.canvas.yview,
                                          fg_color=theme.SURFACE, button_color=theme.SURFACE_3,
                                          button_hover_color=theme.BORDER)
        self.scrollbar.grid(row=row, column=1, sticky="ns", pady=(0, 8), padx=(4, 8))
        self.canvas.configure(yscrollcommand=self._on_scroll)

        self.canvas.bind("<Configure>", lambda _e: self._request_paint())
        self.canvas.bind("<Button-1>", self._on_click, add="+")
        self.canvas.bind("<Button-1>", lambda _e: self._hide_tooltip(), add="+")
        self.canvas.bind("<Button-3>", lambda _e: self._hide_tooltip(), add="+")
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<Return>", lambda _e: self._activate_selected())
        self.canvas.bind("<Up>", lambda e: self._move_selection(-1, extend=bool(int(e.state) & 0x0001)))
        self.canvas.bind("<Down>", lambda e: self._move_selection(1, extend=bool(int(e.state) & 0x0001)))
        self.canvas.bind("<Control-a>", self._select_all)
        self.canvas.bind("<Delete>", self._on_delete_key)
        self.canvas.bind("<F2>", self._on_rename_key)
        self.canvas.bind("<s>", self._on_star_key)
        self.canvas.bind("<S>", self._on_star_key)
        self.canvas.bind("<a>", self._on_add_key)
        self.canvas.bind("<A>", self._on_add_key)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda _e: self._hide_tooltip(), add="+")
        self.canvas.bind("<Button-5>", lambda _e: self._hide_tooltip(), add="+")
        self.canvas.bind("<Button-4>", lambda _e: self.canvas.yview_scroll(-3, "units"))
        self.canvas.bind("<Button-5>", lambda _e: self.canvas.yview_scroll(3, "units"))
        if self._on_reorder is not None:
            self.canvas.bind("<ButtonPress-1>", self._on_drag_press, add="+")
            self.canvas.bind("<B1-Motion>", self._on_drag_motion, add="+")
            self.canvas.bind("<ButtonRelease-1>", self._on_drag_release, add="+")
            self.canvas.bind("<Escape>", self._cancel_drag, add="+")
            self.canvas.bind("<Alt-Up>", lambda _e: self._reorder_selected(-1))
            self.canvas.bind("<Alt-Down>", lambda _e: self._reorder_selected(1))
            self.canvas.bind("<Control-Shift-Up>", lambda _e: self._reorder_selected_block(-1))
            self.canvas.bind("<Control-Shift-Down>", lambda _e: self._reorder_selected_block(1))
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ------------------------------------------------------------------ data
    def set_items(self, items: Sequence[MediaItem]) -> None:
        current = self._items[self._current] if self._current is not None and 0 <= self._current < len(self._items) else None
        selected = self._items[self._selected] if self._selected is not None and 0 <= self._selected < len(self._items) else None
        selected_uris = {
            self._items[index].uri for index in self._selected_set
            if 0 <= index < len(self._items)
        }
        self._items = list(items)
        self._items_tuple = tuple(self._items)
        self._index_by_uri = {}
        for index, item in enumerate(self._items):
            self._index_by_uri.setdefault(item.uri, index)
        # Built lazily on the first search: large IPTV lists should not pay
        # for thousands of search strings when they are only browsed.
        self._search_blob = None
        self._load_favorites()
        self._current = self._index_by_uri.get(current.uri) if current is not None else None
        self._selected_set = {
            self._index_by_uri[uri] for uri in selected_uris if uri in self._index_by_uri
        }
        primary = self._index_by_uri.get(selected.uri) if selected is not None else None
        self._selected = (
            primary if primary in self._selected_set
            else (min(self._selected_set) if self._selected_set else None)
        )
        self._rebuild_rows()
        if callable(self._on_items_changed):
            self._on_items_changed()

    def set_empty_text(self, text: str) -> None:
        """Change the empty-list message for the current panel view."""
        self._empty_text = str(text or "")
        self._request_paint()

    def set_group_header(self, text: str) -> None:
        """Change the group column heading (e.g. playlists vs. videos)."""
        try:
            self._header_group.configure(text=str(text or ""))
        except tk.TclError:
            pass

    def _notify_selection(self) -> None:
        callback = self.on_selection_changed
        if callable(callback):
            try:
                callback()
            except Exception:  # noqa: BLE001 - selection display is best-effort
                log.debug("selection callback failed", exc_info=True)

    def refresh_favorites(self) -> None:
        """Re-read favourites after another panel toggled a star."""
        self._load_favorites()
        self._request_paint()

    def set_current(self, index: int | None) -> None:
        changed = index != self._current
        self._current = index
        if changed:
            self._request_paint()
        if index is not None:
            row = self._row_of.get(index)
            if row is not None:
                top = row * _ROW_H
                bottom = top + _ROW_H
                view_top, view_bottom = self.canvas.yview()
                if view_bottom - view_top:
                    total = len(self._visible) * _ROW_H
                    if top / total < view_top:
                        self.canvas.yview_moveto(top / total)
                    elif bottom / total > view_bottom:
                        self.canvas.yview_moveto(bottom / total - (view_bottom - view_top))

    def set_current_item(self, item: MediaItem | None) -> None:
        """Highlight a MediaItem by URI without scanning the whole list."""
        if item is None:
            self.set_current(None)
        else:
            self.set_current(self._index_by_uri.get(item.uri))

    def selected_index(self) -> int | None:
        return self._selected

    def selected_indices(self) -> list[int]:
        """Selected item indices in visible row order (empty when none)."""
        return [index for index in self._visible if index in self._selected_set]

    def selected_items(self) -> tuple[MediaItem, ...]:
        """Selected MediaItems in visible row order."""
        return tuple(self._items[index] for index in self.selected_indices())

    def set_selected_indices(self, indices) -> None:
        """Replace the selection with ``indices`` (used by Ctrl+A / multi-add)."""
        self._selected_set = {
            index for index in indices if 0 <= index < len(self._items)
        }
        self._selected = min(self._selected_set) if self._selected_set else None
        self._notify_selection()
        self._request_paint()

    def _select_all(self, _event=None):
        self.set_selected_indices(range(len(self._visible)))
        return "break"

    @property
    def items(self) -> tuple[MediaItem, ...]:
        # Cached: panels pass this around on every controller notification.
        return self._items_tuple

    def __len__(self) -> int:
        return len(self._items)

    # ---------------------------------------------------------------- render
    def _load_favorites(self) -> None:
        if self._favorite_source is not None:
            try:
                self._favorites = {str(uri) for uri in self._favorite_source()}
            except Exception:  # noqa: BLE001 - a closed/broken store must not stop rendering
                log.debug("could not load saved favourites", exc_info=True)
                self._favorites = set()
            return
        if self._history is None:
            self._favorites = set()
            return
        try:
            loader = getattr(self._history, "favorite_uris", None)
            if callable(loader):
                self._favorites = set(loader())
            else:
                self._favorites = {item.uri for item in self._history.favorites()}
        except Exception:  # noqa: BLE001 - a closed/broken DB must not stop rendering
            log.debug("could not load favourites", exc_info=True)
            self._favorites = set()

    def _search_query(self) -> str:
        return self.search_entry.get().strip() if self.search_entry is not None else ""

    def focus_search(self) -> None:
        if self.search_entry is not None:
            self.search_entry.focus_set()
            self.search_entry.select_range(0, "end")
            self.search_entry.icursor("end")

    def _clear_search(self, _event=None):
        if self.search_entry is not None:
            # CTkEntry.get() is "" while only its placeholder is shown; deleting
            # then would wipe the placeholder text until the field is refocused.
            if self.search_entry.get():
                self.search_entry.delete(0, "end")
            self._rebuild_rows()
        return "break"

    def _rebuild_rows(self) -> None:
        tokens = self._search_query().lower().split()
        if tokens:
            if self._search_blob is None:
                self._search_blob = [
                    f"{item.title} {item.group or ''} {item.uri}".lower()
                    for item in self._items
                ]
            blob = self._search_blob
            self._visible = [
                index for index, haystack in enumerate(blob)
                if all(token in haystack for token in tokens)
            ]
        else:
            self._visible = list(range(len(self._items)))
        self._row_of = {index: row for row, index in enumerate(self._visible)}
        self._selected_set &= self._row_of.keys()
        if self._selected not in self._selected_set:
            self._selected = min(self._selected_set) if self._selected_set else None
        self._update_count_label(tokens=bool(tokens))
        self._notify_selection()
        self._request_paint()

    def _update_count_label(self, *, tokens: bool) -> None:
        if not self._show_header_count:
            return
        total = len(self._items)
        if not total:
            text, colour = "", theme.TEXT_DIM
        elif tokens:
            shown = len(self._visible)
            text = f"{shown:,} / {total:,}"
            colour = theme.ACCENT if shown else theme.TEXT_DIM
        else:
            text = f"{total:,} item" if total == 1 else f"{total:,} items"
            colour = theme.TEXT_DIM
        try:
            self._header_count.configure(text=text, text_color=colour)
        except tk.TclError:
            pass

    def _request_paint(self) -> None:
        # Coalesce bursts of scroll / motion / logo events into one repaint.
        if self._paint_after is None:
            try:
                self._paint_after = self.after_idle(self._run_paint)
            except tk.TclError:
                self._paint_after = None

    def _run_paint(self) -> None:
        self._paint_after = None
        self._paint()

    @staticmethod
    def _fit_text(text: str, font, max_px: int, cache: dict[tuple, str],
                  size: int, weight: str = "normal") -> str:
        """Shorten text with an ellipsis until it fits in ``max_px`` pixels."""
        text = text or ""
        max_px = int(max_px)
        if max_px <= 0 or not text:
            return ""
        key = (text, size, weight, max_px)
        cached = cache.get(key)
        if cached is not None:
            return cached
        try:
            if font.measure(text) <= max_px:
                result = text
            else:
                ellipsis = "…"
                if font.measure(ellipsis) > max_px:
                    result = ""
                else:
                    low, high = 0, len(text)
                    while low < high:
                        mid = (low + high + 1) // 2
                        if font.measure(text[:mid].rstrip() + ellipsis) <= max_px:
                            low = mid
                        else:
                            high = mid - 1
                    result = text[:low].rstrip() + ellipsis
        except tk.TclError:
            result = text if len(text) <= 90 else text[:89] + "…"
        if len(cache) > 4000:  # keep resizing from growing this without bound
            cache.clear()
        cache[key] = result
        return result

    def _paint(self) -> None:
        canvas = self.canvas
        try:
            canvas.delete("all")
            width = canvas.winfo_width() or 400
        except tk.TclError:
            return
        self._painted_photos.clear()
        group_x = max(self._group_min_x, int(width * self._group_fraction))
        show_group = group_x > _TITLE_X + 120 and width - group_x > 40
        try:
            if show_group:
                self._header_group.place_configure(x=group_x)
            else:
                self._header_group.place_forget()
        except tk.TclError:
            pass
        if width < 50:
            return
        if not self._visible:
            message = "No matches" if self._items and self._search_query() else self._empty_text
            available = max(40, width - 40)
            font = theme.font(12)
            words = " ".join(str(message).split()).split()
            lines: list[str] = []
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip()
                try:
                    fits = font.measure(candidate) <= available
                except tk.TclError:
                    fits = len(candidate) <= 48
                if fits:
                    current = candidate
                else:
                    if current:
                        lines.append(current)
                    current = word
            if current:
                lines.append(current)
            # At most two lines, and every line is ellipsized so even a single
            # long word or a very narrow panel cannot spill past the canvas.
            if len(lines) > 2:
                lines = [lines[0], " ".join(lines[1:])]
            lines = [
                self._fit_text(line, font, available, self._trunc_cache, 12)
                for line in lines
            ]
            line_h = 20
            view_h = max(60, canvas.winfo_height() or 0)
            start = max(16, (view_h - len(lines) * line_h) // 2)
            for index, line in enumerate(lines):
                canvas.create_text(
                    width / 2, start + index * line_h, text=line,
                    fill=theme.TEXT_MUTED, font=font, anchor="n", justify="center",
                )
            self._set_scrollregion((0, 0, width, view_h))
            return

        total = len(self._visible) * _ROW_H
        self._set_scrollregion((0, 0, width, total))
        top = canvas.canvasy(0)
        first = max(0, int(top // _ROW_H) - 1)
        last = min(len(self._visible), first + int(math.ceil(canvas.winfo_height() / _ROW_H)) + 3)
        title_font = theme.font(12)
        group_font = theme.font(11)
        badge_font = theme.font(9)
        for row in range(first, last):
            index = self._visible[row]
            item = self._items[index]
            y = row * _ROW_H
            info = self._progress_source(item.uri) if self._progress_source is not None else None
            has_badge = info is not None and info[0] > 3.0
            reserve = 104 if has_badge else 8
            title_max = (group_x - 10 if show_group else width - reserve) - _TITLE_X
            group_max = width - group_x - reserve
            colour = self._row_colour(row, index)
            if colour != theme.ODD_ROW:
                # Crisp flat rectangles: smooth/polygon pills looked fuzzy at
                # fractional scroll offsets and didn't match the flat list.
                canvas.create_rectangle(
                    4, y + 2, width - 4, y + _ROW_H - 2,
                    fill=colour, outline="", tags=("row",),
                )
            if index == self._current:
                canvas.create_rectangle(
                    7, y + 13, 10, y + _ROW_H - 13, fill=theme.ACCENT, outline="",
                )
            favourite = item.uri in self._favorites
            canvas.create_text(
                _STAR_X, y + _ROW_H / 2, text="★" if favourite else "☆",
                fill=theme.STAR if favourite else theme.TEXT_DIM, font=theme.font(14),
            )
            if self._logos is not None:
                image = self._logos.photo(item, 24, self._on_logo_ready)
                self._painted_photos.append(image)
                canvas.create_image(_LOGO_X, y + _ROW_H / 2, image=image, anchor="w")
            text_colour = theme.ACCENT if index == self._current else theme.TEXT
            title = self._fit_text(item.title, title_font, title_max, self._trunc_cache, 12)
            canvas.create_text(
                _TITLE_X, y + _ROW_H / 2, text=title, anchor="w", fill=text_colour, font=title_font
            )
            if show_group and item.group and group_max >= 50:
                group = self._fit_text(item.group, group_font, group_max, self._trunc_cache, 11)
                canvas.create_text(
                    group_x, y + _ROW_H / 2, text=group, anchor="w",
                    fill=theme.TEXT_MUTED, font=group_font,
                )
            if has_badge:
                badge = f"{format_time(info[0])} / {format_time(info[1])}"
                canvas.create_text(
                    width - 10, y + _ROW_H / 2, text=badge, anchor="e",
                    fill=theme.ACCENT, font=badge_font,
                )
        if self._drag_active and self._drag_droprow is not None:
            dy = self._drag_droprow * _ROW_H
            canvas.create_rectangle(
                6, dy - 1, width - 6, dy + 1, fill=theme.ACCENT, outline="",
                tags=("drop-indicator",),
            )

    def _set_scrollregion(self, region: tuple[int, int, int, int]) -> None:
        # configure() fires yscrollcommand; only touch it when it really changed,
        # otherwise _on_scroll -> _paint -> configure becomes an endless loop.
        if region != self._scrollregion:
            self._scrollregion = region
            self.canvas.configure(scrollregion=region)

    def _row_colour(self, row: int, index: int) -> str:
        if index == self._current:
            return theme.ACCENT_SOFT
        if index in self._selected_set:
            return theme.SURFACE_3
        if row == self._hover:
            return theme.SURFACE_2
        return theme.ODD_ROW

    # ------------------------------------------------------------- interaction
    def _row_at(self, y: int) -> int | None:
        row = int((self.canvas.canvasy(y)) // _ROW_H)
        return row if 0 <= row < len(self._visible) else None

    def _on_click(self, event) -> None:
        row = self._row_at(event.y)
        if row is None:
            return
        index = self._visible[row]
        if event.x <= _STAR_X + 12:
            self._toggle_favourite(index)
            return
        state = int(getattr(event, "state", 0) or 0)
        ctrl = bool(state & 0x0004)
        shift = bool(state & 0x0001)
        if ctrl:
            if index in self._selected_set:
                self._selected_set.discard(index)
            else:
                self._selected_set.add(index)
            self._selected = index if index in self._selected_set else (
                min(self._selected_set) if self._selected_set else None
            )
        elif shift and self._selected is not None and self._selected in self._row_of:
            anchor = self._row_of[self._selected]
            lo, hi = sorted((anchor, row))
            self._selected_set = set(self._visible[lo:hi + 1])
            self._selected = index
        else:
            self._selected_set = {index}
            self._selected = index
        self.canvas.focus_set()
        self._notify_selection()
        self._request_paint()

    def reveal_index(self, index: int) -> None:
        """Select an item and scroll it into view (e.g. first video of a new playlist)."""
        if not (0 <= index < len(self._items)):
            return
        self._selected_set = {index}
        self._selected = index
        row = self._row_of.get(index)
        if row is not None:
            total = len(self._visible) * _ROW_H
            if total > 0:
                self.canvas.yview_moveto(max(0.0, min(1.0, max(0, row - 2) * _ROW_H / total)))
        self.canvas.focus_set()
        self._notify_selection()
        self._request_paint()

    def _on_double_click(self, event) -> None:
        if event.x <= _STAR_X + 12:
            return  # starring must not start playback on the second click
        row = self._row_at(event.y)
        if row is not None:
            self._selected_set = {self._visible[row]}
            self._selected = self._visible[row]
            self._request_paint()
            self._activate_selected()

    def _on_motion(self, event) -> None:
        if self._drag_active:
            self._hide_tooltip()
            return
        self._schedule_tooltip(event)
        row = self._row_at(event.y)
        if row != self._hover:
            self._set_hover(row)
            self.canvas.configure(
                cursor="fleur" if self._on_reorder is not None else (
                    "hand2" if event.x <= _STAR_X + 12 else ""
                )
            )

    def _on_drag_press(self, event) -> None:
        if (
            self._on_reorder is None
            or event.x <= _STAR_X + 12
            or int(getattr(event, "state", 0) or 0) & 0x0005  # Shift / Ctrl
        ):
            return
        row = self._row_at(event.y)
        self._drag_origin = (self._visible[row], event.x, event.y) if row is not None else None
        self._drag_droprow = None
        self._drag_active = False

    def _drop_row_at(self, y: int) -> int:
        """Boundary index (0..len(visible)) where the dragged row would land."""
        rows = len(self._visible)
        if rows == 0:
            return 0
        cy = self.canvas.canvasy(y)
        row = int(cy // _ROW_H)
        if row < 0:
            return 0
        if row >= rows:
            return rows
        return row + (1 if cy - row * _ROW_H > _ROW_H / 2 else 0)

    def _to_index_for_drop(self, from_index: int, drop_row: int) -> int:
        """Translate a visible boundary into the post-removal target index."""
        visible = self._visible
        if drop_row < len(visible):
            target_abs = visible[drop_row]
        elif visible:
            target_abs = visible[-1] + 1
        else:
            target_abs = len(self._items)
        return target_abs - 1 if from_index < target_abs else target_abs

    def _on_drag_motion(self, event) -> None:
        origin = self._drag_origin
        if self._on_reorder is None or origin is None:
            return
        from_index, start_x, start_y = origin
        if not self._drag_active:
            if abs(event.y - start_y) <= 5 and abs(event.x - start_x) <= 5:
                return
            self._drag_active = True
            self.canvas.configure(cursor="fleur")
        height = self.canvas.winfo_height()
        if event.y < 14:
            self.canvas.yview_scroll(-1, "units")
        elif event.y > height - 14:
            self.canvas.yview_scroll(1, "units")
        drop_row = self._drop_row_at(event.y)
        if drop_row != self._drag_droprow:
            self._drag_droprow = drop_row
            self._request_paint()

    def _on_drag_release(self, event) -> None:
        origin = self._drag_origin
        if self._on_reorder is not None and self._drag_active and origin is not None:
            to_index = self._to_index_for_drop(origin[0], self._drop_row_at(event.y))
            self._cancel_drag()
            if to_index != origin[0]:
                self._on_reorder(origin[0], to_index)
            return
        self._cancel_drag()

    def _on_leave(self, _event=None) -> None:
        self._hide_tooltip()
        if self._drag_active:
            self._cancel_drag()
        self._set_hover(None)

    def _schedule_tooltip(self, event) -> None:
        if self._tip_after is not None:
            try:
                self.after_cancel(self._tip_after)
            except tk.TclError:
                pass
            self._tip_after = None
        row = self._row_at(event.y)
        item = self._items[self._visible[row]] if row is not None else None
        key = item.uri if item is not None else None
        if key is None:
            self._hide_tooltip()
            return
        if key == self._tip_item and self._tip_window is not None:
            return
        self._hide_tooltip()
        self._tip_item = key
        root_x, root_y = int(event.x_root), int(event.y_root)
        try:
            self._tip_after = self.after(
                550,
                lambda it=item, x=root_x, y=root_y: self._show_tooltip(it, x, y),
            )
        except tk.TclError:
            self._tip_after = None

    def _show_tooltip(self, item: MediaItem, x: int, y: int) -> None:
        self._tip_after = None
        if self._tip_item != item.uri or self._tip_window is not None:
            return
        text = item.title + (f"\n{item.group}" if item.group else "")
        window = tk.Toplevel(self)
        window.overrideredirect(True)
        try:
            window.attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(window, bg=theme.BORDER, bd=0)
        frame.pack()
        tk.Label(
            frame, text=text, bg=theme.SURFACE_3, fg=theme.TEXT,
            font=theme.font(11), justify="left", anchor="w",
            wraplength=380, padx=10, pady=6,
        ).pack(padx=1, pady=1)
        window.update_idletasks()
        w, h = window.winfo_reqwidth(), window.winfo_reqheight()
        sw, sh = window.winfo_screenwidth(), window.winfo_screenheight()
        window.geometry(
            f"+{max(4, min(x + 14, sw - w - 4))}+{max(4, min(y + 20, sh - h - 4))}"
        )
        self._tip_window = window

    def _hide_tooltip(self) -> None:
        if self._tip_after is not None:
            try:
                self.after_cancel(self._tip_after)
            except tk.TclError:
                pass
            self._tip_after = None
        window, self._tip_window = self._tip_window, None
        self._tip_item = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _cancel_drag(self, _event=None) -> None:
        active = self._drag_active
        self._drag_origin = None
        self._drag_droprow = None
        self._drag_active = False
        if active:
            try:
                self.canvas.configure(cursor="")
            except tk.TclError:
                pass
            self._request_paint()

    def _reorder_selected(self, step: int) -> None:
        """Keyboard reorder of the selected row (Alt+Up / Alt+Down)."""
        if self._on_reorder is None or self._selected is None or not self._visible:
            return
        row = self._row_of.get(self._selected)
        if row is None:
            return
        target_row = min(len(self._visible) - 1, max(0, row + step))
        to_index = self._visible[target_row]
        if to_index != self._selected:
            self._on_reorder(self._selected, to_index)

    def _reorder_selected_block(self, step: int) -> None:
        """Move all selected rows one position down (+1) or up (-1) as a block."""
        if self._on_reorder is None:
            return
        uris = [item.uri for item in self.selected_items()]
        if not uris:
            return
        order = list(reversed(uris)) if step > 0 else uris
        for uri in order:
            current = next(
                (index for index, item in enumerate(self._items) if item.uri == uri), None
            )
            if current is None:
                continue
            target = current + step
            if 0 <= target < len(self._items):
                self._on_reorder(current, target)

    def _on_delete_key(self, _event=None):
        items = self.selected_items()
        if items and callable(self.on_delete):
            self.on_delete(items)
        return "break"

    def _on_rename_key(self, _event=None):
        items = self.selected_items()
        if len(items) == 1 and callable(self.on_rename):
            self.on_rename(items)
            return "break"
        return None

    def _on_star_key(self, _event=None):
        items = self.selected_items()
        if items and callable(self.on_add_to_favorites):
            self.on_add_to_favorites(items)
        return "break"

    def _on_add_key(self, _event=None):
        items = self.selected_items()
        if items and callable(self.on_add_to_playlist):
            self.on_add_to_playlist(items)
        return "break"

    def _on_right_click(self, event) -> None:
        row = self._row_at(event.y)
        if row is not None and self._visible[row] not in self._selected_set:
            self._selected_set = {self._visible[row]}
            self._selected = self._visible[row]
            self._notify_selection()
            self._request_paint()
        items = self.selected_items()
        choose_file = (
            self.on_choose_video_file
            if callable(self.on_choose_video_file) else None
        )
        if not items:
            if choose_file is not None:
                menu = PopupMenu(
                    self, [("Choose video file to convert…", choose_file)], width=240,
                )
                menu.show_at(event.x_root, event.y_root)
            return
        # No Play entry here: double-click / Enter / Play button start playback,
        # so clicking a menu item can never start a stream by accident.
        entries: list[tuple[str | None, Callable[[], None]]] = []
        if callable(self.on_add_to_playlist):
            entries.append((
                f"Add {len(items)} to Playlist" if len(items) > 1 else "Add to Playlist",
                lambda: self.on_add_to_playlist(items),
            ))
        if callable(self.on_add_to_favorites):
            entries.append((
                f"Star {len(items)} items" if len(items) > 1 else "Add to Favorites",
                lambda: self.on_add_to_favorites(items),
            ))
        if callable(self.on_save_later):
            entries.append(("Save for Later", lambda: self.on_save_later(items)))
        if callable(self.on_reset_position):
            entries.append(("Start from beginning", lambda: self.on_reset_position(items)))
        entries.append((
            "Copy links" if len(items) > 1 else "Copy link",
            lambda selected=items: self._copy_links(selected),
        ))
        convertible = tuple(item for item in items if is_convertible_video_item(item))
        if convertible and callable(self.on_convert_to_audio):
            label = (
                "Convert to audio…" if len(convertible) == 1
                else f"Convert {len(convertible)} videos to audio…"
            )
            entries.append((
                label, lambda selected=convertible: self.on_convert_to_audio(selected),
            ))
        if choose_file is not None:
            entries.append((
                "Choose video file to convert…", lambda: choose_file(),
            ))
        playlist_items = tuple(item for item in items if is_youtube_playlist_url(item.uri))
        if playlist_items and callable(self.on_download_playlists):
            label = (
                "Download all" if len(playlist_items) == 1
                else f"Download all ({len(playlist_items)} playlists)"
            )
            entries.append((
                label, lambda selected=playlist_items: self.on_download_playlists(selected),
            ))
        yt_items = tuple(
            item for item in items
            if is_youtube_url(item.uri) and not is_youtube_playlist_url(item.uri)
        )
        if yt_items and callable(self.on_download):
            entries.append((
                "Download video" if len(yt_items) == 1 else f"Download {len(yt_items)} videos",
                lambda selected=yt_items: self.on_download(selected),
            ))
        if len(items) == 1 and callable(self.on_rename):
            entries.append(("Rename", lambda selected=items: self.on_rename(selected)))
        if callable(self.on_delete):
            entries.append((None, lambda: None))
            entries.append((
                f"Remove {len(items)} items" if len(items) > 1 else "Remove",
                lambda: self.on_delete(items),
            ))
        if not entries:
            return
        menu = PopupMenu(self, entries, width=232)
        menu.show_at(event.x_root, event.y_root)

    def _copy_links(self, items: tuple[MediaItem, ...]) -> None:
        if not items:
            return
        text = "\n".join(item.uri for item in items)
        try:
            top = self.winfo_toplevel()
            top.clipboard_clear()
            top.clipboard_append(text)
            top.update_idletasks()
        except tk.TclError:
            log.debug("could not copy links to clipboard", exc_info=True)

    def _set_hover(self, row: int | None) -> None:
        if row != self._hover:
            self._hover = row
            self._request_paint()

    def _move_selection(self, step: int, *, extend: bool = False) -> None:
        if not self._visible:
            return
        current = self._row_of.get(self._selected) if self._selected is not None else None
        if current is None:
            row = 0 if step > 0 else len(self._visible) - 1
        else:
            row = min(len(self._visible) - 1, max(0, current + step))
        if extend:
            anchor = current if current is not None else row
            lo, hi = sorted((anchor, row))
            self._selected_set = set(self._visible[lo:hi + 1])
        else:
            self._selected_set = {self._visible[row]}
        self._selected = self._visible[row]
        self._notify_selection()
        self._request_paint()

    def _activate_selected(self) -> None:
        if self._selected is not None:
            self._on_activate(self._selected)

    def _toggle_favourite(self, index: int) -> None:
        item = self._items[index]
        favourite = item.uri not in self._favorites
        if self._on_toggle_favorite is not None:
            try:
                self._on_toggle_favorite(item, favourite)
            except Exception:  # noqa: BLE001
                log.exception("could not update favourite")
                return
        elif self._history is not None:
            try:
                self._history.set_favorite(item, favourite)
            except Exception:  # noqa: BLE001
                log.exception("could not update favourite")
                return
        else:
            return
        if favourite:
            self._favorites.add(item.uri)
        else:
            self._favorites.discard(item.uri)
        self._request_paint()
        if self.on_favorite_changed is not None:
            self.on_favorite_changed()

    def _on_logo_ready(self, _path=None) -> None:
        self._request_paint()

    def _wheel(self, event) -> None:
        self._hide_tooltip()
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _on_scroll(self, *args) -> None:
        self._hide_tooltip()
        self.scrollbar.set(*args)
        self._request_paint()

    # ---------------------------------------------------------------- cleanup
    def _on_destroy(self, _event=None) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        self._hide_tooltip()
        self._cancel_drag()
        if self._paint_after is not None:
            try:
                self.after_cancel(self._paint_after)
            except tk.TclError:
                pass
            self._paint_after = None

    def destroy(self) -> None:
        self.shutdown()
        super().destroy()
