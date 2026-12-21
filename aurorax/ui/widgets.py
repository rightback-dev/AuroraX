"""Small shared UI helpers: modern toolbar buttons and lightweight tooltips."""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from aurorax.ui import theme


def _tinted_icon(image, color: str):
    """Recolour a CTkImage glyph (preserving its alpha) for a solid button."""
    try:
        from PIL import Image, ImageColor

        source = getattr(image, "_light_image", None) or getattr(image, "_dark_image", None)
        if source is None:
            return image
        size = getattr(image, "_size", None) or source.size
        rgb = ImageColor.getrgb(color)
        solid = Image.new("RGBA", source.size, rgb + (255,))
        solid.putalpha(source.getchannel("A"))
        return ctk.CTkImage(light_image=solid, dark_image=solid, size=size)
    except Exception:  # noqa: BLE001 - never break a button over icon tinting
        return image


class Tooltip:
    """A small themed hover hint for icon buttons (no external dependency)."""

    _open: "Tooltip | None" = None

    def __init__(self, widget: tk.Misc, text: str, delay_ms: int = 420) -> None:
        self._widget = widget
        self._text = text
        self._delay_ms = delay_ms
        self._after_id: str | None = None
        self._window: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def update(self, text: str) -> None:
        """Change the hint text in place instead of adding another binding set."""
        text = str(text or "")
        if text == self._text:
            return
        self._text = text
        if self._window is not None:
            self._destroy_window()

    def _schedule(self, _event=None) -> None:
        self._cancel()
        try:
            self._after_id = self._widget.after(self._delay_ms, self._show)
        except tk.TclError:
            self._after_id = None

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self._widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if Tooltip._open is not None:
            Tooltip._open._destroy_window()
        try:
            if not self._widget.winfo_exists():
                return
            x = self._widget.winfo_rootx() + self._widget.winfo_width() // 2
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 8
        except tk.TclError:
            return
        window = tk.Toplevel(self._widget)
        window.withdraw()
        window.overrideredirect(True)
        try:
            window.attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(window, bg=theme.BORDER, bd=0)
        frame.pack()
        tk.Label(
            frame, text=self._text, bg=theme.SURFACE_3, fg=theme.TEXT,
            font=(theme.family(), 9), padx=9, pady=5,
        ).pack(padx=1, pady=1)
        window.update_idletasks()
        width = window.winfo_reqwidth()
        height = window.winfo_reqheight()
        sw, sh = self._widget.winfo_screenwidth(), self._widget.winfo_screenheight()
        x = max(4, min(x - width // 2, sw - width - 4))
        y = max(4, min(y, sh - height - 4))
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        self._window = window
        Tooltip._open = self

    def _destroy_window(self) -> None:
        window, self._window = self._window, None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _hide(self, _event=None) -> None:
        self._cancel()
        self._destroy_window()
        if Tooltip._open is self:
            Tooltip._open = None


def attach_tooltip(widget: tk.Misc, text: str | None) -> None:
    if text:
        Tooltip(widget, text)


# kind -> palette token names, resolved when a button is built so a panel
# created after a live theme switch never reuses old colours.
_KIND_TOKENS = {
    # kind: (fg, hover, text)
    "primary": ("ACCENT", "ACCENT_HOVER", "ACCENT_FG"),
    "soft": ("ACCENT_SOFT", "ACCENT_SOFT_HOVER", "ACCENT"),
    "secondary": ("SURFACE_3", "BORDER", "TEXT"),
    "alt": ("ACCENT_ALT_SOFT", "SURFACE_3", "ACCENT_ALT"),
    "danger": (None, "ERROR_SOFT", "ERROR_TEXT"),
    "ghost": (None, "SURFACE_3", "TEXT_MUTED"),
}


def _kind_colors(kind: str) -> tuple[str, str, str]:
    tokens = _KIND_TOKENS.get(kind, _KIND_TOKENS["secondary"])
    return tuple(  # type: ignore[return-value]
        "transparent" if token is None else getattr(theme, token)
        for token in tokens
    )


def _text_width(label: str, font) -> float:
    try:
        return float(font.measure(label))
    except Exception:  # noqa: BLE001 - fallback before a Tk root exists / odd fonts
        return len(label) * 6.2


def tool_button(
    parent,
    icons: dict,
    *,
    label: str = "",
    icon: str | None = None,
    command=None,
    kind: str = "secondary",
    tooltip_text: str | None = None,
    width: int | None = None,
    height: int = 32,
) -> ctk.CTkButton:
    """Compact rounded toolbar button with optional icon, label and tooltip."""
    fg, hover, text_color = _kind_colors(kind)
    image = icons.get(icon) if icon else None
    if image is not None and kind == "primary":
        image = _tinted_icon(image, text_color)
    font = theme.font(11)
    if width is None:
        if not label:
            width = height
        else:
            width = max(40, int(round(_text_width(label, font))) + (38 if image is not None else 26))
    button = ctk.CTkButton(
        parent,
        text=label,
        image=image,
        compound="left",
        width=width,
        height=height,
        corner_radius=max(8, min(11, height // 3)),
        border_spacing=0,
        font=font,
        fg_color=fg,
        hover_color=hover,
        text_color=text_color,
        command=command or (lambda: None),
    )
    if kind == "primary" and icon:
        # Remember the icon name so a live theme switch can re-tint it with
        # the new ACCENT_FG colour.
        button._primary_icon_name = icon
    attach_tooltip(button, tooltip_text)
    return button


def styled_entry(
    parent,
    *,
    placeholder_text: str = "",
    height: int = 34,
    font_size: int = 12,
    **kwargs,
) -> ctk.CTkEntry:
    """Themed single-line entry with a subtle accent focus ring."""
    entry = ctk.CTkEntry(
        parent,
        placeholder_text=placeholder_text,
        height=height,
        corner_radius=max(8, min(11, height // 3)),
        border_width=1,
        fg_color=theme.SURFACE_2,
        border_color=theme.BORDER,
        text_color=theme.TEXT,
        placeholder_text_color=theme.TEXT_DIM,
        font=theme.font(font_size),
        **kwargs,
    )
    entry.bind(
        "<FocusIn>",
        lambda _e, widget=entry: _safe_configure(widget, border_color=theme.ACCENT),
        add="+",
    )
    entry.bind(
        "<FocusOut>",
        lambda _e, widget=entry: _safe_configure(widget, border_color=theme.BORDER),
        add="+",
    )
    return entry


def _safe_configure(widget, **kwargs) -> None:
    try:
        widget.configure(**kwargs)
    except tk.TclError:
        pass


def _fit_text(text: str, font, max_px: int) -> str:
    """Truncate ``text`` with an ellipsis so that it fits in ``max_px`` pixels."""
    text = text or ""
    max_px = int(max_px)
    if max_px <= 0 or not text:
        return ""
    try:
        if font.measure(text) <= max_px:
            return text
        ellipsis = "…"
        if font.measure(ellipsis) > max_px:
            return ""
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if font.measure(text[:mid].rstrip() + ellipsis) <= max_px:
                low = mid
            else:
                high = mid - 1
        return text[:low].rstrip() + ellipsis
    except tk.TclError:
        return text if len(text) <= 90 else text[:89] + "…"


class ElidedLabel(ctk.CTkLabel):
    """A single-line label that keeps its full text and elides to the real width.

    ``set_text`` stores the complete string; on every resize the displayed text
    is shortened with an ellipsis only as far as the available pixels require.
    Geometry propagation is disabled, so a long title never widens its grid
    column or pushes neighbouring widgets; give the label a weighted cell with
    ``sticky="ew"``.
    """

    def __init__(self, master, text: str = "", *, font=None, anchor: str = "w", **kwargs) -> None:
        super().__init__(master, text="", anchor=anchor, font=font, **kwargs)
        # A label must never advertise its text width to the geometry manager.
        # Otherwise a long title widens its grid column and pushes the timeline
        # or transport controls out of the window. With propagation disabled the
        # widget keeps the width its cell gives it and only the *displayed*
        # text is elided, so layout is independent of the playing item's title.
        self.grid_propagate(False)
        self._full_text = str(text or "")
        self._measure_font = font if font is not None else self._font
        self._fit_width = 0
        self._painted_text: str | None = None
        # CTkLabel.bind() forwards to its inner text label (whose width is just
        # the text), so listen on the full-size canvas instead.
        self._canvas.bind("<Configure>", self._on_configure, add="+")
        self._apply_text()

    @property
    def full_text(self) -> str:
        return self._full_text

    def set_text(self, text: str) -> None:
        value = str(text or "")
        if value == self._full_text:
            return
        self._full_text = value
        self._apply_text()

    def _on_configure(self, event) -> None:
        width = max(0, int(event.width) - 2)
        if width != self._fit_width:
            self._fit_width = width
            self._apply_text()

    def _apply_text(self) -> None:
        width = self._fit_width or self.winfo_width()
        if not self._full_text:
            shown = ""
        elif width <= 1:
            # No real width yet (first layout pass): paint nothing rather than
            # the full string, which would briefly overflow the row.
            shown = ""
        else:
            shown = _fit_text(self._full_text, self._measure_font, width - 2)
        if shown != self._painted_text:
            self._painted_text = shown
            try:
                self.configure(text=shown)
            except tk.TclError:
                pass
