"""Files downloaded from YouTube, shown as a browsable local folder."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import tkinter as tk
from dataclasses import replace
from pathlib import Path

import customtkinter as ctk

from aurorax import config
from aurorax.config import MEDIA_EXTS
from aurorax.core.download_sort import (
    DOWNLOAD_SORT_DEFAULT,
    DOWNLOAD_SORT_LABELS,
    DOWNLOAD_SORT_SHORT_LABELS,
    DownloadSortEntry,
    normalize_download_sort,
    sort_download_entries,
)
from aurorax.core.models import MediaItem
from aurorax.core.play_queue import move_item
from aurorax.services.controller import PlayerController
from aurorax.services.downloads import (
    is_partial_download,
    renamed_file_path,
    thumbnail_url_for_filename,
)
from aurorax.services.logos import LogoService
from aurorax.services.thumbnails import (
    cached_thumbnail_uri,
    remove_thumbnail,
    rename_thumbnail,
)
from aurorax.storage.download_order import DownloadOrderStore
from aurorax.storage.history import HistoryStore
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.icons import get_icons
from aurorax.ui.media_list import MediaListView
from aurorax.ui.panels import add_selected_to_favorites
from aurorax.ui.popup_menu import PopupMenu
from aurorax.ui.widgets import ElidedLabel, Tooltip, tool_button

log = logging.getLogger(__name__)


class DownloadsPanel(ctk.CTkFrame):
    def __init__(
        self, master, controller: PlayerController, settings: Settings,
        history: HistoryStore, logos: LogoService, *, on_add_to_playlist=None,
        icons: dict | None = None, on_pause_download=None, on_cancel_download=None,
        on_settings_changed=None, order_store: DownloadOrderStore | None = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._c = controller
        self._settings = settings
        self._history = history
        self._on_add_to_playlist = on_add_to_playlist
        self._icons = icons or get_icons()
        self._on_pause_download = on_pause_download
        self._on_cancel_download = on_cancel_download
        self._on_settings_changed = on_settings_changed
        self._order_store = order_store or DownloadOrderStore(
            config.data_dir() / "download_order.json"
        )

        self.grid_rowconfigure(3, weight=1)
        self.grid_columnconfigure(0, weight=1)

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=(4, 4), pady=(10, 4))
        self.btn_open = self._tool(
            toolbar, "Open Folder", "folder", self._open_folder, kind="primary",
            tooltip="Open the downloads folder in your file manager",
        )
        self.btn_remove = self._tool(
            toolbar, "Remove", "remove", self._remove_selected,
            tooltip="Delete selected download(s) from disk",
        )
        self.btn_clear = self._tool(
            toolbar, "Clear", "trash", self._clear, kind="danger",
            tooltip="Delete all downloaded files",
        )
        self.btn_star = self._tool(
            toolbar, "", "star", self._star_selected, gap=0,
            tooltip="Add selected download(s) to Favorites",
        )

        reorder_bar = ctk.CTkFrame(self, fg_color="transparent")
        reorder_bar.grid(row=1, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        # Keep the bar compact enough for the narrow Downloads column: the
        # Up/Down labels already say "Move", and leaving out a caption keeps
        # the Sort button at its full requested width instead of clipping.
        Tooltip(reorder_bar, "Drag rows or use Move Up/Down (Alt+↑/↓) for a custom order")
        self.btn_up = tool_button(
            reorder_bar, self._icons, label="Up", icon="up",
            command=lambda: self._move_selected(-1), height=30,
            tooltip_text="Move the selected download up (Alt+↑); drag rows to reorder",
        )
        self.btn_up.pack(side="left", padx=(0, 4))
        self.btn_down = tool_button(
            reorder_bar, self._icons, label="Down", icon="down",
            command=lambda: self._move_selected(1), height=30,
            tooltip_text="Move the selected download down (Alt+↓); drag rows to reorder",
        )
        self.btn_down.pack(side="left", padx=(0, 4))
        self.btn_reset_order = tool_button(
            reorder_bar, self._icons, icon="refresh", width=30, height=30,
            command=self._reset_order,
            tooltip_text="Restore newest-first order",
        )
        self.btn_reset_order.pack(side="right", padx=(4, 2))
        self.sort_button = ctk.CTkButton(
            reorder_bar, text="", command=self._open_sort_menu, width=122, height=30,
            corner_radius=9, border_spacing=0, font=theme.font(10),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT_MUTED,
        )
        self.sort_button.pack(side="right", padx=(4, 0))
        Tooltip(
            self.sort_button,
            "Sort by name, date, folder or size (drag rows to use a custom order)",
        )

        self.progress_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.progress_frame.grid(row=2, column=0, sticky="ew", padx=(8, 8), pady=(0, 4))
        self.progress_frame.grid_remove()
        self._progress_rows: dict[str, tuple] = {}

        self.list_view = MediaListView(
            self, self._play_from, empty_text="Right-click a YouTube video → Download to save it here.",
            search_placeholder="Search downloads…",
            history=history, logos=logos, on_reorder=self._reorder,
        )
        self.list_view.grid(row=3, column=0, sticky="nsew")
        self._update_sort_button()
        self.refresh()

    def update_progress(self, jobs: dict) -> None:
        """Show/update a compact progress bar per active download."""
        for key in list(self._progress_rows):
            if key not in jobs:
                row = self._progress_rows.pop(key)
                try:
                    row["card"].destroy()
                except tk.TclError:
                    pass
        for key, job in jobs.items():
            percent = max(0.0, min(100.0, float(job.get("percent", 0.0))))
            row = self._progress_rows.get(key)
            if row is None:
                card = ctk.CTkFrame(
                    self.progress_frame, fg_color=theme.SURFACE_2,
                    corner_radius=10, border_width=1, border_color=theme.BORDER,
                )
                card.pack(fill="x", pady=(0, 4))
                cancel_btn = None
                if callable(self._on_cancel_download):
                    cancel_btn = tool_button(
                        card, self._icons, icon="stop", width=28, height=28,
                        tooltip_text="Cancel download",
                        command=lambda k=key: self._on_cancel_download(k),
                    )
                    cancel_btn.pack(side="right", padx=(2, 6))
                pause_btn = None
                if callable(self._on_pause_download):
                    pause_btn = tool_button(
                        card, self._icons, icon="pause", width=28, height=28,
                        tooltip_text="Pause / resume download",
                        command=lambda k=key: self._on_pause_download(k),
                    )
                    pause_btn.pack(side="right", padx=(4, 0))
                pct_label = ctk.CTkLabel(
                    card, text="", width=44, height=20, anchor="e",
                    font=theme.font(10), text_color=theme.TEXT_MUTED,
                )
                pct_label.pack(side="right", padx=(0, 4))
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=6)
                title = str(job.get("title", "Download"))
                ElidedLabel(
                    info, text=title, height=20, anchor="w",
                    font=theme.font(10, "bold"), text_color=theme.TEXT,
                ).pack(fill="x")
                bar = ctk.CTkProgressBar(
                    info, height=6, corner_radius=3,
                    progress_color=theme.ACCENT, fg_color=theme.SURFACE_3,
                )
                bar.pack(fill="x", pady=(4, 0))
                row = {
                    "card": card, "info": info, "bar": bar,
                    "pct": pct_label, "thumb": None, "detail": None,
                    "pause_btn": pause_btn, "cancel_btn": cancel_btn,
                }
                self._progress_rows[key] = row
            if row["pause_btn"] is not None:
                icon = self._icons.get("play" if job.get("paused") else "pause")
                state = "disabled" if job.get("cancelling") else "normal"
                if icon is not None:
                    try:
                        row["pause_btn"].configure(image=icon, state=state)
                    except tk.TclError:
                        pass
            if row["cancel_btn"] is not None:
                state = "disabled" if job.get("cancelling") else "normal"
                try:
                    row["cancel_btn"].configure(state=state)
                except tk.TclError:
                    pass
            thumb = job.get("thumbnail")
            if thumb is not None and row["thumb"] is None:
                label = ctk.CTkLabel(
                    row["card"], text="", image=thumb, width=64, height=36,
                )
                label.pack(side="left", padx=(6, 2), pady=6, before=row["info"])
                row["thumb"] = label
            detail = str(job.get("detail") or "")
            if detail:
                if row["detail"] is None:
                    row["detail"] = ctk.CTkLabel(
                        row["info"], text=detail, height=16, anchor="w",
                        font=theme.font(9), text_color=theme.TEXT_MUTED,
                    )
                    row["detail"].pack(fill="x", pady=(2, 0))
                else:
                    row["detail"].configure(text=detail)
            elif row["detail"] is not None:
                row["detail"].destroy()
                row["detail"] = None
            row["bar"].set(percent / 100.0)
            started = bool(job.get("started", True)) or percent > 0
            row["pct"].configure(text=f"{percent:.0f}%" if started else "…")
        if self._progress_rows:
            self.progress_frame.grid()
        else:
            self.progress_frame.grid_remove()

    def _tool(self, parent, text: str, icon: str, command, *, kind: str = "secondary",
              tooltip: str | None = None, gap: int = 2) -> ctk.CTkButton:
        button = tool_button(
            parent, self._icons, label=text, icon=icon, command=command,
            kind=kind, tooltip_text=tooltip or text or None,
        )
        button.pack(side="left", padx=(0, gap))
        return button

    @staticmethod
    def _relative_to_folder(path: Path, folder: Path) -> str | None:
        try:
            return path.relative_to(folder).as_posix()
        except ValueError:
            try:
                return path.resolve().relative_to(folder.resolve()).as_posix()
            except (OSError, ValueError):
                return None

    def refresh(self) -> None:
        """Scan the downloads folder and playlist subfolders using the selected sort."""
        self._update_sort_button()
        folder = self._settings.effective_download_dir
        if not folder.is_dir():
            self.list_view.set_items(())
            return
        found: list[DownloadSortEntry] = []
        paths: dict[str, Path] = {}
        try:
            entries = list(folder.iterdir())
        except OSError:
            log.debug("could not scan downloads folder %s", folder, exc_info=True)
            self.list_view.set_items(())
            return
        for entry in entries:
            try:
                if entry.is_file():
                    candidates = ((entry, None),)
                elif entry.is_dir() and not entry.name.startswith("."):
                    candidates = tuple(
                        (child, entry.name) for child in entry.iterdir()
                        if child.is_file()
                    )
                else:
                    continue
            except OSError:
                continue
            for path, group in candidates:
                if path.suffix.lower() not in MEDIA_EXTS or is_partial_download(path.name):
                    continue
                rel = self._relative_to_folder(path, folder)
                if rel is None:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                found.append(DownloadSortEntry(
                    relative_path=rel,
                    title=path.stem,
                    folder=group or "",
                    modified=stat.st_mtime,
                    size=stat.st_size,
                ))
                paths[rel] = path

        mode = self._current_sort()
        if mode == "custom":
            found.sort(key=lambda record: record.modified, reverse=True)
            saved = self._order_store.order_for(folder)
            if saved:
                rank = {rel: index for index, rel in enumerate(saved)}
                # New downloads stay at the top in newest-first order; the existing
                # custom arrangement below them is preserved.
                found = [record for record in found if record.relative_path not in rank] + sorted(
                    (record for record in found if record.relative_path in rank),
                    key=lambda record: rank[record.relative_path],
                )
        else:
            found = sort_download_entries(found, mode)

        items = []
        for record in found:
            path = paths[record.relative_path]
            item = MediaItem.from_path(path)
            changes = {}
            if record.folder:
                changes["group"] = record.folder
            logo = (
                cached_thumbnail_uri(path.name)
                or thumbnail_url_for_filename(path.name)
            )
            if logo:
                changes["logo"] = logo
            if changes:
                item = replace(item, **changes)
            items.append(item)
        self.list_view.set_items(items)

    def _current_sort(self) -> str:
        return normalize_download_sort(
            getattr(self._settings, "download_sort", DOWNLOAD_SORT_DEFAULT)
        )

    def _update_sort_button(self) -> None:
        mode = self._current_sort()
        short = DOWNLOAD_SORT_SHORT_LABELS.get(
            mode, DOWNLOAD_SORT_SHORT_LABELS[DOWNLOAD_SORT_DEFAULT]
        )
        try:
            self.sort_button.configure(text=f"Sort: {short} ▾")
        except (AttributeError, tk.TclError):
            pass

    def _open_sort_menu(self) -> None:
        entries = [
            (label, lambda value=mode: self._on_sort_change(value))
            for mode, label in DOWNLOAD_SORT_LABELS.items()
        ]
        menu = PopupMenu(self, entries, width=184)
        x = self.sort_button.winfo_rootx()
        y = self.sort_button.winfo_rooty() + self.sort_button.winfo_height() + 4
        menu.show_at(x, y)

    def _on_sort_change(self, mode: str) -> None:
        mode = normalize_download_sort(mode)
        if mode == self._current_sort():
            self.refresh()
            return
        self._settings.download_sort = mode
        self._notify_settings_changed()
        self._update_sort_button()
        self.refresh()

    def _set_sort_mode(self, mode: str) -> None:
        mode = normalize_download_sort(mode)
        if mode == self._current_sort():
            self._update_sort_button()
            return
        self._settings.download_sort = mode
        self._notify_settings_changed()
        self._update_sort_button()

    def _notify_settings_changed(self) -> None:
        if callable(self._on_settings_changed):
            self._on_settings_changed()

    def _move_selected(self, step: int) -> None:
        self.list_view._reorder_selected(step)

    def _save_order(self, items) -> None:
        folder = self._settings.effective_download_dir
        relative_paths = []
        for item in items:
            rel = self._relative_to_folder(Path(item.uri), folder)
            if rel is not None:
                relative_paths.append(rel)
        self._order_store.set_order(folder, relative_paths)

    def _reorder(self, from_index: int, to_index: int) -> None:
        """Apply a drag or keyboard move and persist the new Downloads order."""
        before = self.list_view.items
        if not (0 <= from_index < len(before)):
            return
        after = move_item(before, from_index, to_index)
        if after == list(before):
            return
        self._save_order(after)
        if self._current_sort() != "custom":
            self._set_sort_mode("custom")
        self.list_view.set_items(after)
        self.list_view.reveal_index(max(0, min(int(to_index), len(after) - 1)))

    def _reset_order(self) -> None:
        self._order_store.clear(self._settings.effective_download_dir)
        self._set_sort_mode("newest")
        self.refresh()

    def _play_from(self, index: int) -> None:
        self._c.play_items(self.list_view.items, start=index)

    def _star_selected(self) -> None:
        add_selected_to_favorites(self)

    def _rename_selected(self, items=None) -> None:
        """Rename one downloaded file in place, keeping its extension."""
        selected = tuple(items) if items is not None else self.list_view.selected_items()
        if len(selected) != 1:
            dialogs.show_info(self, "Rename Download", "Select a single file to rename.")
            return
        source = Path(selected[0].uri)
        if not source.is_file():
            dialogs.show_error(
                self, "Rename Download",
                f"The file no longer exists:\n{source.name}",
            )
            self.refresh()
            return
        suffix = source.suffix
        prompt = (
            f"New name for “{source.name}” (the {suffix} extension is kept):"
            if suffix else f"New name for “{source.name}”:"
        )
        new_name = dialogs.TextEntryDialog(
            self, "Rename Download", prompt, initial=source.stem,
        ).show()
        if new_name is None:
            return
        try:
            target = renamed_file_path(source, new_name)
        except ValueError as exc:
            dialogs.show_error(self, "Rename Download", str(exc))
            return
        if target == source:
            return
        same_file_case_only = (
            source.parent == target.parent
            and source.name.casefold() == target.name.casefold()
        )
        if target.exists() and not same_file_case_only:
            dialogs.show_error(
                self, "Rename Download",
                f"“{target.name}” already exists in this folder.",
            )
            return
        try:
            source.rename(target)
        except OSError as exc:
            dialogs.show_error(
                self, "Rename Download",
                f"Could not rename “{source.name}”:\n{exc}",
            )
            return
        rename_thumbnail(source.name, target.name)
        old_uri = selected[0].uri
        renamed = MediaItem.from_path(target)
        folder = self._settings.effective_download_dir
        old_rel = self._relative_to_folder(source, folder)
        new_rel = self._relative_to_folder(target, folder)
        if old_rel is not None and new_rel is not None:
            self._order_store.rename(folder, old_rel, new_rel)
        try:
            self._history.rename_local_item(old_uri, renamed)
        except Exception:  # noqa: BLE001 - a DB error must not undo a rename
            log.exception("could not update history after renaming %s", source.name)
        self.refresh()
        for index, item in enumerate(self.list_view.items):
            if item.uri == renamed.uri:
                self.list_view.reveal_index(index)
                break

    def _remove_selected(self) -> None:
        items = self.list_view.selected_items()
        if not items:
            return
        self._delete_files(items)

    def _clear(self) -> None:
        items = self.list_view.items
        if not items:
            return
        self._delete_files(items)

    def _delete_files(self, items) -> None:
        noun = "file" if len(items) == 1 else "files"
        if not dialogs.ask_yes_no(
            self, "Remove Downloads", f"Permanently delete {len(items)} {noun} from disk?"
        ):
            return
        failed = []
        for item in items:
            try:
                Path(item.uri).unlink()
            except OSError as exc:
                failed.append(f"{item.title}: {exc}")
            else:
                remove_thumbnail(Path(item.uri).name)
        root = self._settings.effective_download_dir
        for parent in {Path(item.uri).parent for item in items}:
            if parent == root:
                continue
            try:
                parent.rmdir()  # only removes a now-empty playlist folder
            except OSError:
                pass
        if failed:
            dialogs.show_error(
                self, "Remove Downloads", "Could not delete:\n" + "\n".join(failed[:5]),
            )
        self.refresh()

    def _open_folder(self) -> None:
        folder = self._settings.effective_download_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as exc:
            dialogs.show_error(self, "Open Downloads", f"Could not open the folder: {exc}")
