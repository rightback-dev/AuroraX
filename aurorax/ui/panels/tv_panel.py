"""TV / IPTV tab: loads a local M3U/M3U8 list and can search the IPTV-org repo."""
from __future__ import annotations

import logging
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from aurorax import config
from aurorax.core.countries import UnknownCountry, direct_country_code, normalize_country
from aurorax.core.models import MediaItem
from aurorax.services.controller import PlayerController
from aurorax.services.epg import EpgService
from aurorax.services.iptv_org import IptvOrg, IptvSearchResult
from aurorax.services.logos import LogoService
from aurorax.storage.history import HistoryStore
from aurorax.storage.m3u import parse_m3u_file
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.filter_bar import MIN_FILTER_CHARS, RemoteFilterBar
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.now_playing import NowPlayingBar
from aurorax.ui.panels import add_selected_to_favorites, add_selected_to_playlist
from aurorax.ui.tasks import TaskRunner
from aurorax.ui.widgets import ElidedLabel, tool_button

log = logging.getLogger(__name__)

def _bundled_playlist() -> Path:
    """The channel list shipped inside the installed package."""
    return config.resource_dir() / "playlists" / "freetv.m3u8"


def _default_playlist() -> str:
    """Bundled list first; a Desktop copy is kept as a legacy fallback."""
    bundled = _bundled_playlist()
    if bundled.is_file():
        return str(bundled)
    legacy = Path.home() / "Desktop" / "freetv.m3u8"
    return str(legacy) if legacy.is_file() else ""


class TVPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, settings: Settings,
        tasks: TaskRunner, history: HistoryStore, logos: LogoService,
        on_path_changed=None, *, on_add_to_playlist=None, epg: EpgService | None = None,
        icons: dict | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._settings = settings
        self._tasks = tasks
        self._history = history
        self._on_path_changed = on_path_changed
        self._on_add_to_playlist = on_add_to_playlist
        self._icons = icons or get_icons()
        self._path: str | None = None
        self._repo = IptvOrg()
        self._local_items: tuple[MediaItem, ...] = ()
        self._skipped_count = 0
        self._search_seq = 0
        self._epg = epg or EpgService()
        self._epg_key: tuple | None = None
        self._epg_seq = 0

        self.grid_rowconfigure(5, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(8, 8), pady=(10, 4))
        self._tool(toolbar, "Open", "folder", self._open_list, kind="primary",
                   tooltip="Open an M3U / M3U8 TV playlist")
        self._tool(toolbar, "Bundled", "tv", self._use_bundled, kind="soft",
                   tooltip="Load the bundled channel list")
        self._tool(toolbar, "Add", "add", self._add_selected,
                   tooltip="Add selected channel(s) to Playlist")
        self._tool(toolbar, "", "star", self._star_selected,
                   tooltip="Add selected channel(s) to Favorites")

        self.filters = RemoteFilterBar(
            self, placeholder="Channel name or tag…",
            clear_tooltip="Clear filters and show the loaded playlist",
            on_search=self._search_remote, on_clear=self._clear_filters,
        )
        self.filters.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.query = self.filters.query
        self.country = self.filters.country
        self.btn_clear_filters = self.filters.clear_button

        # Reload sits beside the status line so Add and Favourite can stay
        # together in the toolbar without clipping on narrow windows.
        status_row = ctk.CTkFrame(self, fg_color="transparent")
        status_row.grid(row=2, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        self.status_label = ctk.CTkLabel(
            status_row, text="", anchor="w", text_color=theme.TEXT_DIM,
            font=theme.font(10), height=18,
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        tool_button(
            status_row, self._icons, label="", icon="refresh",
            command=self._reload, width=32, height=30,
            tooltip_text="Reload the current playlist",
        ).pack(side="right")

        epg_strip = ctk.CTkFrame(self, height=26, fg_color=theme.SURFACE_2, corner_radius=8)
        epg_strip.grid(row=4, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        epg_strip.grid_propagate(False)
        self.epg_now = ElidedLabel(
            epg_strip, text="Now: —", anchor="w", font=theme.font(10),
            text_color=theme.TEXT_MUTED, height=20,
        )
        self.epg_now.pack(side="left", fill="x", expand=True, padx=(10, 4))
        self.epg_next = ElidedLabel(
            epg_strip, text="Next: —", anchor="e", font=theme.font(10),
            text_color=theme.TEXT_DIM, height=20,
        )
        self.epg_next.pack(side="left", fill="x", expand=True, padx=(4, 10))

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Open an .m3u/.m3u8 TV playlist to begin.",
            show_search=False, history=history, logos=logos,
        )
        self.list_view.grid(row=5, column=0, sticky="nsew")
        self.now_playing = NowPlayingBar(
            self, controller, self.list_view, logos, icons=self._icons,
            kind_label="TV channel", on_locate=self._locate_playing,
            can_locate=self._can_locate_playing,
        )
        self.now_playing.grid(row=3, column=0, sticky="ew", padx=(8, 8), pady=(0, 6))
        self.now_playing.sync()

        controller.subscribe(self._sync_playing_row)
        self.bind("<Destroy>", self._on_destroy, add="+")
        path = settings.iptv_playlist or _default_playlist()
        if path:
            self._load(path)

    def _tool(self, parent, text: str, icon: str, command, *, kind: str = "secondary",
              tooltip: str | None = None) -> ctk.CTkButton:
        button = tool_button(
            parent, self._icons, label=text, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or text or None,
        )
        button.pack(side="left", padx=(0, 4))
        return button

    # --------------------------------------------------------------- actions
    def _open_list(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(), title="Open IPTV playlist",
            filetypes=[("M3U playlists", "*.m3u *.m3u8"), ("All files", "*.*")],
            initialdir=str(Path(self._path or "").parent) if self._path else None,
        )
        if path:
            self._load(path)

    def _use_bundled(self) -> None:
        bundled = _bundled_playlist()
        if bundled.is_file():
            self._load(str(bundled))
        else:
            dialogs.show_error(self, "TV Playlist", "The bundled channel list is missing from this installation.")

    def _reload(self) -> None:
        if self._path:
            self._load(self._path)
        else:
            self.status_label.configure(text="No playlist loaded yet.")

    def _load(self, path: str) -> None:
        self._path = path
        self._settings.iptv_playlist = path
        if self._on_path_changed is not None:
            self._on_path_changed()
        self._reset_filters()
        self.status_label.configure(text=f"Loading {Path(path).name}…")
        self._tasks.submit(lambda: parse_m3u_file(path), self._on_loaded, self._on_failed)

    def _on_loaded(self, result) -> None:
        self._local_items = tuple(result.items)
        self._skipped_count = result.skipped_count
        if self.query.get().strip() or self.country.get().strip():
            self._search_remote()
        else:
            self._apply_local()

    def _on_failed(self, exc: Exception) -> None:
        self.status_label.configure(text="")
        dialogs.show_error(self, "Open TV Playlist", f"Could not read that playlist: {exc}")

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _add_selected(self) -> None:
        add_selected_to_playlist(self)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _sync_playing_row(self) -> None:
        from aurorax.core.models import PlaybackStatus

        current = self._c.current
        self.list_view.set_current_item(current)
        self.now_playing.sync()
        key = (
            (current.uri, current.tvg_id, current.guide_url) if current is not None else None,
            self._c.status,
        )
        if key == self._epg_key:
            return
        self._epg_key = key
        self._epg_seq += 1
        seq = self._epg_seq
        if current is None or self._c.status is PlaybackStatus.STOPPED:
            self.epg_now.set_text("Now: —")
            self.epg_next.set_text("Next: —")
            return
        self._tasks.submit(
            lambda item=current: self._epg.lookup_with_next(item),
            lambda result: self._on_epg(result, seq),
            lambda _exc: None,
        )

    def _on_epg(self, result, seq: int) -> None:
        if seq != self._epg_seq:
            return
        now_programme, next_programme = result
        self.epg_now.set_text(
            f"Now: {now_programme.title}" if now_programme else "Now: No guide available"
        )
        self.epg_next.set_text(
            f"Next: {next_programme.title}" if next_programme else ""
        )

    def _can_locate_playing(self, item: MediaItem) -> bool:
        if not (self.query.get().strip() or self.country.get().strip()):
            return False
        return any(candidate.uri == item.uri for candidate in self._local_items)

    def _locate_playing(self) -> bool:
        item = self.now_playing.item
        if item is None:
            return False
        if self._can_locate_playing(item):
            self._clear_filters()
            return True
        return False

    # ----------------------------------------------------- repository search
    def focus_search(self) -> None:
        self.filters.focus_search()

    def _cancel_scheduled(self) -> None:
        self.filters.cancel()

    def _reset_filters(self) -> None:
        self.filters.reset()
        self._search_seq += 1

    def _clear_filters(self) -> None:
        self._reset_filters()
        self._apply_local()

    def _search_remote(self) -> None:
        self._cancel_scheduled()
        query, country = self.filters.values()
        if not query and not country:
            self._search_seq += 1
            self._apply_local()
            return
        if self.filters.too_short():
            self.status_label.configure(text=f"Type at least {MIN_FILTER_CHARS} characters to search.")
            return
        self._search_seq += 1
        seq = self._search_seq
        self.status_label.configure(text="Searching IPTV-org…")
        self._tasks.submit(
            lambda: self._search_worker(query, country),
            lambda payload: self._on_remote_done(payload, seq),
            lambda exc: self._on_remote_error(exc, seq, query, country),
        )

    def _search_worker(self, query: str, country: str):
        try:
            return self._repo.search(query, country), None
        except UnknownCountry as exc:
            return None, exc

    def _on_remote_done(self, payload, seq: int) -> None:
        if seq != self._search_seq:
            return
        result, error = payload
        if error is not None:
            self.list_view.set_items([])
            self.now_playing.items_changed()
            self.status_label.configure(text=str(error))
            return
        self._on_remote_results(result, seq)

    def _on_remote_results(self, result: IptvSearchResult, seq: int) -> None:
        if seq != self._search_seq:
            return
        self.list_view.set_items(result.items)
        self.now_playing.items_changed(self.list_view.items)
        if not result.total:
            self.status_label.configure(text="No channels found in IPTV-org — try another filter.")
            return
        message = f"{result.total:,} channel(s) from IPTV-org"
        if result.total > len(result.items):
            message += f" · showing {len(result.items)}"
        self.status_label.configure(text=message)

    def _on_remote_error(self, exc: Exception, seq: int, query: str, country: str) -> None:
        if seq != self._search_seq:
            return
        log.debug("IPTV-org search failed: %s", exc)
        matches = self._filter_local(query, country)
        self.list_view.set_items(matches)
        self.now_playing.items_changed(matches)
        self.status_label.configure(text=f"IPTV-org unavailable — showing {len(matches)} local match(es)")

    def _apply_local(self) -> None:
        self.list_view.set_items(self._local_items)
        self.now_playing.items_changed(self._local_items)
        message = f"{len(self._local_items)} channel(s)"
        if self._skipped_count:
            message += f", {self._skipped_count} skipped"
        self.status_label.configure(text=message)

    def _filter_local(self, query: str, country: str) -> list[MediaItem]:
        q_tokens = normalize_country(query).split() if query else []
        c_norm = normalize_country(country) if country else ""
        c_tokens = c_norm.split()
        c_code = direct_country_code(country) if country and len(c_norm) == 2 else None
        matches: list[MediaItem] = []
        for item in self._local_items:
            haystack = normalize_country(f"{item.title} {item.group or ''} {item.tvg_id or ''} {item.uri}")
            if q_tokens and not all(token in haystack for token in q_tokens):
                continue
            if country:
                if c_code:
                    tvg_id = (item.tvg_id or "").lower()
                    if f".{c_code.lower()}" not in tvg_id and c_norm not in haystack.split():
                        continue
                elif not all(token in haystack for token in c_tokens):
                    continue
            matches.append(item)
        return matches

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self._cancel_scheduled()
