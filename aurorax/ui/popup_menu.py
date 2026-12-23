"""Rounded themed pop-up menus (replaces square native tk.Menu pop-ups)."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Sequence

import customtkinter as ctk

from aurorax.ui import theme


class PopupMenu(ctk.CTkToplevel):
    """A compact rounded menu that fits the app's dark/light palette.

    ``items`` is a sequence of ``(label, command)`` pairs; ``label=None``
    inserts a divider. Unlike ``tk.Menu`` it has proper padding, font scaling
    and rounded corners on both the menu and its items.
    """

    def __init__(
        self, master: tk.Misc, items: Sequence[tuple[str | None, Callable[[], None]]],
        *, width: int = 224,
    ) -> None:
        self._owner = master.winfo_toplevel()
        super().__init__(self._owner)
        self.overrideredirect(True)
        self.configure(
            fg_color=theme.SURFACE_2, border_width=1, border_color=theme.BORDER,
            corner_radius=12,
        )
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.geometry(f"{int(width)}x1")

        body = ctk.CTkFrame(self, fg_color="transparent", corner_radius=12)
        body.pack(fill="both", expand=True, padx=6, pady=6)
        for label, command in items:
            if label is None:
                ctk.CTkFrame(
                    body, height=1, fg_color=theme.BORDER, corner_radius=0,
                ).pack(fill="x", padx=8, pady=4)
                continue
            button = ctk.CTkButton(
                body, text=label, anchor="w", height=34, corner_radius=8,
                border_spacing=0, font=theme.font(12),
                fg_color="transparent", hover_color=theme.ACCENT_SOFT,
                text_color=theme.TEXT,
                command=lambda cmd=command: self._run(cmd),
            )
            button.pack(fill="x")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<FocusOut>", lambda _e: self.destroy())
        self._dismiss_bind = self._owner.bind(
            "<ButtonPress-1>", lambda _e: self.destroy(), add="+",
        )

    def _run(self, command: Callable[[], None]) -> None:
        self.destroy()
        command()

    def show_at(self, x: int, y: int) -> None:
        self.update_idletasks()
        width = self.winfo_reqwidth()
        height = self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(
            f"{width}x{height}+{max(4, min(int(x), sw - width - 4))}"
            f"+{max(4, min(int(y), sh - height - 4))}"
        )
        self.deiconify()
        try:
            self.focus_force()
        except tk.TclError:
            pass

    def destroy(self) -> None:
        bind_id = getattr(self, "_dismiss_bind", None)
        if bind_id:
            try:
                self._owner.unbind("<ButtonPress-1>", bind_id)
            except tk.TclError:
                pass
            self._dismiss_bind = None
        super().destroy()
