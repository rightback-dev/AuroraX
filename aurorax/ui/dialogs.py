"""Modal dialogs, centred on the app window and styled consistently."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import Any, Sequence

import customtkinter as ctk

from aurorax import __version__, config
from aurorax.storage.settings import (
    MINI_HEIGHT_DEFAULT,
    MINI_MAX_HEIGHT,
    MINI_MAX_WIDTH,
    MINI_MIN_HEIGHT,
    MINI_MIN_WIDTH,
    MINI_SIZE_PRESETS,
    MINI_WIDTH_DEFAULT,
    YT_QUALITIES,
    clamp_mini_size,
)
from aurorax.ui import icons, theme
from aurorax.ui.widgets import styled_entry

_BODY_WIDTH = 420
_WRAP = 360
_ICON_CACHE: dict[tuple[int, str, str, tuple[int, int]], ctk.CTkImage] = {}


def clear_icon_cache() -> None:
    """Drop cached tinted glyphs after a theme change."""
    _ICON_CACHE.clear()


def _dialog_icon(name: str, color: str, size: int = 20) -> ctk.CTkImage:
    """Cache tinted dialog glyphs per Tk root (they are rebuilt on repaint)."""
    root_key = id(getattr(tk, "_default_root", None))
    key = (root_key, name, color, (size, size))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    for existing in tuple(_ICON_CACHE):
        if existing[0] != root_key:
            _ICON_CACHE.pop(existing, None)
    cached = icons.tinted_icon(name, color, (size, size))
    _ICON_CACHE[key] = cached
    return cached


def _centre(window: tk.Misc, parent: tk.Misc | None) -> None:
    """Place a modal over the middle of its parent (and keep it on-screen)."""
    window.update_idletasks()
    w, h = window.winfo_width(), window.winfo_height()
    if w <= 1 or h <= 1:  # not mapped yet: the requested size is the best estimate
        w, h = window.winfo_reqwidth(), window.winfo_reqheight()
    sw, sh = window.winfo_screenwidth(), window.winfo_screenheight()
    # A dialog bigger than its owner (e.g. quit confirmation over the 340x230
    # mini player) would spill outside it; centre those on the screen instead.
    over_parent = (
        parent is not None
        and parent.winfo_exists()
        and parent.winfo_width() >= w
        and parent.winfo_height() >= h
    )
    if over_parent:
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        x = (sw - w) // 2
        y = (sh - h) // 2
    window.geometry(f"+{max(0, min(x, sw - w))}+{max(0, min(y, sh - h))}")


class _SettingsScroll(ctk.CTkScrollableFrame):
    """Scrollable settings body that also cleans up CustomTkinter's global binds.

    CTkScrollableFrame installs ``bind_all`` wheel/shift handlers but never
    removes them, so every dialog would leave a dead Tcl callback behind that
    errors the next time the user scrolls. Nothing else in the app uses global
    wheel bindings, so removing them on close is safe.
    """

    _GLOBAL_BINDS = (
        "<MouseWheel>",
        "<KeyPress-Shift_L>", "<KeyPress-Shift_R>",
        "<KeyRelease-Shift_L>", "<KeyRelease-Shift_R>",
    )

    def destroy(self) -> None:
        for sequence in self._GLOBAL_BINDS:
            try:
                self.unbind_all(sequence)
            except tk.TclError:
                pass
        super().destroy()


class _ModalDialog(ctk.CTkToplevel):
    """Common plumbing: modal, Esc to cancel, result read after wait_window()."""

    def __init__(self, parent, title: str) -> None:
        # Panels are narrow children of the app; using the app toplevel as the
        # transient owner makes window managers center dialogs over the window.
        self._owner = parent.winfo_toplevel()
        super().__init__(self._owner)
        self.title(title)
        self.resizable(False, False)
        self.transient(self._owner)
        self.configure(fg_color=theme.SURFACE, border_width=1, border_color=theme.BORDER)
        self.result: Any = None
        self._focus_widget: tk.Misc | None = None
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.grid_columnconfigure(0, weight=1)

        self._body = ctk.CTkFrame(self, fg_color="transparent")
        self._body.grid(row=0, column=0, sticky="nsew", padx=26, pady=(22, 20))
        self._body.grid_columnconfigure(0, weight=1, minsize=_BODY_WIDTH)

    def _cancel(self) -> None:
        self.result = None
        self.destroy()

    def show(self) -> Any:
        _centre(self, self._owner)
        self.grab_set()
        self.lift()
        try:
            self.focus_force()
            if self._focus_widget is not None and self._focus_widget.winfo_exists():
                self._focus_widget.focus_set()
        except tk.TclError:
            pass
        self.wait_window()
        return self.result

    def _header(self, icon_name: str, title: str, message: str | None = None, *,
                tone: str = "accent", message_color: str | None = None) -> None:
        fg, bg = {
            "accent": (theme.ACCENT, theme.ACCENT_SOFT),
            "alt": (theme.ACCENT_ALT, theme.ACCENT_ALT_SOFT),
            "error": (theme.ERROR_TEXT, theme.ERROR_SOFT),
            "muted": (theme.TEXT_MUTED, theme.SURFACE_3),
        }.get(tone, (theme.ACCENT, theme.ACCENT_SOFT))
        row = ctk.CTkFrame(self._body, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew")
        row.grid_columnconfigure(1, weight=1)
        badge = ctk.CTkFrame(row, width=42, height=42, corner_radius=12, fg_color=bg)
        badge.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 14))
        badge.grid_propagate(False)
        ctk.CTkLabel(badge, text="", image=_dialog_icon(icon_name, fg)).place(
            relx=0.5, rely=0.5, anchor="center"
        )
        ctk.CTkLabel(
            row, text=title, anchor="w", justify="left", wraplength=_WRAP,
            font=theme.font(16, "bold"), text_color=theme.TEXT,
        ).grid(row=0, column=1, sticky="ew")
        if message:
            ctk.CTkLabel(
                row, text=message, anchor="w", justify="left", wraplength=_WRAP,
                font=theme.font(12), text_color=message_color or theme.TEXT_MUTED,
            ).grid(row=1, column=1, sticky="ew", pady=(4, 0))

    def _footer(self, choices: list[tuple[str, Any]], row: int, *,
                bind_return: bool = False, hint: str | None = None) -> None:
        divider = ctk.CTkFrame(self._body, height=1, fg_color=theme.BORDER, corner_radius=0)
        divider.grid(row=row, column=0, sticky="ew", pady=(18, 16))
        bar = ctk.CTkFrame(self._body, fg_color="transparent")
        bar.grid(row=row + 1, column=0, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        if hint:
            ctk.CTkLabel(
                bar, text=hint, anchor="w", font=theme.font(10),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, sticky="w")
        primary_value = None
        for index, (label, value) in enumerate(choices):
            primary = index == len(choices) - 1
            if primary:
                primary_value = value
            width = max(104, min(180, 28 + len(label) * 7))
            ctk.CTkButton(
                bar, text=label, width=width, height=38, corner_radius=10,
                border_spacing=0, font=theme.font(12, "bold" if primary else "normal"),
                fg_color=theme.ACCENT if primary else theme.SURFACE_3,
                hover_color=theme.ACCENT_HOVER if primary else theme.BORDER,
                text_color=theme.ACCENT_FG if primary else theme.TEXT,
                command=lambda v=value: self._invoke(v),
            ).grid(row=0, column=index + 1, padx=(8, 0), sticky="e")
        if bind_return and primary_value is not None:
            self.bind("<Return>", lambda _e: self._invoke(primary_value))

    def _invoke(self, value: Any) -> None:
        # Subclasses with their own validation/text extraction (TextEntryDialog,
        # ImportPlaylistDialog, SleepTimerDialog) wire their primary action via
        # ``_ok()``; the generic "ok" token must dispatch to it instead of
        # closing the dialog with the literal string "ok" as its result.
        if value == "ok":
            ok = getattr(self, "_ok", None)
            if callable(ok):
                ok()
                return
        self._finish(value)

    def _finish(self, value: Any) -> None:
        self.result = value
        self.destroy()


class MessageDialog(_ModalDialog):
    """A themed replacement for messagebox, with the buttons the caller needs."""

    def __init__(self, parent, title: str, message: str, *, kind: str = "info",
                 choices: list[tuple[str, Any]] | None = None,
                 icon: str | None = None) -> None:
        super().__init__(parent, title)
        tone = {"error": "error", "question": "alt"}.get(kind, "accent")
        icon_name = icon or {"error": "error", "question": "question"}.get(kind, "info")
        self._header(icon_name, title, message, tone=tone)
        self._footer(choices or [("OK", "ok")], row=1, bind_return=True)


class DownloadOptionsDialog(_ModalDialog):
    """Choose download type and quality, with the video's thumbnail."""

    _KIND_LABELS = {
        "Video + audio": "video",
        "Video only": "video_only",
        "Audio only": "audio_only",
    }

    def __init__(
        self, parent, title: str = "Download video",
        thumbnail=None,
    ) -> None:
        super().__init__(parent, "Download video")
        self._header(
            "youtube", title, "Choose what to save and the quality:",
            tone="accent",
        )
        row = 1
        if thumbnail is not None:
            self._thumbnail = thumbnail  # keep the Tk image alive
            ctk.CTkLabel(
                self._body, text="", image=thumbnail, width=160, height=90,
            ).grid(row=row, column=0, pady=(12, 0))
            row += 1

        ctk.CTkLabel(
            self._body, text="CONTENT", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=row, column=0, sticky="w", pady=(14, 4))
        self._kind_var = ctk.StringVar(value="Video + audio")
        ctk.CTkSegmentedButton(
            self._body, values=list(self._KIND_LABELS), variable=self._kind_var,
            command=self._on_kind_change, height=32, corner_radius=9,
            font=theme.font(11), fg_color=theme.SURFACE_2,
            selected_color=theme.ACCENT_SOFT,
            selected_hover_color=theme.ACCENT_SOFT_HOVER,
            unselected_color=theme.SURFACE_2,
            unselected_hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        ).grid(row=row + 1, column=0, sticky="ew")

        ctk.CTkLabel(
            self._body, text="QUALITY", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=row + 2, column=0, sticky="w", pady=(12, 4))
        self._quality_var = ctk.StringVar(value="720p")
        self._quality_switch = ctk.CTkSegmentedButton(
            self._body, values=list(YT_QUALITIES), variable=self._quality_var,
            height=32, corner_radius=9, font=theme.font(11),
            fg_color=theme.SURFACE_2, selected_color=theme.ACCENT_SOFT,
            selected_hover_color=theme.ACCENT_SOFT_HOVER,
            unselected_color=theme.SURFACE_2,
            unselected_hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        )
        self._quality_switch.grid(row=row + 3, column=0, sticky="ew")
        self._footer([("Cancel", None), ("Download", "ok")], row=row + 4,
                     bind_return=True)

    def _on_kind_change(self, _value: str) -> None:
        try:
            self._quality_switch.configure(
                state="disabled" if self._kind_var.get() == "Audio only" else "normal"
            )
        except tk.TclError:
            pass

    def _ok(self) -> None:
        self._finish({
            "kind": self._KIND_LABELS.get(self._kind_var.get(), "video"),
            "quality": self._quality_var.get(),
        })


class AudioConvertDialog(_ModalDialog):
    """Choose audio format/quality for a video -> audio conversion."""

    def __init__(
        self, parent, title: str = "Convert to audio", *,
        count: int = 1, output_dir=None, source_title: str | None = None,
    ) -> None:
        from aurorax.services.audio_convert import (
            AUDIO_FORMAT_ORDER,
            AUDIO_FORMATS,
            normalize_bitrate,
        )

        super().__init__(parent, "Convert to Audio")
        self._format_defs = {
            key: AUDIO_FORMATS[key] for key in AUDIO_FORMAT_ORDER
        }
        self._format_by_label = {
            fmt.label: fmt for fmt in self._format_defs.values()
        }
        self._normalize_bitrate = normalize_bitrate
        if count <= 1 and source_title:
            heading = f"Convert “{source_title}”"
        elif count > 1:
            heading = f"Convert {count} videos"
        else:
            heading = title
        message = "Choose the audio format. Source videos are kept."
        if output_dir is not None:
            message += f"\nAudio is saved to: {output_dir}"
        self._header("headset", heading, message, tone="accent")

        ctk.CTkLabel(
            self._body, text="FORMAT", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=1, column=0, sticky="w", pady=(16, 4))
        default_format = self._format_defs["mp3"]
        self.format_var = ctk.StringVar(value=default_format.label)
        self.format_menu = ctk.CTkOptionMenu(
            self._body, values=list(self._format_by_label),
            variable=self.format_var, command=self._on_format_change,
            width=_BODY_WIDTH, height=34, corner_radius=10,
            font=theme.font(11), dropdown_font=theme.font(11),
            fg_color=theme.SURFACE_3, button_color=theme.BORDER,
            button_hover_color=theme.SURFACE_2, text_color=theme.TEXT,
            dropdown_fg_color=theme.SURFACE_2,
            dropdown_hover_color=theme.SURFACE_3,
            dropdown_text_color=theme.TEXT, dynamic_resizing=False,
        )
        self.format_menu.grid(row=2, column=0, sticky="ew")

        ctk.CTkLabel(
            self._body, text="QUALITY", anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=3, column=0, sticky="w", pady=(14, 4))
        self.bitrate_var = ctk.StringVar(value=f"{default_format.default_bitrate} kbps")
        self.bitrate_menu = ctk.CTkOptionMenu(
            self._body,
            values=[f"{rate} kbps" for rate in default_format.bitrates],
            variable=self.bitrate_var, width=_BODY_WIDTH, height=34,
            corner_radius=10, font=theme.font(11), dropdown_font=theme.font(11),
            fg_color=theme.SURFACE_3, button_color=theme.BORDER,
            button_hover_color=theme.SURFACE_2, text_color=theme.TEXT,
            dropdown_fg_color=theme.SURFACE_2,
            dropdown_hover_color=theme.SURFACE_3,
            dropdown_text_color=theme.TEXT, dynamic_resizing=False,
        )
        self.bitrate_menu.grid(row=4, column=0, sticky="ew")
        self._footer([("Cancel", None), ("Convert", "ok")], row=5, bind_return=True)

    def _on_format_change(self, label: str) -> None:
        fmt = self._format_by_label.get(label)
        if fmt is None:
            return
        try:
            self.format_var.set(label)
        except tk.TclError:
            pass
        if fmt.lossless:
            labels = ["Lossless"]
            value = "Lossless"
        else:
            labels = [f"{rate} kbps" for rate in fmt.bitrates]
            value = f"{fmt.default_bitrate} kbps"
        try:
            self.bitrate_menu.configure(values=labels, state="disabled" if fmt.lossless else "normal")
            self.bitrate_var.set(value)
        except tk.TclError:
            pass

    def _ok(self) -> None:
        fmt = self._format_by_label.get(self.format_var.get())
        if fmt is None:
            fmt = self._format_defs["mp3"]
        raw_bitrate = self.bitrate_var.get()
        bitrate = self._normalize_bitrate(fmt.key, raw_bitrate)
        self._finish({"format": fmt.key, "bitrate": bitrate})


def show_error(parent, title: str, message: str) -> None:
    MessageDialog(parent, title, message, kind="error").show()


def show_info(parent, title: str, message: str, *, icon: str | None = None) -> None:
    MessageDialog(parent, title, message, icon=icon).show()


def ask_yes_no(parent, title: str, message: str) -> bool:
    result = MessageDialog(
        parent, title, message, kind="question",
        choices=[("Cancel", "no"), ("Confirm", "yes")],
    ).show()
    return result == "yes"


class ShortcutsDialog(_ModalDialog):
    """Organised keyboard reference with key chips and descriptions."""

    def __init__(self, parent, shortcuts: Sequence[tuple[str, str]]) -> None:
        super().__init__(parent, "Keyboard shortcuts")
        self._header(
            "keyboard", "Keyboard shortcuts",
            "Control playback and move through lists without leaving the video.",
            tone="accent",
        )
        # Scrollable, height-capped list so a long shortcut reference never
        # grows taller than the screen.
        scroll = _SettingsScroll(
            self._body, fg_color="transparent", width=_BODY_WIDTH, height=360,
            corner_radius=0, scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER,
        )
        scroll.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        scroll.grid_columnconfigure(0, weight=1)
        card = ctk.CTkFrame(
            scroll, fg_color=theme.SURFACE_2, corner_radius=13,
            border_width=1, border_color=theme.BORDER,
        )
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        last = len(shortcuts) - 1
        for row, (keys, action) in enumerate(shortcuts):
            top = 8 if row == 0 else 2
            bottom = 8 if row == last else 2
            ctk.CTkLabel(
                card, text=keys, width=118, height=24, corner_radius=8,
                fg_color=theme.SURFACE_3, font=theme.font(10, "bold"),
                text_color=theme.TEXT, anchor="center",
            ).grid(row=row, column=0, sticky="w", padx=(12, 10), pady=(top, bottom))
            ctk.CTkLabel(
                card, text=action, anchor="w", justify="left", wraplength=250,
                font=theme.font(11), text_color=theme.TEXT_MUTED,
            ).grid(row=row, column=1, sticky="ew", padx=(0, 14), pady=(top, bottom))
        self._footer([("Close", None)], row=2, bind_return=True)


class TextEntryDialog(_ModalDialog):
    """One label, one entry, OK / Cancel. Used for typing a stream URL or a title."""

    def __init__(self, parent, title: str, prompt: str, initial: str = "") -> None:
        super().__init__(parent, title)
        self._header("link", title, prompt, tone="accent", message_color=theme.TEXT_MUTED)
        self.entry = styled_entry(self._body, height=42, font_size=13)
        self.entry.grid(row=1, column=0, sticky="ew", pady=(16, 0))
        if initial:
            self.entry.insert(0, initial)
        self.entry.bind("<Return>", lambda _e: self._ok())
        self._footer([("Cancel", None), ("OK", "ok")], row=2)
        self._focus_widget = self.entry

    def _ok(self) -> None:
        self._finish(self.entry.get().strip() or None)


class ImportPlaylistDialog(_ModalDialog):
    """Paste a URL, or Browse for a local .m3u/.m3u8 file."""

    def __init__(self, parent) -> None:
        super().__init__(parent, "Import Playlist")
        self._header(
            "playlist", "Import Playlist",
            "Paste a playlist URL, or browse for a local .m3u / .m3u8 file.",
            tone="accent",
        )
        ctk.CTkLabel(
            self._body, text="PLAYLIST SOURCE", anchor="w",
            font=theme.font(10, "bold"), text_color=theme.TEXT_DIM,
        ).grid(row=1, column=0, sticky="w", pady=(18, 6))
        source_row = ctk.CTkFrame(self._body, fg_color="transparent")
        source_row.grid(row=2, column=0, sticky="ew")
        source_row.grid_columnconfigure(0, weight=1)
        self.entry = styled_entry(
            source_row, placeholder_text="https://example.com/playlist.m3u8",
            height=42, font_size=12,
        )
        self.entry.grid(row=0, column=0, sticky="ew")
        self.entry.bind("<Return>", lambda _e: self._ok())
        ctk.CTkButton(
            source_row, text="Browse", image=_dialog_icon("folder", theme.TEXT, 16),
            compound="left", width=104, height=42, corner_radius=10, border_spacing=0,
            font=theme.font(12), fg_color=theme.SURFACE_3, hover_color=theme.BORDER,
            text_color=theme.TEXT, command=self._browse,
        ).grid(row=0, column=1, padx=(8, 0))
        self._footer([("Cancel", None), ("Import", "ok")], row=3)
        self._focus_widget = self.entry

    def _browse(self) -> None:
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            parent=self, title="Choose a playlist",
            filetypes=[("M3U playlists", "*.m3u *.m3u8"), ("All files", "*.*")],
        )
        if path:
            if self.entry.get():
                self.entry.delete(0, tk.END)
            self.entry.insert(0, path)

    def _ok(self) -> None:
        value = self.entry.get().strip()
        if value:
            self._finish(value)


class SleepTimerDialog(_ModalDialog):
    """Pick a sleep duration with a modern preset grid and custom field."""

    OPTIONS = (("Off", 0), ("5 minutes", 5), ("10 minutes", 10),
               ("15 minutes", 15), ("30 minutes", 30), ("60 minutes", 60))
    _SHORT = {
        "Off": "Off", "5 minutes": "5 min", "10 minutes": "10 min",
        "15 minutes": "15 min", "30 minutes": "30 min", "60 minutes": "60 min",
    }

    def __init__(self, parent, remaining: int | None = None) -> None:
        super().__init__(parent, "Sleep Timer")
        subtitle = (
            "Timer is off" if remaining is None
            else f"Currently running · {remaining // 60:02d}:{remaining % 60:02d} left"
        )
        self._header("moon", "Sleep Timer", subtitle, tone="alt")

        self._custom = ctk.StringVar()
        if remaining is None:
            initial_choice = "Off"
        else:
            exact = next(
                (label for label, minutes in self.OPTIONS
                 if minutes > 0 and minutes * 60 == remaining),
                None,
            )
            if exact is not None:
                initial_choice = exact
            else:
                initial_choice = "custom"
                self._custom.set(f"{remaining / 60:g}")
        self._choice = ctk.StringVar(value=initial_choice)

        presets = ctk.CTkFrame(self._body, fg_color="transparent")
        presets.grid(row=1, column=0, sticky="ew", pady=(16, 0))
        for column in range(3):
            presets.grid_columnconfigure(column, weight=1, uniform="preset")
        self._preset_buttons: dict[str, ctk.CTkButton] = {}
        for index, (label, _minutes) in enumerate(self.OPTIONS):
            row, column = divmod(index, 3)
            button = ctk.CTkButton(
                presets, text=self._SHORT.get(label, label), height=38, corner_radius=10,
                font=theme.font(12), border_width=1, border_color=theme.BORDER,
                command=lambda value=label: self._select(value),
            )
            padx = (0, 8) if column < 2 else (0, 0)
            pady = (0, 8) if row == 0 else (0, 0)
            button.grid(row=row, column=column, sticky="ew", padx=padx, pady=pady)
            self._preset_buttons[label] = button

        self._custom_card = ctk.CTkFrame(
            self._body, fg_color=theme.SURFACE_2, corner_radius=12,
            border_width=1, border_color=theme.BORDER,
        )
        self._custom_card.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self._custom_card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            self._custom_card, text="Custom", anchor="w",
            font=theme.font(12, "bold"), text_color=theme.TEXT,
        ).grid(row=0, column=0, padx=(14, 10), pady=10, sticky="w")
        self.custom_entry = ctk.CTkEntry(
            self._custom_card, textvariable=self._custom, placeholder_text="minutes",
            width=120, height=34, corner_radius=10, border_width=1,
            font=theme.font(12), fg_color=theme.SURFACE_3, border_color=theme.BORDER,
            text_color=theme.TEXT, placeholder_text_color=theme.TEXT_DIM,
        )
        self.custom_entry.grid(row=0, column=1, sticky="w", pady=10)
        ctk.CTkLabel(
            self._custom_card, text="minutes", anchor="w",
            font=theme.font(11), text_color=theme.TEXT_MUTED,
        ).grid(row=0, column=2, padx=(8, 14), sticky="w")
        self.custom_entry.bind("<FocusIn>", lambda _e: self._select("custom", clear=False))
        self.custom_entry.bind("<KeyRelease>", lambda _e: self._select("custom", clear=False))
        self.custom_entry.bind("<Return>", lambda _e: self._ok())

        self._footer([("Cancel", None), ("Set Timer", "ok")], row=3)
        self._refresh_presets()
        if initial_choice == "custom":
            self._focus_widget = self.custom_entry

    def _select(self, value: str, *, clear: bool = True) -> None:
        if self._choice.get() == value and not clear:
            self._refresh_presets()
            return
        self._choice.set(value)
        if clear and value != "custom" and self.custom_entry.get():
            self.custom_entry.delete(0, tk.END)
        if value == "custom":
            self.custom_entry.configure(border_color=theme.ACCENT_ALT)
        else:
            self.custom_entry.configure(border_color=theme.BORDER)
        self._refresh_presets()

    def _refresh_presets(self) -> None:
        selected = self._choice.get()
        for label, button in self._preset_buttons.items():
            active = label == selected
            button.configure(
                fg_color=theme.ACCENT_ALT_SOFT if active else theme.SURFACE_2,
                hover_color=theme.ACCENT_ALT_SOFT if active else theme.SURFACE_3,
                border_color=theme.ACCENT_ALT if active else theme.BORDER,
                text_color=theme.ACCENT_ALT if active else theme.TEXT,
            )
        custom_active = selected == "custom"
        self._custom_card.configure(
            fg_color=theme.SURFACE_3 if custom_active else theme.SURFACE_2,
            border_color=theme.ACCENT_ALT if custom_active else theme.BORDER,
        )

    def _ok(self) -> None:
        choice = self._choice.get()
        if choice == "custom":
            try:
                minutes = float(self._custom.get())
                if minutes <= 0:
                    raise ValueError
            except ValueError:
                self.custom_entry.configure(border_color=theme.ERROR_TEXT)
                self.custom_entry.focus_set()
                return
        else:
            minutes = dict(self.OPTIONS).get(choice, 0)
        self._finish(minutes)


class SettingsDialog(_ModalDialog):
    """Grouped, scrollable preferences dialog; returns a dict of updated settings."""

    _MODE_LABELS = {"Videos": "videos", "Music": "music", "Playlists": "playlists"}
    _THEME_LABELS = {"Dark": "dark", "Light": "light", "System": "system"}
    _THEME_BY_VALUE = {value: label for label, value in _THEME_LABELS.items()}
    _MODE_BY_VALUE = {value: label for label, value in _MODE_LABELS.items()}
    _QUALITY_LABELS = {"360p": "360p", "480p": "480p", "720p": "720p",
                       "1080p": "1080p", "best": "Best"}
    _QUALITY_BY_LABEL = {label: value for value, label in _QUALITY_LABELS.items()}

    def __init__(self, parent, *, settings=None,
                 enable_ytdl: bool | None = None,
                 confirm_exit: bool | None = None) -> None:
        super().__init__(parent, "Settings")
        from aurorax.storage.settings import Settings

        if settings is None:
            settings = Settings()
            if enable_ytdl is not None:
                settings.enable_ytdl = bool(enable_ytdl)
            if confirm_exit is not None:
                settings.confirm_exit = bool(confirm_exit)
        self._settings = settings
        self._header(
            "settings", "Settings",
            "Playback, YouTube, appearance, fullscreen and window preferences.",
            tone="accent",
        )
        from aurorax.services.ytdlp import ytdlp_executable
        self._ytdl_path = ytdlp_executable()

        scroll = _SettingsScroll(
            self._body, fg_color="transparent", width=_BODY_WIDTH, height=330,
            corner_radius=0, scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER,
        )
        scroll.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        scroll.grid_columnconfigure(0, weight=1)

        # ------------------------------------------------------------ Playback
        card = self._section(scroll, 0, "Playback")
        labels = self._labels_for((5, 10, 15, 30), settings.seek_step, " s")
        self._seek_labels = {label: int(label.split()[0]) for label in labels}
        self._seek_var = self._choice_row(
            card, 0, "Seek step",
            "Seconds skipped by the arrow keys and the back / forward buttons.",
            labels, f"{settings.seek_step} s",
        )
        labels = self._labels_for((10, 30, 60, 120), settings.seek_step_long, " s")
        self._long_seek_labels = {label: int(label.split()[0]) for label in labels}
        self._long_seek_var = self._choice_row(
            card, 2, "Long seek step",
            "Seconds skipped with Shift + ← / → for jumping in long videos.",
            labels, f"{settings.seek_step_long} s",
        )
        self._speed_labels = {
            "0.75×": 0.75, "1.0×": 1.0, "1.25×": 1.25,
            "1.5×": 1.5, "2.0×": 2.0,
        }
        speed_label = next(
            (label for label, value in self._speed_labels.items()
             if abs(value - settings.playback_speed) < 0.01),
            "1.0×",
        )
        self._speed_var = self._choice_row(
            card, 4, "Playback speed",
            "Default playback speed; also change it from the speed button on the transport bar.",
            list(self._speed_labels), speed_label,
        )
        self._norm_var = ctk.BooleanVar(value=bool(settings.audio_normalize))
        self._toggle_row(
            card, 6, "Audio normalization",
            "Apply mpv's dynaudnorm filter to even out loud and quiet passages.",
            self._norm_var,
        )
        self._hwdec_var = ctk.BooleanVar(value=bool(settings.hardware_decoding))
        self._toggle_row(
            card, 8, "Hardware video decoding",
            "Use VAAPI hardware decoding when available; turn off to force software decoding.",
            self._hwdec_var,
        )
        self._resume_var = ctk.BooleanVar(value=bool(settings.resume_playback))
        self._toggle_row(
            card, 10, "Resume playback",
            "Remember where you stopped in local files and YouTube videos (never live TV or radio).",
            self._resume_var, last=True,
        )

        # ------------------------------------------------------------- YouTube
        card = self._section(scroll, 2, "YouTube & streaming")
        self._ytdl_var = ctk.BooleanVar(value=bool(settings.enable_ytdl))
        self._toggle_row(
            card, 0, "YouTube & streaming links",
            "Use yt-dlp for YouTube, Twitch and other supported URLs.",
            self._ytdl_var, command=self._refresh_ytdl, last=True,
        )
        self._ytdl_status = ctk.CTkLabel(
            card, text="", anchor="w", justify="left", wraplength=360,
            font=theme.font(10), text_color=theme.TEXT_DIM,
        )
        self._ytdl_status.grid(row=1, column=0, columnspan=2, sticky="w",
                               padx=(14, 14), pady=(0, 11))
        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER, corner_radius=0).grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=14,
        )
        limit_choices = sorted({5, 10, 20, 30, 50, 100, settings.youtube_limit})
        self._yt_limit_labels = {str(value): value for value in limit_choices}
        self._yt_limit_var = self._choice_row(
            card, 3, "Results per search",
            "How many videos each YouTube search fetches (1–100).",
            list(self._yt_limit_labels), str(settings.youtube_limit),
        )
        self._yt_mode_var = self._choice_row(
            card, 5, "Default category",
            "Starting YouTube tab for new searches: videos, music or playlists.",
            list(self._MODE_LABELS), self._MODE_BY_VALUE.get(settings.youtube_search_mode, "Videos"),
        )
        self._yt_quality_var = self._choice_row(
            card, 7, "Video quality",
            "YouTube playback resolution: 360p/480p/720p/1080p, or Best. Higher needs more CPU and bandwidth.",
            list(self._QUALITY_LABELS.values()),
            self._QUALITY_LABELS.get(settings.youtube_quality, "720p"),
        )
        self._yt_remember_var = ctk.BooleanVar(value=bool(settings.youtube_remember_query))
        self._toggle_row(
            card, 9, "Remember last search",
            "Restore your last YouTube search when AuroraX starts; turn off to always start with an empty search box.",
            self._yt_remember_var, last=True,
        )

        # ----------------------------------------------------------- Appearance
        card = self._section(scroll, 4, "Appearance")
        self._theme_var = self._segmented_row(
            card, 0, "Theme",
            "Dark, Light, or System to follow your desktop appearance. Applies immediately.",
            list(self._THEME_LABELS),
            self._THEME_BY_VALUE.get(settings.theme_mode, "Dark"),
            last=True,
        )

        # ------------------------------------------------- Video & full screen
        card = self._section(scroll, 6, "Video & fullscreen")
        self._art_var = ctk.BooleanVar(value=bool(settings.show_audio_art))
        self._toggle_row(
            card, 0, "Animated audio artwork",
            "Show the animated music visual when playing audio without cover art.",
            self._art_var,
        )
        timeout_labels = ["1.5 s", "2.6 s", "4 s", "7 s"]
        timeout_values = {"1.5 s": 1500, "2.6 s": 2600, "4 s": 4000, "7 s": 7000}
        current_timeout = self._match_choice(timeout_values, settings.overlay_timeout_ms, " s", 1000)
        if current_timeout not in timeout_values:
            timeout_labels.append(current_timeout)
            timeout_values[current_timeout] = settings.overlay_timeout_ms
        self._overlay_timeout_labels = timeout_values
        self._overlay_timeout_var = self._choice_row(
            card, 2, "Fullscreen controls timeout",
            "How long the floating control bar stays visible over video before fading.",
            timeout_labels, current_timeout,
        )
        opacity_labels = ["60%", "75%", "90%", "100%"]
        opacity_values = {label: int(label.rstrip("%")) for label in opacity_labels}
        current_opacity = self._match_choice(opacity_values, settings.overlay_opacity, "%", 1)
        if current_opacity not in opacity_values:
            opacity_labels.append(current_opacity)
            opacity_values[current_opacity] = settings.overlay_opacity
        self._overlay_opacity_labels = opacity_values
        self._overlay_opacity_var = self._choice_row(
            card, 4, "Fullscreen controls opacity",
            "Translucency of the floating control bar over video (lower is more see-through).",
            opacity_labels, current_opacity, last=True,
        )

        # ---------------------------------------------------------- Mini player
        card = self._section(scroll, 8, "Mini player")
        self._mini_size_labels: dict[str, tuple[int, int] | None] = {}
        mini_labels: list[str] = []
        for width, height in MINI_SIZE_PRESETS:
            label = f"{width}×{height}"
            if (width, height) == (MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT):
                label += " (standard)"
            elif (width, height) == (MINI_MAX_WIDTH, MINI_MAX_HEIGHT):
                label += " (maximum)"
            self._mini_size_labels[label] = (width, height)
            mini_labels.append(label)
        current_mini = (int(settings.mini_width), int(settings.mini_height))
        current_mini_label = next(
            (
                label for label, size in self._mini_size_labels.items()
                if size == current_mini
            ),
            None,
        )
        if current_mini_label is None:
            current_mini_label = f"{current_mini[0]}×{current_mini[1]} (current)"
            self._mini_size_labels[current_mini_label] = current_mini
            mini_labels.append(current_mini_label)
        self._mini_custom_label = "Custom…"
        self._mini_size_labels[self._mini_custom_label] = None
        mini_labels.append(self._mini_custom_label)
        self._mini_size_var = self._choice_row(
            card, 0, "Mini player size",
            f"Window size for the compact mini player ({MINI_MIN_WIDTH}×{MINI_MIN_HEIGHT}–"
            f"{MINI_MAX_WIDTH}×{MINI_MAX_HEIGHT}). Applies immediately while mini mode is open.",
            mini_labels, current_mini_label,
            width=176, command=self._on_mini_size_choice,
        )
        self._mini_preset_var = self._mini_size_var

        self._row_text(
            card, 2, "Custom size",
            "Width and height in pixels; values are clamped to the allowed range.",
            wrap=205,
        )
        custom_row = ctk.CTkFrame(card, fg_color="transparent")
        custom_row.grid(row=2, column=1, sticky="e", padx=(0, 14))
        self._mini_width_var = ctk.StringVar(value=str(current_mini[0]))
        self._mini_height_var = ctk.StringVar(value=str(current_mini[1]))
        self._mini_width_entry = styled_entry(
            custom_row, textvariable=self._mini_width_var,
            width=62, height=30, font_size=10,
        )
        self._mini_width_entry.pack(side="left")
        ctk.CTkLabel(
            custom_row, text="×", width=16, font=theme.font(11, "bold"),
            text_color=theme.TEXT_MUTED,
        ).pack(side="left", padx=2)
        self._mini_height_entry = styled_entry(
            custom_row, textvariable=self._mini_height_var,
            width=62, height=30, font_size=10,
        )
        self._mini_height_entry.pack(side="left")
        for entry in (self._mini_width_entry, self._mini_height_entry):
            entry.bind("<KeyRelease>", self._on_mini_custom_edit, add="+")
            entry.bind("<FocusIn>", self._on_mini_custom_focus, add="+")
        self._divider(card, 3)

        self._row_text(
            card, 4, "Restore standard size",
            f"Return the mini player to {MINI_WIDTH_DEFAULT}×{MINI_HEIGHT_DEFAULT}.",
            wrap=235,
        )
        self._mini_restore_button = ctk.CTkButton(
            card, text=f"Restore {MINI_WIDTH_DEFAULT}×{MINI_HEIGHT_DEFAULT}",
            width=128, height=32, corner_radius=9, border_spacing=0,
            font=theme.font(10), fg_color=theme.SURFACE_3,
            hover_color=theme.BORDER, text_color=theme.TEXT,
            command=self._restore_standard_mini_size,
        )
        self._mini_restore_button.grid(row=4, column=1, sticky="e", padx=(0, 14))
        self._mini_standard_button = self._mini_restore_button

        # -------------------------------------------------- Window & behaviour
        card = self._section(scroll, 10, "Window & behaviour")
        self._topmost_var = ctk.BooleanVar(value=bool(settings.always_on_top))
        self._toggle_row(
            card, 0, "Always on top",
            "Keep the player window above other windows.",
            self._topmost_var,
        )
        self._maximized_var = ctk.BooleanVar(value=bool(settings.start_maximized))
        self._toggle_row(
            card, 2, "Start maximized",
            "Open the next launch in a maximized window.",
            self._maximized_var,
        )
        self._remember_var = ctk.BooleanVar(value=bool(settings.remember_window_size))
        self._toggle_row(
            card, 4, "Remember window size",
            "Save the normal window size on exit and restore it next launch.",
            self._remember_var,
        )
        self._confirm_var = ctk.BooleanVar(value=bool(settings.confirm_exit))
        self._toggle_row(
            card, 6, "Confirm before quitting",
            "Ask before closing the app while something is playing.",
            self._confirm_var,
        )
        self._recursive_var = ctk.BooleanVar(value=bool(settings.scan_subfolders))
        self._toggle_row(
            card, 8, "Scan subfolders",
            "Include music and video inside subfolders when opening a local folder.",
            self._recursive_var,
        )
        self._clear_confirm_var = ctk.BooleanVar(value=bool(settings.confirm_clear_queue))
        self._toggle_row(
            card, 10, "Confirm before clearing playlist",
            "Ask before removing every item from the Playlist tab.",
            self._clear_confirm_var,
        )
        self._playlist_import_labels = {
            "Append to playlist": "append", "Replace playlist": "replace",
        }
        current_import_label = (
            "Replace playlist"
            if settings.playlist_import_mode == "replace" else "Append to playlist"
        )
        self._playlist_import_var = self._choice_row(
            card, 12, "When adding a playlist",
            "Importing, dropping or expanding a playlist: append it to the current Playlist, or replace everything in it.",
            list(self._playlist_import_labels), current_import_label,
            last=True, width=148,
        )

        # ------------------------------------------------------------- Downloads
        card = self._section(scroll, 12, "Downloads")
        self._download_dir_var = ctk.StringVar(value=str(settings.effective_download_dir))
        self._row_text(
            card, 0, "Download folder",
            "Where downloaded YouTube videos are saved (~/Downloads/AuroraX by default).",
            wrap=210,
        )
        folder_row = ctk.CTkFrame(card, fg_color="transparent")
        folder_row.grid(row=0, column=1, sticky="e", padx=(0, 14))
        styled_entry(
            folder_row, textvariable=self._download_dir_var,
            width=150, height=30, font_size=10,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            folder_row, text="…", width=30, height=30, corner_radius=9,
            border_spacing=0, font=theme.font(12, "bold"),
            fg_color=theme.SURFACE_3, hover_color=theme.BORDER,
            text_color=theme.TEXT, command=self._browse_download_dir,
        ).pack(side="left")
        self._divider(card, 1)
        self._dl_quality_labels = {
            "Ask each time": "ask", "Use YouTube quality": "youtube",
        }
        current_dl_label = (
            "Use YouTube quality"
            if settings.download_quality_mode == "youtube" else "Ask each time"
        )
        self._dl_quality_var = self._choice_row(
            card, 2, "Download quality",
            "Ask each time prompts before every download; otherwise reuse the YouTube quality setting.",
            list(self._dl_quality_labels), current_dl_label, last=True, width=148,
        )

        # ---------------------------------------------------------------- About
        card = self._section(scroll, 14, "About")
        about = ctk.CTkFrame(card, fg_color="transparent")
        about.grid(row=0, column=0, sticky="ew", padx=14, pady=12)
        about.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            about, text=config.APP_NAME, anchor="w", font=theme.font(13, "bold"),
            text_color=theme.TEXT,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            about, text=f"Version {__version__} · MIT License", anchor="w",
            font=theme.font(10), text_color=theme.TEXT_MUTED,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        ctk.CTkButton(
            about, text="GitHub repository", image=_dialog_icon("link", theme.TEXT, 16),
            compound="left", width=156, height=34, corner_radius=10,
            font=theme.font(11), fg_color=theme.SURFACE_3, hover_color=theme.BORDER,
            text_color=theme.TEXT,
            command=lambda: webbrowser.open(config.APP_GITHUB),
        ).grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))

        self._refresh_ytdl()
        self._footer([("Cancel", None), ("Save", "ok")], row=2, bind_return=True)

    @staticmethod
    def _labels_for(values: tuple[int, ...], current: int, suffix: str) -> list[str]:
        numbers = list(values)
        if current not in numbers:
            numbers.append(current)
            numbers.sort()
        return [f"{value}{suffix}" for value in numbers]

    @staticmethod
    def _match_choice(mapping: dict[str, int], current: int, suffix: str, scale: int) -> str:
        for label, value in mapping.items():
            if value == current:
                return label
        number = current / scale
        text = f"{number:g}"
        return f"{text}{suffix}"

    def _section(self, parent, row: int, title: str):
        ctk.CTkLabel(
            parent, text=title.upper(), anchor="w", font=theme.font(10, "bold"),
            text_color=theme.TEXT_DIM,
        ).grid(row=row, column=0, sticky="w", padx=(4, 0), pady=(4, 6))
        card = ctk.CTkFrame(
            parent, fg_color=theme.SURFACE_2, corner_radius=13,
            border_width=1, border_color=theme.BORDER,
        )
        card.grid(row=row + 1, column=0, sticky="ew", pady=(0, 12))
        card.grid_columnconfigure(0, weight=1)
        return card

    def _row_text(self, parent, row: int, title: str, description: str,
                  wrap: int = 290) -> ctk.CTkFrame:
        text = ctk.CTkFrame(parent, fg_color="transparent")
        text.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=(12, 12))
        ctk.CTkLabel(
            text, text=title, anchor="w", font=theme.font(12, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            text, text=description, anchor="w", justify="left", wraplength=wrap,
            font=theme.font(10), text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", pady=(3, 0))
        return text

    def _divider(self, parent, row: int) -> None:
        ctk.CTkFrame(parent, height=1, fg_color=theme.BORDER, corner_radius=0).grid(
            row=row, column=0, columnspan=2, sticky="ew", padx=14,
        )

    def _toggle_row(self, parent, row: int, title: str, description: str,
                    variable: ctk.BooleanVar, *, command=None, last: bool = False):
        self._row_text(parent, row, title, description, wrap=250)
        switch = ctk.CTkSwitch(
            parent, text="", variable=variable, width=44, height=24,
            switch_width=40, switch_height=22, fg_color=theme.SURFACE_3,
            progress_color=theme.ACCENT, button_color=theme.TEXT,
            button_hover_color=theme.TEXT, command=command or (lambda: None),
        )
        switch.grid(row=row, column=1, sticky="e", padx=(0, 14))
        if not last:
            self._divider(parent, row + 1)
        return switch

    def _on_mini_size_choice(self, label: str) -> None:
        try:
            if self._mini_size_var.get() != label:
                self._mini_size_var.set(label)
        except tk.TclError:
            pass
        size = self._mini_size_labels.get(label)
        if size is None:
            try:
                self._mini_width_entry.focus_set()
            except tk.TclError:
                pass
            return
        width, height = size
        self._set_mini_entries(width, height)

    def _set_mini_entries(self, width: int, height: int) -> None:
        self._mini_width_var.set(str(int(width)))
        self._mini_height_var.set(str(int(height)))

    def _on_mini_custom_focus(self, _event=None) -> None:
        self._select_mini_custom()

    def _on_mini_custom_edit(self, _event=None) -> None:
        self._select_mini_custom()

    def _select_mini_custom(self) -> None:
        try:
            if self._mini_size_var.get() != self._mini_custom_label:
                self._mini_size_var.set(self._mini_custom_label)
        except tk.TclError:
            pass

    def _restore_standard_mini_size(self) -> None:
        self._set_mini_entries(MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT)
        try:
            self._mini_size_var.set(
                next(
                    label for label, size in self._mini_size_labels.items()
                    if size == (MINI_WIDTH_DEFAULT, MINI_HEIGHT_DEFAULT)
                )
            )
        except (StopIteration, tk.TclError):
            pass

    def _mini_size_from_dialog(self) -> tuple[int, int]:
        """Current dialog choice, clamped to the mini-player bounds."""
        label = self._mini_size_var.get()
        if label in self._mini_size_labels:
            size = self._mini_size_labels[label]
            if size is not None:
                return clamp_mini_size(*size)
        defaults = (
            int(getattr(self._settings, "mini_width", MINI_WIDTH_DEFAULT)),
            int(getattr(self._settings, "mini_height", MINI_HEIGHT_DEFAULT)),
        )

        def parse(variable, fallback: int) -> int:
            try:
                value = int(float(str(variable.get()).strip()))
            except (TypeError, ValueError):
                return fallback
            return value

        width = parse(self._mini_width_var, defaults[0])
        height = parse(self._mini_height_var, defaults[1])
        return clamp_mini_size(width, height)

    def _choice_row(self, parent, row: int, title: str, description: str,
                    labels: list[str], current: str, *, last: bool = False,
                    width: int = 108, command=None):
        self._row_text(parent, row, title, description, wrap=210)
        var = ctk.StringVar(value=current)
        menu = ctk.CTkOptionMenu(
            parent, values=list(labels), variable=var, width=width, height=32,
            corner_radius=10, font=theme.font(11), dropdown_font=theme.font(11),
            fg_color=theme.SURFACE_3, button_color=theme.BORDER,
            button_hover_color=theme.SURFACE_2, text_color=theme.TEXT,
            dropdown_fg_color=theme.SURFACE_2, dropdown_hover_color=theme.SURFACE_3,
            dropdown_text_color=theme.TEXT, dynamic_resizing=False,
            command=command,
        )
        menu.grid(row=row, column=1, sticky="e", padx=(0, 14))
        if not last:
            self._divider(parent, row + 1)
        return var

    def _segmented_row(self, parent, row: int, title: str, description: str,
                       labels: list[str], current: str, *, last: bool = False):
        self._row_text(parent, row, title, description, wrap=220)
        var = ctk.StringVar(value=current)
        control = ctk.CTkSegmentedButton(
            parent, values=list(labels), variable=var, height=32, corner_radius=9,
            font=theme.font(11), fg_color=theme.SURFACE_3,
            selected_color=theme.ACCENT_SOFT, selected_hover_color=theme.ACCENT_SOFT_HOVER,
            unselected_color=theme.SURFACE_3, unselected_hover_color=theme.BORDER,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        )
        try:
            control.set(current)
        except (tk.TclError, ValueError):
            pass
        control.grid(row=row, column=1, sticky="e", padx=(0, 14))
        if not last:
            self._divider(parent, row + 1)
        return var

    def _refresh_ytdl(self) -> None:
        enabled = bool(self._ytdl_var.get())
        if self._ytdl_path:
            self._ytdl_status.configure(
                text=f"yt-dlp found: {self._ytdl_path}",
                text_color=theme.SUCCESS_TEXT if enabled else theme.TEXT_DIM,
            )
        else:
            self._ytdl_status.configure(
                text="yt-dlp was not found on PATH — install it to play YouTube links.",
                text_color=theme.ERROR_TEXT if enabled else theme.TEXT_DIM,
            )

    def _browse_download_dir(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self, title="Choose download folder",
            initialdir=self._download_dir_var.get() or str(Path.home() / "Downloads"),
        )
        if chosen:
            self._download_dir_var.set(chosen)

    def _ok(self) -> None:
        mini_width, mini_height = self._mini_size_from_dialog()
        self._finish({
            "download_dir": self._download_dir_var.get().strip(),
            "mini_width": mini_width,
            "mini_height": mini_height,
            "download_quality": self._dl_quality_labels.get(
                self._dl_quality_var.get(), "ask"
            ),
            "enable_ytdl": bool(self._ytdl_var.get()),
            "confirm_exit": bool(self._confirm_var.get()),
            "confirm_clear_queue": bool(self._clear_confirm_var.get()),
            "playlist_import_mode": self._playlist_import_labels.get(
                self._playlist_import_var.get(), "append"
            ),
            "scan_subfolders": bool(self._recursive_var.get()),
            "seek_step": self._seek_labels.get(self._seek_var.get(), 5),
            "seek_step_long": self._long_seek_labels.get(self._long_seek_var.get(), 10),
            "youtube_limit": self._yt_limit_labels.get(self._yt_limit_var.get(), 20),
            "youtube_search_mode": self._MODE_LABELS.get(self._yt_mode_var.get(), "videos"),
            "youtube_quality": self._QUALITY_BY_LABEL.get(self._yt_quality_var.get(), "720p"),
            "youtube_remember_query": bool(self._yt_remember_var.get()),
            "playback_speed": self._speed_labels.get(self._speed_var.get(), 1.0),
            "audio_normalize": bool(self._norm_var.get()),
            "resume_playback": bool(self._resume_var.get()),
            "hardware_decoding": bool(self._hwdec_var.get()),
            "show_audio_art": bool(self._art_var.get()),
            "always_on_top": bool(self._topmost_var.get()),
            "start_maximized": bool(self._maximized_var.get()),
            "remember_window_size": bool(self._remember_var.get()),
            "overlay_timeout_ms": self._overlay_timeout_labels.get(
                self._overlay_timeout_var.get(), 2600),
            "overlay_opacity": self._overlay_opacity_labels.get(
                self._overlay_opacity_var.get(), 90),
            "theme_mode": self._THEME_LABELS.get(self._theme_var.get(), "dark"),
        })


class PlaybackErrorDialog(MessageDialog):
    """Shown once when a channel fails: no silent skipping through a whole list."""

    def __init__(self, parent, title: str, message: str) -> None:
        super().__init__(
            parent, title, message, kind="error",
            choices=[("Close", "close"), ("Next channel", "next"), ("Retry", "retry")],
        )
