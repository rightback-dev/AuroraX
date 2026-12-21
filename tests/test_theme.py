"""Theme palettes, mode resolution and live re-theming helpers."""
import re
import sys

import pytest

from aurorax.ui import theme


@pytest.fixture(autouse=True)
def restore_default_theme():
    yield
    theme.apply_theme("dark")


def test_palettes_share_tokens_and_use_hex_colours():
    assert theme.THEME_MODES == ("dark", "light", "system")
    assert set(theme.DARK_PALETTE) == set(theme.LIGHT_PALETTE)
    required = {
        "BG", "SURFACE", "SURFACE_2", "SURFACE_3", "BORDER", "TEXT",
        "TEXT_MUTED", "TEXT_DIM", "ACCENT", "ACCENT_HOVER", "ACCENT_SOFT",
        "ACCENT_SOFT_HOVER", "ACCENT_FG", "ACCENT_ALT", "ACCENT_ALT_HOVER",
        "ACCENT_ALT_SOFT", "ACCENT_ALT_FG", "SEEK_PROGRESS",
        "ERROR_TEXT", "ERROR_SOFT", "SUCCESS_TEXT", "STAR", "STAR_HOVER",
        "ODD_ROW", "EVEN_ROW", "HEADER", "SELECTED",
    }
    assert required <= set(theme.DARK_PALETTE)
    pattern = re.compile(r"^#[0-9a-f]{6}$")
    for palette in (theme.DARK_PALETTE, theme.LIGHT_PALETTE):
        for name, value in palette.items():
            assert pattern.match(value), (name, value)
    # The calm slate dark palette stays the default; light is a clean paper look.
    assert theme.DARK_PALETTE["BG"] == "#0b0e14"
    assert theme.LIGHT_PALETTE["BG"] == "#f2f5fa"
    # Solid accent buttons always have a dedicated foreground token.
    assert theme.DARK_PALETTE["ACCENT_FG"] != theme.DARK_PALETTE["ACCENT"]
    assert theme.LIGHT_PALETTE["ACCENT_FG"] != theme.LIGHT_PALETTE["ACCENT"]


def test_palette_values_map_unambiguously_between_themes():
    # Live re-theming translates old palette hex values to new ones. Two tokens
    # sharing a hex value in one palette must share the same target in the
    # other, otherwise one of them gets the wrong colour when switching back.
    for old, new in (
        (theme.DARK_PALETTE, theme.LIGHT_PALETTE),
        (theme.LIGHT_PALETTE, theme.DARK_PALETTE),
    ):
        mapping = {old[key]: new[key] for key in old if old[key] != new[key]}
        for key in old:
            if old[key] != new[key]:
                assert mapping[old[key]] == new[key], key


def test_apply_theme_updates_tokens_aliases_and_mode():
    assert theme.apply_theme("light") == "light"
    assert theme.current_mode() == "light"
    assert theme.current_resolved() == "light"
    light = theme.LIGHT_PALETTE
    assert theme.BG == light["BG"]
    assert theme.SURFACE == light["SURFACE"]
    assert theme.ACCENT == light["ACCENT"]
    # Legacy aliases must follow the active palette too.
    assert theme.IDLE_FG == light["SURFACE_3"]
    assert theme.IDLE_HOVER == light["BORDER"]
    assert theme.DEFAULT_TEXT == light["TEXT"]
    assert theme._ROW_ODD == light["ODD_ROW"]
    assert theme._ROW_EVEN == light["EVEN_ROW"]
    assert theme._SELECTED == light["SELECTED"]
    assert theme._HEADING == light["HEADER"]

    assert theme.apply_theme("dark") == "dark"
    assert theme.BG == theme.DARK_PALETTE["BG"]

    # Unknown values are safe and fall back to dark.
    assert theme.apply_theme("light") == "light"
    assert theme.apply_theme("neon") == "dark"
    assert theme.current_mode() == "dark"
    assert theme.current_resolved() == "dark"


def test_resolve_theme_modes_and_system(monkeypatch):
    assert theme.resolve_theme("dark") == "dark"
    assert theme.resolve_theme("light") == "light"
    assert theme.resolve_theme("") == "dark"
    assert theme.resolve_theme("something-else") == "dark"

    darkdetect = pytest.importorskip("darkdetect")
    monkeypatch.setattr(darkdetect, "theme", lambda: "Light")
    assert theme.resolve_theme("system") == "light"
    assert theme.apply_theme("system") == "light"
    assert theme.current_mode() == "system"
    assert theme.current_resolved() == "light"

    monkeypatch.setattr(darkdetect, "theme", lambda: "Dark")
    assert theme.resolve_theme("system") == "dark"

    monkeypatch.setattr(darkdetect, "theme", lambda: None)
    assert theme.resolve_theme("system") == "dark"

    def broken():
        raise RuntimeError("no theme daemon")

    monkeypatch.setattr(darkdetect, "theme", broken)
    assert theme.resolve_theme("system") == "dark"


def test_map_color_translates_strings_tuples_and_lists():
    mapping = {"#111111": "#222222", "#333333": "#444444"}
    assert theme._map_color("#111111", mapping) == "#222222"
    assert theme._map_color("#111111".upper(), mapping) == "#222222"
    assert theme._map_color(("#111111", "#333333"), mapping) == ("#222222", "#444444")
    assert theme._map_color(["#333333", "transparent"], mapping) == ["#444444", "transparent"]
    assert theme._map_color("transparent", mapping) == "transparent"
    assert theme._map_color(None, mapping) is None


def test_toolbar_kind_colours_resolve_against_active_theme():
    from aurorax.ui.widgets import _kind_colors

    theme.apply_theme("dark")
    dark_primary = _kind_colors("primary")
    assert dark_primary == (
        theme.DARK_PALETTE["ACCENT"], theme.DARK_PALETTE["ACCENT_HOVER"],
        theme.DARK_PALETTE["ACCENT_FG"],
    )
    assert _kind_colors("soft") == (
        theme.DARK_PALETTE["ACCENT_SOFT"], theme.DARK_PALETTE["ACCENT_SOFT_HOVER"],
        theme.DARK_PALETTE["ACCENT"],
    )
    theme.apply_theme("light")
    light_primary = _kind_colors("primary")
    assert light_primary == (
        theme.LIGHT_PALETTE["ACCENT"], theme.LIGHT_PALETTE["ACCENT_HOVER"],
        theme.LIGHT_PALETTE["ACCENT_FG"],
    )
    assert light_primary != dark_primary
    assert _kind_colors("ghost") == (
        "transparent", theme.LIGHT_PALETTE["SURFACE_3"], theme.LIGHT_PALETTE["TEXT_MUTED"],
    )


def test_retheme_widget_tree_covers_controls():
    if sys.platform.startswith("linux") and not __import__("os").environ.get("DISPLAY"):
        pytest.skip("needs a display; run via xvfb-run -a pytest")
    ctk = pytest.importorskip("customtkinter")
    tk = pytest.importorskip("tkinter")
    from tkinter import ttk

    theme.apply_theme("dark")
    root = ctk.CTk()
    try:
        frame = ctk.CTkFrame(root, fg_color=theme.SURFACE, border_color=theme.BORDER)
        label = ctk.CTkLabel(
            root, text="x", fg_color=theme.SURFACE_2, text_color=theme.TEXT,
            text_color_disabled=theme.TEXT_DIM,
        )
        button = ctk.CTkButton(
            root, text="x", fg_color=theme.SURFACE_3, hover_color=theme.BORDER,
            border_color=theme.BORDER, text_color=theme.TEXT,
            text_color_disabled=theme.TEXT_DIM,
        )
        entry = ctk.CTkEntry(
            root, fg_color=theme.SURFACE_2, border_color=theme.BORDER,
            text_color=theme.TEXT, placeholder_text_color=theme.TEXT_DIM,
        )
        check = ctk.CTkCheckBox(
            root, text="x", fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            border_color=theme.BORDER, checkmark_color=theme.BG,
            text_color=theme.TEXT, text_color_disabled=theme.TEXT_DIM,
        )
        slider = ctk.CTkSlider(
            root, fg_color=theme.SURFACE_3, progress_color=theme.ACCENT,
            button_color=theme.ACCENT, button_hover_color=theme.ACCENT_HOVER,
            border_color=theme.BORDER,
        )
        scrollbar = ctk.CTkScrollbar(
            root, fg_color=theme.SURFACE_2, button_color=theme.BORDER,
            button_hover_color=theme.ACCENT,
        )
        textbox = ctk.CTkTextbox(
            root, fg_color=theme.SURFACE_2, border_color=theme.BORDER,
            text_color=theme.TEXT, scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER,
        )
        segmented = ctk.CTkSegmentedButton(
            root, values=["a", "b"], fg_color=theme.SURFACE, selected_color=theme.ACCENT_SOFT,
            selected_hover_color=theme.ACCENT, unselected_color=theme.SURFACE_2,
            unselected_hover_color=theme.SURFACE_3, text_color=theme.TEXT,
            text_color_disabled=theme.TEXT_DIM,
        )
        option = ctk.CTkOptionMenu(
            root, values=["a", "b"], fg_color=theme.SURFACE_3,
            button_color=theme.BORDER, button_hover_color=theme.SURFACE_2,
            text_color=theme.TEXT, dropdown_fg_color=theme.SURFACE_2,
            dropdown_hover_color=theme.SURFACE_3, dropdown_text_color=theme.TEXT,
        )
        switch = ctk.CTkSwitch(
            root, text="x", fg_color=theme.SURFACE_3, progress_color=theme.ACCENT,
            border_color=theme.BORDER, button_color=theme.TEXT,
            button_hover_color=theme.TEXT, text_color=theme.TEXT,
        )
        scroll_frame = ctk.CTkScrollableFrame(
            root, fg_color=theme.SURFACE_2, scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER,
        )
        top = ctk.CTkToplevel(root, fg_color=theme.SURFACE)
        raw_frame = tk.Frame(root, bg=theme.SURFACE)
        raw_label = tk.Label(root, bg=theme.SURFACE, fg=theme.TEXT)
        canvas = tk.Canvas(root, bg=theme.ODD_ROW)
        rect = canvas.create_rectangle(
            0, 0, 10, 10, fill=theme.ODD_ROW, outline=theme.BORDER,
        )
        line = canvas.create_line(0, 0, 10, 10, fill=theme.BORDER)
        tree = ttk.Treeview(root)
        theme.apply_treeview_style(root)
        root.update_idletasks()

        assert theme.apply_theme("light", root=root) == "light"
        light = theme.LIGHT_PALETTE
        assert frame._fg_color == light["SURFACE"]
        assert frame._border_color == light["BORDER"]
        assert label._fg_color == light["SURFACE_2"]
        assert label._text_color == light["TEXT"]
        assert label._text_color_disabled == light["TEXT_DIM"]
        assert button._hover_color == light["BORDER"]
        assert entry._placeholder_text_color == light["TEXT_DIM"]
        assert check._checkmark_color == light["BG"]
        assert slider._progress_color == light["ACCENT"]
        assert scrollbar._button_color == light["BORDER"]
        assert textbox._fg_color == light["SURFACE_2"]
        assert segmented._sb_selected_color == light["ACCENT_SOFT"]
        assert segmented._sb_selected_hover_color == light["ACCENT"]
        assert segmented._sb_unselected_hover_color == light["SURFACE_3"]
        assert segmented._sb_text_color_disabled == light["TEXT_DIM"]
        assert option._button_color == light["BORDER"]
        assert option._dropdown_menu._fg_color == light["SURFACE_2"]
        assert option._dropdown_menu._hover_color == light["SURFACE_3"]
        assert option._dropdown_menu._text_color == light["TEXT"]
        assert switch._progress_color == light["ACCENT"]
        assert scroll_frame._scrollbar._button_color == light["SURFACE_3"]
        assert top._fg_color == light["SURFACE"]
        assert raw_frame.cget("bg") == light["SURFACE"]
        assert raw_label.cget("bg") == light["SURFACE"]
        assert raw_label.cget("fg") == light["TEXT"]
        assert canvas.cget("bg") == light["ODD_ROW"]
        assert canvas.itemcget(rect, "fill") == light["ODD_ROW"]
        assert canvas.itemcget(rect, "outline") == light["BORDER"]
        assert canvas.itemcget(line, "fill") == light["BORDER"]

        style = ttk.Style(root)
        assert style.lookup(theme.TREE_STYLE, "background") == light["ODD_ROW"]
        assert style.lookup(theme.TREE_STYLE, "foreground") == light["TEXT"]
        assert style.lookup(f"{theme.TREE_STYLE}.Heading", "background") == light["HEADER"]
        assert tree is not None

        assert theme.apply_theme("dark", root=root) == "dark"
        dark = theme.DARK_PALETTE
        assert frame._fg_color == dark["SURFACE"]
        assert canvas.itemcget(rect, "fill") == dark["ODD_ROW"]
        assert canvas.itemcget(line, "fill") == dark["BORDER"]
        assert style.lookup(theme.TREE_STYLE, "background") == dark["ODD_ROW"]
        assert option._dropdown_menu._fg_color == dark["SURFACE_2"]
        root.update_idletasks()
    finally:
        try:
            root.destroy()
        except Exception:  # noqa: BLE001 - cleanup after a failed assertion
            pass
        theme.apply_theme("dark")
