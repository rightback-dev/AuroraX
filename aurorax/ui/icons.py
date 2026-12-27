"""Load/draw button icons once. Skip, volume, star and utility glyphs are drawn in code."""
from __future__ import annotations

import functools
import logging
import math

import customtkinter as ctk
from PIL import Image, ImageChops, ImageDraw, ImageOps

from aurorax.config import resource_dir
from aurorax.ui import theme

log = logging.getLogger(__name__)


def _clamp_radius_for_rectangle(xy, radius):
    """Ensure rounded_rectangle won't invert y coordinates.

    Pillow 9.5+ modifies y0 += r+1 and y1 -= r+1 for corner drawing,
    which can make y0 > y1 when the rectangle is too short for the radius.
    This clamps radius to avoid that.
    """
    if isinstance(xy[0], (list, tuple)):
        (x0, y0), (x1, y1) = xy
    else:
        x0, y0, x1, y1 = xy
    height = y1 - y0
    if height <= 0:
        return 0
    # Safe radius: r+1 <= height/2, i.e. r <= height/2 - 1
    max_r = max(0, (height // 2) - 1)
    return min(radius, max_r)

_FILE_ICONS = ("play", "pause", "forward", "backward", "stop", "shuffle", "loop_off", "loop_all", "loop_one", "exit_fullscreen")
_BLACK = (0, 0, 0, 255)


def _blank(px: int = 256) -> Image.Image:
    return Image.new("RGBA", (px, px), (0, 0, 0, 0))


def _skip_icon(direction: str, px: int = 256) -> Image.Image:
    """A 'next' glyph (triangle + bar); 'prev' is its mirror image."""
    img = _blank(px)
    draw = ImageDraw.Draw(img)
    margin = px * 0.2
    draw.polygon([(margin, margin), (margin, px - margin), (px * 0.70, px / 2)], fill=_BLACK)
    radius = _clamp_radius_for_rectangle([px * 0.74, margin, px * 0.74 + px * 0.13, px - margin], px * 0.03)
    draw.rounded_rectangle(
        [px * 0.74, margin, px * 0.74 + px * 0.13, px - margin], radius=radius, fill=_BLACK
    )
    return img if direction == "next" else ImageOps.mirror(img)


def _volume_icon(muted: bool, px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    # speaker body
    d.polygon([(36, 100), (82, 100), (136, 54), (136, 202), (82, 156), (36, 156)], fill=_BLACK)
    d.rectangle([24, 100, 38, 156], fill=_BLACK)
    if muted:
        d.line([(158, 100), (226, 168)], fill=_BLACK, width=18)
        d.line([(226, 100), (158, 168)], fill=_BLACK, width=18)
    else:
        for radius in (38, 72):
            d.arc([136 - radius, 128 - radius, 136 + radius, 128 + radius],
                  start=-55, end=55, fill=_BLACK, width=16)
    return img


def _star_icon(filled: bool, px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    cx, cy, outer, inner = px / 2, px / 2, px * 0.44, px * 0.19
    points = []
    for i in range(10):
        angle = -math.pi / 2 + i * math.pi / 5
        r = outer if i % 2 == 0 else inner
        points.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    if filled:
        d.polygon(points, fill=_BLACK)
    else:
        d.line(points + [points[0]], fill=_BLACK, width=16, joint="curve")
    return img


def _expand_icon(px: int = 256) -> Image.Image:
    """Four corner brackets — an unambiguous 'fill the screen' glyph."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    m, length, width = px * 0.16, px * 0.27, 18
    for xs, ys, x_sign, y_sign in ((m, m, 1, 1), (px - m, m, -1, 1),
                                   (m, px - m, 1, -1), (px - m, px - m, -1, -1)):
        d.line([(xs + x_sign * length, ys), (xs, ys), (xs, ys + y_sign * length)],
               fill=_BLACK, width=width)
    return img


def _collapse_icon(px: int = 256) -> Image.Image:
    """Four arrows pointing inwards: leave full screen / shrink."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    c = px / 2
    outer, tip, barb, width = px * 0.37, px * 0.10, px * 0.17, 18
    for sx in (-1, 1):
        for sy in (-1, 1):
            ox, oy = c + sx * outer, c + sy * outer
            tx, ty = c + sx * tip, c + sy * tip
            d.line([(ox, oy), (tx, ty)], fill=_BLACK, width=width)
            d.line([(tx - sx * barb, ty), (tx, ty), (tx, ty - sy * barb)],
                   fill=_BLACK, width=width, joint="curve")
    return img


def _info_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([26, 26, 230, 230], outline=_BLACK, width=18)
    d.ellipse([115, 68, 141, 94], fill=_BLACK)
    radius = _clamp_radius_for_rectangle([115, 112, 141, 190], 13)
    d.rounded_rectangle([115, 112, 141, 190], radius=radius, fill=_BLACK)
    return img


def _error_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([26, 26, 230, 230], outline=_BLACK, width=18)
    d.line([(91, 91), (165, 165)], fill=_BLACK, width=20)
    d.line([(165, 91), (91, 165)], fill=_BLACK, width=20)
    return img


def _question_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([26, 26, 230, 230], outline=_BLACK, width=16)
    d.arc([86, 54, 170, 134], start=190, end=390, fill=_BLACK, width=18)
    d.line([(153, 112), (128, 146), (128, 154)], fill=_BLACK, width=18, joint="curve")
    d.ellipse([115, 172, 141, 198], fill=_BLACK)
    return img


def _playlist_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    for y in (74, 128, 182):
        d.ellipse([44, y - 13, 70, y + 13], fill=_BLACK)
        radius = _clamp_radius_for_rectangle([90, y - 9, 212, y + 9], 9)
        d.rounded_rectangle([90, y - 9, 212, y + 9], radius=radius, fill=_BLACK)
    return img


def _folder_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([34, 66, 124, 116], radius=_clamp_radius_for_rectangle([34, 66, 124, 116], 16), fill=_BLACK)
    d.rounded_rectangle([34, 84, 222, 204], radius=_clamp_radius_for_rectangle([34, 84, 222, 204], 18), fill=_BLACK)
    return img


def _tv_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([32, 50, 224, 178], radius=_clamp_radius_for_rectangle([32, 50, 224, 178], 22), outline=_BLACK, width=18)
    d.line([(128, 178), (128, 198)], fill=_BLACK, width=16)
    d.line([(92, 204), (164, 204)], fill=_BLACK, width=16)
    return img


def _youtube_icon(px: int = 256) -> Image.Image:
    """Rounded video badge with a play triangle — used by the YouTube tab."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([22, 58, 234, 198], radius=_clamp_radius_for_rectangle([22, 58, 234, 198], 38), outline=_BLACK, width=18)
    d.polygon([(108, 92), (108, 164), (174, 128)], fill=_BLACK)
    return img


def _recent_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([40, 40, 216, 216], outline=_BLACK, width=18)
    d.line([(128, 78), (128, 128), (168, 152)], fill=_BLACK, width=16, joint="curve")
    return img


def _radio_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([34, 98, 222, 210], radius=_clamp_radius_for_rectangle([34, 98, 222, 210], 20), outline=_BLACK, width=16)
    d.line([(100, 98), (164, 36)], fill=_BLACK, width=14)
    d.ellipse([64, 124, 128, 188], outline=_BLACK, width=14)
    for y in (134, 154, 174):
        d.line([(152, y), (198, y)], fill=_BLACK, width=12)
    return img


def _add_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.line([(128, 50), (128, 206)], fill=_BLACK, width=24)
    d.line([(50, 128), (206, 128)], fill=_BLACK, width=24)
    return img


def _arrow_icon(direction: str, px: int = 256) -> Image.Image:
    """A simple directional arrow for playlist navigation and move buttons."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    if direction == "down":
        d.line([(128, 46), (128, 190)], fill=_BLACK, width=22)
        d.line([(68, 130), (128, 190), (188, 130)], fill=_BLACK, width=22, joint="curve")
    elif direction == "left":
        d.line([(210, 128), (66, 128)], fill=_BLACK, width=22)
        d.line([(126, 68), (66, 128), (126, 188)], fill=_BLACK, width=22, joint="curve")
    else:
        d.line([(128, 210), (128, 66)], fill=_BLACK, width=22)
        d.line([(68, 126), (128, 66), (188, 126)], fill=_BLACK, width=22, joint="curve")
    return img


def _save_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([34, 42, 222, 214], radius=_clamp_radius_for_rectangle([34, 42, 222, 214], 18), outline=_BLACK, width=16)
    d.rounded_rectangle([82, 58, 170, 116], radius=_clamp_radius_for_rectangle([82, 58, 170, 116], 8), outline=_BLACK, width=14)
    d.rounded_rectangle([68, 150, 188, 198], radius=_clamp_radius_for_rectangle([68, 150, 188, 198], 8), outline=_BLACK, width=14)
    return img


def _remove_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([42, 42, 214, 214], outline=_BLACK, width=16)
    d.line([(84, 128), (172, 128)], fill=_BLACK, width=18)
    return img


def _trash_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.line([(52, 78), (204, 78)], fill=_BLACK, width=18)
    d.rounded_rectangle([100, 42, 156, 78], radius=_clamp_radius_for_rectangle([100, 42, 156, 78], 8), outline=_BLACK, width=14)
    d.line([(76, 78), (92, 212), (164, 212), (180, 78)], fill=_BLACK, width=16, joint="curve")
    d.line([(112, 106), (116, 182)], fill=_BLACK, width=12)
    d.line([(144, 106), (140, 182)], fill=_BLACK, width=12)
    return img


def _refresh_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.arc([44, 44, 212, 212], start=40, end=328, fill=_BLACK, width=18)
    d.polygon([(196, 44), (218, 98), (164, 86)], fill=_BLACK)
    return img


def _search_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([38, 38, 166, 166], outline=_BLACK, width=18)
    d.line([(148, 148), (214, 214)], fill=_BLACK, width=22)
    return img


def _headset_icon(px: int = 256) -> Image.Image:
    """Headphones — switch playback to audio-only (hide the video picture)."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.arc([48, 30, 208, 190], start=180, end=360, fill=_BLACK, width=22)
    d.rounded_rectangle([34, 104, 86, 196], radius=_clamp_radius_for_rectangle([34, 104, 86, 196], 24), fill=_BLACK)
    d.rounded_rectangle([170, 104, 222, 196], radius=_clamp_radius_for_rectangle([170, 104, 222, 196], 24), fill=_BLACK)
    clear = (0, 0, 0, 0)
    d.rounded_rectangle([52, 126, 70, 174], radius=_clamp_radius_for_rectangle([52, 126, 70, 174], 9), fill=clear)
    d.rounded_rectangle([186, 126, 204, 174], radius=_clamp_radius_for_rectangle([186, 126, 204, 174], 9), fill=clear)
    return img


def _video_icon(px: int = 256) -> Image.Image:
    """Video camera with a play mark — return from audio-only to video."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([26, 64, 170, 192], radius=_clamp_radius_for_rectangle([26, 64, 170, 192], 26), outline=_BLACK, width=18)
    d.polygon([(176, 110), (232, 78), (232, 178), (176, 146)], fill=_BLACK)
    d.polygon([(76, 98), (76, 158), (130, 128)], fill=_BLACK)
    return img


def _music_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.ellipse([48, 162, 126, 228], fill=_BLACK)
    d.ellipse([156, 142, 234, 208], fill=_BLACK)
    d.line([(116, 192), (116, 54), (224, 34)], fill=_BLACK, width=18, joint="curve")
    d.line([(224, 34), (224, 172)], fill=_BLACK, width=18)
    d.line([(116, 86), (224, 66)], fill=_BLACK, width=18)
    return img


def _download_icon(px: int = 256) -> Image.Image:
    """Down arrow into a tray — download the selected item(s)."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.line([(50, 148), (50, 198), (206, 198), (206, 148)], fill=_BLACK, width=16, joint="curve")
    d.line([(128, 46), (128, 160)], fill=_BLACK, width=18)
    d.line([(86, 118), (128, 160), (170, 118)], fill=_BLACK, width=18, joint="curve")
    return img


def _bookmark_icon(px: int = 256) -> Image.Image:
    """Bookmark outline — save the selected item(s) to Watch Later."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    points = [(66, 38), (190, 38), (190, 222), (128, 178), (66, 222), (66, 38)]
    d.line(points, fill=_BLACK, width=18, joint="curve")
    return img


def _copy_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([74, 42, 190, 164], radius=_clamp_radius_for_rectangle([74, 42, 190, 164], 18), outline=_BLACK, width=17)
    d.rounded_rectangle([54, 84, 176, 208], radius=_clamp_radius_for_rectangle([54, 84, 176, 208], 18), outline=_BLACK, width=17)
    return img


def _select_all_icon(px: int = 256) -> Image.Image:
    """Checkbox with a tick — select every row in the current list."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([42, 42, 214, 214], radius=_clamp_radius_for_rectangle([42, 42, 214, 214], 32), outline=_BLACK, width=18)
    d.line([(82, 130), (116, 164), (178, 94)], fill=_BLACK, width=24, joint="curve")
    return img


def _keyboard_icon(px: int = 256) -> Image.Image:
    img = _blank(px)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([22, 64, 234, 192], radius=_clamp_radius_for_rectangle([22, 64, 234, 192], 24), outline=_BLACK, width=16)
    for y in (104, 134):
        for x in range(64, 200, 34):
            d.rounded_rectangle([x - 8, y - 7, x + 8, y + 7], radius=_clamp_radius_for_rectangle([x - 8, y - 7, x + 8, y + 7], 5), fill=_BLACK)
    d.rounded_rectangle([84, 158, 172, 171], radius=_clamp_radius_for_rectangle([84, 158, 172, 171], 6), fill=_BLACK)
    return img


def _moon_icon(px: int = 256) -> Image.Image:
    outer = Image.new("L", (px, px), 0)
    ImageDraw.Draw(outer).ellipse([42, 42, 214, 214], fill=255)
    inner = Image.new("L", (px, px), 0)
    ImageDraw.Draw(inner).ellipse([96, 28, 236, 168], fill=255)
    img = _blank(px)
    img.putalpha(ImageChops.subtract(outer, inner))
    return img


def _settings_icon(px: int = 256) -> Image.Image:
    """Three horizontal sliders — the familiar settings/preferences glyph."""
    img = _blank(px)
    d = ImageDraw.Draw(img)
    clear = (0, 0, 0, 0)
    for y, knob_x in ((68, 166), (128, 94), (188, 152)):
        d.rounded_rectangle([34, y - 11, 222, y + 11], radius=_clamp_radius_for_rectangle([34, y - 11, 222, y + 11], 11), fill=_BLACK)
        gap = 34
        d.ellipse([knob_x - gap, y - gap, knob_x + gap, y + gap], fill=clear)
        r = 23
        d.ellipse([knob_x - r, y - r, knob_x + r, y + r], fill=_BLACK)
    return img


_GLYPHS = {
    "expand": _expand_icon,
    "collapse": _collapse_icon,
    "info": _info_icon,
    "error": _error_icon,
    "question": _question_icon,
    "playlist": _playlist_icon,
    "folder": _folder_icon,
    "copy": _copy_icon,
    "link": _copy_icon,
    "select_all": _select_all_icon,
    "keyboard": _keyboard_icon,
    "moon": _moon_icon,
    "settings": _settings_icon,
    "tv": _tv_icon,
    "youtube": _youtube_icon,
    "recent": _recent_icon,
    "radio": _radio_icon,
    "star": lambda: _star_icon(False),
    "add": _add_icon,
    "up": lambda: _arrow_icon("up"),
    "down": lambda: _arrow_icon("down"),
    "back": lambda: _arrow_icon("left"),
    "import": _playlist_icon,
    "save": _save_icon,
    "remove": _remove_icon,
    "trash": _trash_icon,
    "refresh": _refresh_icon,
    "search": _search_icon,
    "music": _music_icon,
    "headset": _headset_icon,
    "video": _video_icon,
    "download": _download_icon,
    "bookmark": _bookmark_icon,
}


try:
    _GLYPH_LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow < 9.1
    _GLYPH_LANCZOS = Image.LANCZOS

_GLYPH_WORK_PX = 128  # generated at 256px historically; display sizes are <= 48px


@functools.lru_cache(maxsize=64)
def _glyph(name: str) -> Image.Image:
    fn = _GLYPHS.get(name)
    img = fn() if fn is not None else _blank(256)
    largest = max(img.size)
    if largest > _GLYPH_WORK_PX:
        scale = _GLYPH_WORK_PX / largest
        img = img.resize(
            (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
            _GLYPH_LANCZOS,
        )
    return img


def _tint(img: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    """Keep the icon's shape (alpha) but paint it a single colour."""
    solid = Image.new("RGBA", img.size, rgb + (255,))
    solid.putalpha(img.getchannel("A"))
    return solid


def _target_size(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Scale once, cheaply, to the pixels we actually display.

    Some bundled PNGs used to be 4096x4096; converting/tinting those huge
    bitmaps at every launch cost seconds and hundreds of MB of RAM on slow
    machines. Everything here is drawn at 22-48 px, so shrink first.
    """
    try:
        resample = Image.Resampling.LANCZOS
    except AttributeError:  # Pillow < 9.1
        resample = Image.LANCZOS
    if img.size == size:
        return img
    return img.resize(size, resample)


def _make(img: Image.Image, size: tuple[int, int]) -> ctk.CTkImage:
    # The icons are black glyphs; the app is dark, so give dark mode a light version.
    img = _target_size(img, size)
    return ctk.CTkImage(light_image=img, dark_image=_tint(img, (235, 235, 235)), size=size)


def _make_colored(img: Image.Image, size: tuple[int, int], rgb: tuple[int, int, int]) -> ctk.CTkImage:
    img = _target_size(img, size)
    colored = _tint(img, rgb)
    return ctk.CTkImage(light_image=colored, dark_image=colored, size=size)


def _rgb(hex_color: str) -> tuple[int, int, int]:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return (238, 242, 249)
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def tinted_icon(name: str, color: str, size: tuple[int, int] = (20, 20)) -> ctk.CTkImage:
    """A colored copy of a built-in glyph (used by dialogs and badges)."""
    return _make_colored(_target_size(_glyph(name), size), size, _rgb(color))


def load_icons(size: tuple[int, int] = (24, 24)) -> dict[str, ctk.CTkImage]:
    folder = resource_dir() / "icons"
    icons: dict[str, ctk.CTkImage] = {}
    for name in _FILE_ICONS:
        try:
            with Image.open(folder / f"{name}.png") as raw:
                icons[name] = _make(raw.convert("RGBA"), size)
        except OSError:
            log.exception("missing icon %s", name)
            icons[name] = _make(_blank(16), size)
    icons["prev"] = _make(_skip_icon("prev"), size)
    icons["next"] = _make(_skip_icon("next"), size)
    for name in ("play", "pause"):
        try:
            with Image.open(folder / f"{name}.png") as raw:
                icons[f"{name}_dark"] = _make_colored(raw.convert("RGBA"), size, _rgb(theme.BG))
        except OSError:
            icons[f"{name}_dark"] = icons[name]
    icons["volume_on"] = _make(_volume_icon(False), size)
    icons["volume_off"] = _make(_volume_icon(True), size)
    icons["star"] = _make_colored(_star_icon(True), size, _rgb(theme.STAR))
    icons["star_active"] = _make_colored(_star_icon(True), size, _rgb(theme.BG))
    icons["star_outline"] = _make_colored(_star_icon(False), size, _rgb(theme.TEXT_MUTED))
    icons["moon"] = _make(_moon_icon(), size)
    icons["expand"] = _make(_expand_icon(), size)
    icons["collapse"] = icons.get("exit_fullscreen") or _make(_collapse_icon(), size)
    icons["copy"] = _make(_copy_icon(), size)
    icons["folder"] = _make(_folder_icon(), size)
    icons["keyboard"] = _make(_keyboard_icon(), size)
    icons["settings"] = _make(_settings_icon(), size)
    icons["link"] = _make(_copy_icon(), size)
    for name in ("playlist", "tv", "youtube", "recent", "radio", "star", "add", "up", "down",
                 "back", "import", "save", "remove", "trash", "refresh", "search", "music",
                 "headset", "video", "download", "bookmark", "select_all"):
        icons[name] = _make(_glyph(name), size)
    return icons


_ICONS_BY_ROOT: dict[int, dict[str, ctk.CTkImage]] = {}


def get_icons(size: tuple[int, int] = (24, 24)) -> dict[str, ctk.CTkImage]:
    """Shared icon set per Tk root (avoids rebuilding and keeps refs alive)."""
    import tkinter as tk

    root_key = id(getattr(tk, "_default_root", None))
    cached = _ICONS_BY_ROOT.get(root_key)
    if cached is None:
        for existing in tuple(_ICONS_BY_ROOT):
            if existing != root_key:
                _ICONS_BY_ROOT.pop(existing, None)
        cached = load_icons(size)
        _ICONS_BY_ROOT[root_key] = cached
    return cached
