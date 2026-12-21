"""Design tokens, palettes and the shared Treeview style.

One place defines the palette, type scale and row colours so every panel stays
consistent. Nothing here imports an engine or touches playback state.

Two palettes are available (dark and light). ``apply_theme()`` selects one,
updates CustomTkinter's appearance mode and can repaint an existing widget tree
in place, so the theme setting takes effect immediately without restarting.
"""
from __future__ import annotations

import platform
import tkinter as tk
from tkinter import ttk
from typing import Any

import customtkinter as ctk

# --- palettes ------------------------------------------------------------- #
# Every token exists in both palettes. The look is a calm, flat desktop player:
# layered slate surfaces in dark mode, clean white cards in light mode, and a
# single restrained blue accent for primary actions and active states.
DARK_PALETTE = {
    "BG": "#0b0e14",
    "SURFACE": "#121822",
    "SURFACE_2": "#171f2b",
    "SURFACE_3": "#222c3c",
    "BORDER": "#293548",
    "TEXT": "#eef3fa",
    "TEXT_MUTED": "#97a6bb",
    "TEXT_DIM": "#68778d",
    "ACCENT": "#6ea8ff",
    "ACCENT_HOVER": "#8ebcff",
    "ACCENT_SOFT": "#1a2f52",
    "ACCENT_SOFT_HOVER": "#213b66",
    "ACCENT_FG": "#07101e",
    "ACCENT_ALT": "#b7a4ff",
    "ACCENT_ALT_HOVER": "#c9bbff",
    "ACCENT_ALT_SOFT": "#292347",
    "ACCENT_ALT_FG": "#120b2a",
    "SEEK_PROGRESS": "#6ea8ff",
    "ERROR_TEXT": "#fb7b8f",
    "ERROR_SOFT": "#3a1c29",
    "SUCCESS_TEXT": "#5fd6bc",
    "STAR": "#f3c455",
    "STAR_HOVER": "#f7d372",
    "ODD_ROW": "#121822",
    "EVEN_ROW": "#121822",
    "HEADER": "#121822",
    "SELECTED": "#223a62",
}

LIGHT_PALETTE = {
    "BG": "#f2f5fa",
    "SURFACE": "#ffffff",
    "SURFACE_2": "#f6f8fc",
    "SURFACE_3": "#e9eef6",
    "BORDER": "#d7e0ec",
    "TEXT": "#111827",
    "TEXT_MUTED": "#5a677b",
    "TEXT_DIM": "#8591a5",
    "ACCENT": "#2563eb",
    "ACCENT_HOVER": "#1d4ed8",
    "ACCENT_SOFT": "#e4edff",
    "ACCENT_SOFT_HOVER": "#d3e2ff",
    "ACCENT_FG": "#f8fbff",
    "ACCENT_ALT": "#7c3aed",
    "ACCENT_ALT_HOVER": "#6d28d9",
    "ACCENT_ALT_SOFT": "#f0e9ff",
    "ACCENT_ALT_FG": "#faf7ff",
    "SEEK_PROGRESS": "#2563eb",
    "ERROR_TEXT": "#c81e4a",
    "ERROR_SOFT": "#ffe7eb",
    "SUCCESS_TEXT": "#0f766e",
    "STAR": "#d98a0b",
    "STAR_HOVER": "#b45309",
    "ODD_ROW": "#ffffff",
    "EVEN_ROW": "#ffffff",
    "HEADER": "#ffffff",
    "SELECTED": "#dbe7ff",
}

THEME_MODES = ("dark", "light", "system")

_CURRENT_MODE = "dark"
_CURRENT_RESOLVED = "dark"


def _sync_globals(palette: dict[str, str]) -> None:
    globals().update(palette)
    # Legacy aliases kept so existing call sites keep working.
    globals()["IDLE_FG"] = palette["SURFACE_3"]
    globals()["IDLE_HOVER"] = palette["BORDER"]
    globals()["DEFAULT_TEXT"] = palette["TEXT"]
    globals()["_ROW_ODD"] = palette["ODD_ROW"]
    globals()["_ROW_EVEN"] = palette["EVEN_ROW"]
    globals()["_SELECTED"] = palette["SELECTED"]
    globals()["_HEADING"] = palette["HEADER"]


# Module-level colour names stay available for the existing widgets.
_sync_globals(DARK_PALETTE)

# Static declarations (kept in sync with the active palette by _sync_globals)
# so editors, linters and readers can see every design token.
BG = DARK_PALETTE["BG"]
SURFACE = DARK_PALETTE["SURFACE"]
SURFACE_2 = DARK_PALETTE["SURFACE_2"]
SURFACE_3 = DARK_PALETTE["SURFACE_3"]
BORDER = DARK_PALETTE["BORDER"]
TEXT = DARK_PALETTE["TEXT"]
TEXT_MUTED = DARK_PALETTE["TEXT_MUTED"]
TEXT_DIM = DARK_PALETTE["TEXT_DIM"]
ACCENT = DARK_PALETTE["ACCENT"]
ACCENT_HOVER = DARK_PALETTE["ACCENT_HOVER"]
ACCENT_SOFT = DARK_PALETTE["ACCENT_SOFT"]
ACCENT_SOFT_HOVER = DARK_PALETTE["ACCENT_SOFT_HOVER"]
ACCENT_FG = DARK_PALETTE["ACCENT_FG"]
ACCENT_ALT = DARK_PALETTE["ACCENT_ALT"]
ACCENT_ALT_HOVER = DARK_PALETTE["ACCENT_ALT_HOVER"]
ACCENT_ALT_SOFT = DARK_PALETTE["ACCENT_ALT_SOFT"]
ACCENT_ALT_FG = DARK_PALETTE["ACCENT_ALT_FG"]
SEEK_PROGRESS = DARK_PALETTE["SEEK_PROGRESS"]
ERROR_TEXT = DARK_PALETTE["ERROR_TEXT"]
ERROR_SOFT = DARK_PALETTE["ERROR_SOFT"]
SUCCESS_TEXT = DARK_PALETTE["SUCCESS_TEXT"]
STAR = DARK_PALETTE["STAR"]
STAR_HOVER = DARK_PALETTE["STAR_HOVER"]
IDLE_FG = SURFACE_3
IDLE_HOVER = BORDER
DEFAULT_TEXT = TEXT
ODD_ROW = DARK_PALETTE["ODD_ROW"]
EVEN_ROW = DARK_PALETTE["EVEN_ROW"]
HEADER = DARK_PALETTE["HEADER"]
SELECTED = DARK_PALETTE["SELECTED"]
_ROW_ODD = ODD_ROW
_ROW_EVEN = EVEN_ROW
_SELECTED = SELECTED
_HEADING = HEADER

TREE_STYLE = "Aurora.Treeview"

_FONT_CANDIDATES = {
    "Windows": ("Segoe UI Variable Text", "Segoe UI"),
    "Darwin": ("SF Pro Text", "Helvetica Neue"),
    "Linux": ("Inter", "Noto Sans", "Roboto", "Cantarell", "Liberation Sans", "DejaVu Sans"),
}.get(platform.system(), ("DejaVu Sans",))

_FAMILY = _FONT_CANDIDATES[-1]
_FAMILY_RESOLVED = False


def family() -> str:
    """Pick the first modern UI font actually installed on this system."""
    global _FAMILY, _FAMILY_RESOLVED
    if _FAMILY_RESOLVED:
        return _FAMILY
    _FAMILY_RESOLVED = True
    try:
        from tkinter import font as tkfont

        available = {name.lower() for name in tkfont.families()}
        for candidate in _FONT_CANDIDATES:
            if candidate.lower() in available:
                _FAMILY = candidate
                break
    except Exception:  # noqa: BLE001 - fall back to the platform default
        pass
    return _FAMILY


_FONT_CACHE: dict[tuple[int, int, str], ctk.CTkFont] = {}


def font(size: int, weight: str = "normal") -> ctk.CTkFont:
    """Return a shared, platform-appropriate UI font.

    Creating a CTkFont is relatively expensive and lists ask for fonts on
    every repaint; cache one per (Tk root, size, weight) instead.
    """
    resolved_family = family()
    root_key = id(getattr(tk, "_default_root", None))
    key = (root_key, size, weight)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    for existing in tuple(_FONT_CACHE):
        if existing[0] != root_key:  # a new Tk root: old fonts are unusable
            _FONT_CACHE.pop(existing, None)
    cached = ctk.CTkFont(family=resolved_family, size=size, weight=weight)
    _FONT_CACHE[key] = cached
    return cached


def resolve_theme(mode: str) -> str:
    """Return the concrete ``"dark"``/``"light"`` for a user theme mode."""
    mode = (mode or "dark").lower()
    if mode == "system":
        try:
            import darkdetect

            detected = darkdetect.theme()
        except Exception:  # noqa: BLE001 - optional OS theme probe
            detected = None
        if detected == "Light":
            return "light"
        return "dark"
    return "light" if mode == "light" else "dark"


def current_mode() -> str:
    return _CURRENT_MODE


def current_resolved() -> str:
    return _CURRENT_RESOLVED


def apply_theme(mode: str = "dark", *, root: tk.Misc | None = None) -> str:
    """Switch to dark/light/system and optionally repaint an existing UI.

    Returns the resolved concrete mode (``"dark"`` or ``"light"``). When
    ``root`` is given, existing widgets are recoloured in place and canvases
    are repainted using the new palette.
    """
    global _CURRENT_MODE, _CURRENT_RESOLVED
    mode = (mode or "dark").lower()
    if mode not in THEME_MODES:
        mode = "dark"
    old_palette = dict(DARK_PALETTE if _CURRENT_RESOLVED == "dark" else LIGHT_PALETTE)
    resolved = resolve_theme(mode)
    new_palette = LIGHT_PALETTE if resolved == "light" else DARK_PALETTE
    _CURRENT_MODE = mode
    _CURRENT_RESOLVED = resolved
    _sync_globals(new_palette)

    # Keep CustomTkinter's own widgets/CTkImages in step with the palette.
    ctk.set_appearance_mode("Light" if resolved == "light" else "Dark")

    if root is not None:
        mapping = {
            old_palette[key]: new_palette[key]
            for key in old_palette
            if old_palette[key] != new_palette[key]
        }
        if mapping:
            retheme_widget_tree(root, mapping)
        try:
            apply_treeview_style(root)
        except tk.TclError:
            pass
    return resolved


# --- live re-theming helpers --------------------------------------------- #
def _map_color(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        return mapping.get(value) or mapping.get(value.lower(), value)
    if isinstance(value, tuple):
        return tuple(_map_color(item, mapping) for item in value)
    if isinstance(value, list):
        return [_map_color(item, mapping) for item in value]
    return value


# option name accepted by configure() -> internal attribute on the CTk widget
_CTK_COLOR_OPTIONS: dict[str, dict[str, str]] = {
    "CTkFrame": {"fg_color": "_fg_color", "border_color": "_border_color"},
    "CTkLabel": {
        "fg_color": "_fg_color",
        "text_color": "_text_color",
        "text_color_disabled": "_text_color_disabled",
    },
    "CTkButton": {
        "fg_color": "_fg_color",
        "hover_color": "_hover_color",
        "border_color": "_border_color",
        "text_color": "_text_color",
        "text_color_disabled": "_text_color_disabled",
    },
    "CTkEntry": {
        "fg_color": "_fg_color",
        "border_color": "_border_color",
        "text_color": "_text_color",
        "placeholder_text_color": "_placeholder_text_color",
    },
    "CTkCheckBox": {
        "fg_color": "_fg_color",
        "hover_color": "_hover_color",
        "border_color": "_border_color",
        "checkmark_color": "_checkmark_color",
        "text_color": "_text_color",
        "text_color_disabled": "_text_color_disabled",
    },
    "CTkSlider": {
        "fg_color": "_fg_color",
        "progress_color": "_progress_color",
        "button_color": "_button_color",
        "button_hover_color": "_button_hover_color",
        "border_color": "_border_color",
    },
    "CTkScrollbar": {
        "fg_color": "_fg_color",
        "button_color": "_button_color",
        "button_hover_color": "_button_hover_color",
    },
    "CTkTextbox": {
        "fg_color": "_fg_color",
        "border_color": "_border_color",
        "text_color": "_text_color",
        "scrollbar_button_color": "_scrollbar_button_color",
        "scrollbar_button_hover_color": "_scrollbar_button_hover_color",
    },
    "CTkSegmentedButton": {
        "fg_color": "_sb_fg_color",
        "selected_color": "_sb_selected_color",
        "selected_hover_color": "_sb_selected_hover_color",
        "unselected_color": "_sb_unselected_color",
        "unselected_hover_color": "_sb_unselected_hover_color",
        "text_color": "_sb_text_color",
        "text_color_disabled": "_sb_text_color_disabled",
    },
    "CTkOptionMenu": {
        "fg_color": "_fg_color",
        "button_color": "_button_color",
        "button_hover_color": "_button_hover_color",
        "text_color": "_text_color",
        "text_color_disabled": "_text_color_disabled",
    },
    "CTkSwitch": {
        "fg_color": "_fg_color",
        "progress_color": "_progress_color",
        "border_color": "_border_color",
        "button_color": "_button_color",
        "button_hover_color": "_button_hover_color",
        "text_color": "_text_color",
        "text_color_disabled": "_text_color_disabled",
    },
    "CTkToplevel": {"fg_color": "_fg_color"},
    "CTk": {"fg_color": "_fg_color"},
}

_RAW_TK_OPTIONS = (
    "bg", "background", "fg", "foreground",
    "highlightbackground", "highlightcolor",
    "activebackground", "activeforeground", "disabledforeground",
    "selectbackground", "selectforeground", "insertbackground",
    "inactiveselectbackground",
)

_CANVAS_COLOR_OPTIONS = ("fill", "outline", "activefill", "activeoutline")


def _ctk_options_for(widget: Any) -> dict[str, str] | None:
    for cls in type(widget).__mro__:
        options = _CTK_COLOR_OPTIONS.get(cls.__name__)
        if options is not None:
            return options
    return None


def _retheme_ctk(widget: Any, mapping: dict[str, str]) -> None:
    options = _ctk_options_for(widget)
    if options is not None:
        kwargs: dict[str, Any] = {}
        for option, attr in options.items():
            current = getattr(widget, attr, None)
            if current is None:
                continue
            mapped = _map_color(current, mapping)
            if mapped != current:
                kwargs[option] = mapped
        bg_current = getattr(widget, "_bg_color", None)
        if bg_current is not None:
            bg_mapped = _map_color(bg_current, mapping)
            if bg_mapped != bg_current:
                kwargs["bg_color"] = bg_mapped
        if kwargs:
            try:
                widget.configure(**kwargs)
            except (tk.TclError, ValueError, TypeError):
                pass

    # OptionMenu builds its dropdown menu once; its palette lives on that
    # separate Menu object rather than on the visible widget.
    if isinstance(widget, ctk.CTkOptionMenu):
        dropdown = getattr(widget, "_dropdown_menu", None)
        if dropdown is not None:
            drop_kwargs: dict[str, Any] = {}
            for option, attr in (
                ("fg_color", "_fg_color"),
                ("hover_color", "_hover_color"),
                ("text_color", "_text_color"),
            ):
                current = getattr(dropdown, attr, None)
                if current is None:
                    continue
                mapped = _map_color(current, mapping)
                if mapped != current:
                    drop_kwargs[option] = mapped
            if drop_kwargs:
                try:
                    dropdown.configure(**drop_kwargs)
                except (tk.TclError, ValueError, TypeError):
                    pass

    # CTkScrollableFrame's internal scrollbar/label/frame are normal children
    # in the Tk tree, but update the scrollbar explicitly for good measure.
    if isinstance(widget, ctk.CTkScrollableFrame):
        scrollbar = getattr(widget, "_scrollbar", None)
        if scrollbar is not None:
            _retheme_ctk(scrollbar, mapping)


def _retheme_raw(widget: Any, mapping: dict[str, str]) -> None:
    kwargs: dict[str, Any] = {}
    for option in _RAW_TK_OPTIONS:
        try:
            current = widget.cget(option)
        except (tk.TclError, ValueError, TypeError):
            continue
        mapped = _map_color(current, mapping)
        if mapped != current:
            kwargs[option] = mapped
    if not kwargs:
        return
    try:
        if isinstance(widget, ctk.CTkScrollableFrame):
            tk.Frame.configure(widget, **kwargs)
            canvas = getattr(widget, "_parent_canvas", None)
            if canvas is not None:
                tk.Canvas.configure(canvas, **kwargs)
        else:
            widget.configure(**kwargs)
    except (tk.TclError, ValueError, TypeError):
        pass


def _retheme_canvas(widget: tk.Canvas, mapping: dict[str, str]) -> None:
    try:
        items = widget.find_all()
    except tk.TclError:
        return
    for item in items:
        updates: dict[str, str] = {}
        for option in _CANVAS_COLOR_OPTIONS:
            try:
                current = widget.itemcget(item, option)
            except tk.TclError:
                continue
            mapped = _map_color(current, mapping)
            if mapped != current:
                updates[option] = mapped
        if updates:
            try:
                widget.itemconfigure(item, **updates)
            except tk.TclError:
                pass


def retheme_widget_tree(root: tk.Misc, mapping: dict[str, str]) -> None:
    """Recolour an existing widget tree by translating palette colours."""

    def walk(widget: Any) -> None:
        try:
            if isinstance(widget, ctk.CTkBaseClass):
                _retheme_ctk(widget, mapping)
            elif isinstance(widget, (ctk.CTk, ctk.CTkToplevel)):
                _retheme_ctk(widget, mapping)
                _retheme_raw(widget, mapping)
            else:
                _retheme_raw(widget, mapping)
            if isinstance(widget, tk.Canvas):
                _retheme_canvas(widget, mapping)
            for child in widget.winfo_children():
                walk(child)
        except tk.TclError:
            pass

    walk(root)


# --- shared style ---------------------------------------------------------- #
def apply_treeview_style(master) -> None:
    style = ttk.Style(master)
    style.theme_use("clam")
    style.configure(
        TREE_STYLE,
        background=_ROW_ODD,
        fieldbackground=_ROW_ODD,
        foreground=TEXT,
        borderwidth=0,
        rowheight=34,
        font=font(12),
    )
    style.map(
        TREE_STYLE,
        background=[("selected", _SELECTED)],
        foreground=[("selected", "#ffffff")],
    )
    style.configure(
        f"{TREE_STYLE}.Heading",
        background=_HEADING,
        foreground=TEXT_MUTED,
        relief="flat",
        font=font(10, "bold"),
        padding=(8, 7),
    )
    style.map(f"{TREE_STYLE}.Heading", background=[("active", SURFACE_2)])


def configure_row_tags(tree: ttk.Treeview) -> None:
    tree.tag_configure("odd", background=_ROW_ODD, foreground=TEXT)
    tree.tag_configure("even", background=_ROW_EVEN, foreground=TEXT)
    tree.tag_configure("playing", foreground=ACCENT)
    tree.tag_configure("favorite", foreground=STAR)
