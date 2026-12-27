"""The picture area: mpv draws video on ``surface``; for audio we show an animated GIF."""
from __future__ import annotations

import logging
import math
import tkinter as tk
from pathlib import Path

import customtkinter as ctk
from PIL import Image, ImageSequence, ImageTk

try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow 9.0
    _LANCZOS = Image.LANCZOS

from aurorax.config import resource_dir
from aurorax.services.controller import PlayerController
from aurorax.ui import theme
from aurorax.ui.window_shape import apply_rounded_shape

log = logging.getLogger(__name__)


ART_SIZE_NORMAL = 120
ART_SIZE_MINI = 90


def art_size_for_stage(width: int = 0, height: int = 0, *,
                       fullscreen: bool = False, mini: bool = False) -> int:
    """Fixed display size for the no-cover placeholder and animated music GIF.

    Real cover artwork is fitted inside the player stage instead (see
    ``cover_size_for_stage``); the placeholder and GIF intentionally stay small
    and constant like earlier versions — 120 px in a normal/fullscreen window
    and 90 px in mini mode.
    """
    return ART_SIZE_MINI if mini else ART_SIZE_NORMAL


def cover_size_for_stage(width: int, height: int, *, fullscreen: bool = False,
                         mini: bool = False) -> tuple[int, int]:
    """Canvas size for cover artwork fitted inside the stage."""
    try:
        width, height = int(width), int(height)
    except (TypeError, ValueError):
        width = height = 0
    if width > 1 and height > 1:
        return width, height
    if mini:
        return 340, 230
    if fullscreen:
        return 1280, 720
    return 520, 448


class GifAnimation:
    """Loads every frame on first use and animates a label with each frame's delay."""

    def __init__(self, path: Path, label: tk.Misc, max_size: int = 160) -> None:
        self._path = path
        self._label = label
        self._max_size = max_size
        # Plain PhotoImages (one copy per frame) instead of CTkImage wrappers,
        # which keep both the PIL image and the Tk photo alive.
        self._frames: list[ImageTk.PhotoImage] = []
        self._delays: list[int] = []
        self._index = 0
        self._after_id: str | None = None
        self._loaded = False

    @property
    def available(self) -> bool:
        return self._path.is_file()

    def set_max_size(self, max_size: int) -> None:
        """Change the frame cap; decoded frames reload at the new scale."""
        max_size = max(16, int(max_size))
        if max_size == self._max_size:
            return
        self._max_size = max_size
        if self._loaded:
            was_running = self._after_id is not None
            self.unload()
            # Reload even while paused so the visible frame rescales too.
            self.ensure_loaded()
            if was_running:
                self.start()

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            with Image.open(self._path) as gif:
                for frame in ImageSequence.Iterator(gif):
                    rgba = frame.convert("RGBA")
                    scale = min(self._max_size / rgba.width, self._max_size / rgba.height)
                    size = (max(1, int(rgba.width * scale)), max(1, int(rgba.height * scale)))
                    display = rgba.resize(size, _LANCZOS)
                    self._frames.append(ImageTk.PhotoImage(display))
                    self._delays.append(max(20, int(frame.info.get("duration", 60))))
        except OSError:
            log.exception("could not load %s", self._path)
            self._frames, self._delays = [], []
            return
        if self._frames:
            try:
                self._label.configure(image=self._frames[0])
            except tk.TclError:
                pass

    def start(self) -> None:
        self.ensure_loaded()
        if self._after_id is None and self._frames:
            self._step()

    def stop(self) -> None:
        if self._after_id is not None:
            try:
                self._label.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def unload(self) -> None:
        """Free every decoded frame (they are reloaded on the next audio item)."""
        self.stop()
        self._frames.clear()
        self._delays.clear()
        self._index = 0
        self._loaded = False
        try:
            self._label.configure(image="")
        except tk.TclError:
            pass

    def _step(self) -> None:
        try:
            self._label.configure(image=self._frames[self._index])
        except tk.TclError:
            self._after_id = None
            return
        delay = self._delays[self._index]
        self._index = (self._index + 1) % len(self._frames)
        self._after_id = self._label.after(delay, self._step)


class VideoView(ctk.CTkFrame):
    _clip_ready = False
    _clip_after: str | None = None
    _clip_signature: tuple | None = None
    _clip_shape_supported: bool | None = None

    def __init__(self, master) -> None:
        super().__init__(master, fg_color="black")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        # A plain Frame (not a CTk widget) gives mpv a simple native window to draw into.
        self.surface = tk.Frame(self, bg="black", highlightthickness=0, bd=0)
        # Relative placement follows VideoView's actual size immediately on
        # fullscreen/restore Configure events; grid could retain a stale cell.
        self.surface.place(x=0, y=0, relwidth=1, relheight=1)
        self._clip_ready = True
        self._clip_after = None
        self._clip_signature = None
        self._clip_shape_supported = None
        self._art_label = tk.Label(self, bg="black", bd=0, highlightthickness=0)
        self._art = GifAnimation(resource_dir() / "gif" / "music.gif", self._art_label)
        self._art_max_size = self._art._max_size
        self._art_visible = False
        self._logo_label = tk.Label(self, image="", bg="black", bd=0)
        self._logo_image = None
        self._logo_fill = False
        self._idle_frame = tk.Frame(self.surface, bg="black", bd=0, highlightthickness=0)
        self._idle_mark = tk.Label(
            self._idle_frame, text="\u25b6", bg="black", fg=theme.ACCENT,
            font=(theme.family(), 26, "bold"),
        )
        self._idle_mark.pack(pady=(0, 10))
        self._idle_title = tk.Label(
            self._idle_frame, text="Nothing playing", bg="black", fg=theme.TEXT,
            font=(theme.family(), 14, "bold"),
        )
        self._idle_title.pack()
        self._idle_text = tk.Label(
            self._idle_frame,
            text="Pick a playlist, folder or live channel to begin",
            bg="black", fg=theme.TEXT_MUTED, font=(theme.family(), 10),
        )
        self._idle_text.pack(pady=(6, 0))
        self._idle_visible = False
        self._fullscreen = False
        self._overlay_visible = False
        self._overlay_after: str | None = None
        self._fs_tick_id: str | None = None
        self._overlay_hide_ms = 2600
        self._fade_after: str | None = None
        self._fade_level = 1.0
        # Full-screen controls sit on top of video, so keep them slightly
        # translucent (like a streaming player) while the fade still works.
        self._overlay_base_alpha = 0.90
        self._overlay_radius = 16
        self._pointer_pos: tuple[int, int] | None = None
        self._controller: PlayerController | None = None
        self._icons: dict = {}
        self._history = None
        self._on_favorite_changed = None
        self._logos = None
        self._overlay: ctk.CTkFrame | None = None
        self._overlay_window: ctk.CTkToplevel | None = None
        self._fs_bar = None
        self._settings = None
        self.on_context_menu = None
        self.surface.bind("<Motion>", self._on_mouse_motion, add="+")
        self.bind("<Motion>", self._on_mouse_motion, add="+")
        self.bind("<Configure>", self._position_overlay, add="+")
        self.bind("<Configure>", self._on_view_configure, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        for widget in (
            self, self.surface, self._art_label, self._logo_label,
            self._idle_frame, self._idle_mark, self._idle_title, self._idle_text,
        ):
            widget.bind("<Button-3>", self._on_context_click, add="+")
        self._schedule_surface_clip()

    def _on_context_click(self, event):
        callback = self.on_context_menu
        if callable(callback):
            try:
                callback(int(event.x_root), int(event.y_root))
            except Exception:  # noqa: BLE001 - context menu must never break playback
                log.debug("video context menu failed", exc_info=True)
        return "break"

    def configure(self, require_redraw=False, **kwargs):
        corner_changed = "corner_radius" in kwargs or "border_width" in kwargs
        result = super().configure(require_redraw=require_redraw, **kwargs)
        if corner_changed and self._clip_ready:
            self._schedule_surface_clip()
        return result

    def _on_view_configure(self, _event=None) -> None:
        self._schedule_surface_clip()

    def _schedule_surface_clip(self) -> None:
        if not self._clip_ready or self._clip_after is not None:
            return
        try:
            self._clip_after = self.after_idle(self._apply_surface_clip)
        except tk.TclError:
            self._clip_after = None

    @staticmethod
    def _fallback_inset(radius: int, border: int) -> int:
        # A square child inset by less than r*(1-1/sqrt(2)) would poke out of
        # the rounded card at the corners when window shaping is unavailable.
        gap = math.ceil(radius * (1.0 - 1.0 / math.sqrt(2.0)))
        return max(gap, border)

    def _place_surface(self, inset: int) -> None:
        inset = max(0, int(inset))
        self.surface.place(
            x=inset, y=inset, relwidth=1, relheight=1,
            width=-2 * inset, height=-2 * inset,
        )

    def _apply_surface_clip(self) -> None:
        self._clip_after = None
        if not self._clip_ready:
            return
        try:
            radius = max(0, int(self.cget("corner_radius") or 0))
            border = max(0, int(self.cget("border_width") or 0))
        except (tk.TclError, TypeError, ValueError):
            return
        if radius <= 0:
            # Fullscreen and mini mode use the whole rectangle.
            self._place_surface(0)
            try:
                self.surface.update_idletasks()
                width, height = self.surface.winfo_width(), self.surface.winfo_height()
            except tk.TclError:
                return
            key = ("full", width, height)
            if key != self._clip_signature:
                self._clip_signature = key
                apply_rounded_shape(self.surface, 0, include_parent=False)
            return
        shaped = self._clip_shape_supported is not False
        inset = border if shaped else self._fallback_inset(radius, border)
        self._place_surface(inset)
        try:
            self.surface.update_idletasks()
            width, height = self.surface.winfo_width(), self.surface.winfo_height()
        except tk.TclError:
            return
        if width <= 2 or height <= 2:
            return
        clip_radius = max(0, radius - inset)
        key = (width, height, clip_radius, inset, shaped)
        if key == self._clip_signature:
            return
        if shaped:
            applied = apply_rounded_shape(
                self.surface, clip_radius, include_parent=False,
            )
            if applied:
                self._clip_shape_supported = True
                self._clip_signature = key
                return
            # Platforms without window shaping (or a failed clip): fall back
            # to a safe inset so square video corners cannot poke outside the
            # rounded card.
            self._clip_shape_supported = False
            inset = self._fallback_inset(radius, border)
            self._place_surface(inset)
            try:
                self.surface.update_idletasks()
                width, height = self.surface.winfo_width(), self.surface.winfo_height()
            except tk.TclError:
                return
            self._clip_signature = (
                width, height, max(0, radius - inset), inset, False,
            )
            return
        self._clip_signature = key

    def window_id(self) -> int:
        self.update_idletasks()
        return self.surface.winfo_id()

    def set_art_max_size(self, max_size: int) -> None:
        """Scale the animated audio artwork for the current player size."""
        max_size = max(16, int(max_size))
        if max_size == self._art_max_size:
            return
        self._art_max_size = max_size
        self._art.set_max_size(max_size)
        if self._art_visible:
            self._art.ensure_loaded()
            try:
                self._art_label.place(
                    in_=self.surface, relx=0.5, rely=0.5, anchor="center",
                )
                self._art_label.lift()
            except tk.TclError:
                pass

    def show_art(self, visible: bool) -> None:
        if visible == self._art_visible or not self._art.available:
            return
        self._art_visible = visible
        if visible:
            self._art.ensure_loaded()
            self._art_label.place(in_=self.surface, relx=0.5, rely=0.5, anchor="center")
            self._art_label.lift()
        else:
            self._art_label.place_forget()
            self._art.unload()

    def show_logo(self, image, *, fill: bool = False) -> None:
        """Show a channel logo or cover artwork in the picture area.

        ``fill=True`` stretches the widget over the whole stage so a
        stage-sized cover canvas (artwork plus its black letterbox/pillarbox
        bars) fills the player; the default centres small square
        logos/placeholders in the stage.
        """
        if image is None:
            self._logo_image = None
            self._logo_fill = False
            self._logo_label.place_forget()
            return
        self._logo_image = image
        self._logo_fill = bool(fill)
        if fill:
            try:
                self._logo_label.configure(image=image, bg=theme.BG)
            except tk.TclError:
                self._logo_label.configure(image=image)
            self._logo_label.place(in_=self, x=0, y=0, relwidth=1, relheight=1)
        else:
            self._logo_label.configure(image=image, bg="black")
            self._logo_label.place(
                in_=self.surface, relx=0.5, rely=0.5, anchor="center",
            )
        self._logo_label.lift()

    def show_idle(self, visible: bool, title: str | None = None) -> None:
        """Show a calm placeholder over the black stage when nothing is playing."""
        visible = bool(visible)
        self._idle_visible = visible
        if not visible:
            try:
                self._idle_frame.place_forget()
            except tk.TclError:
                pass
            return
        if title:
            heading = title if len(title) <= 46 else title[:45].rstrip() + "\u2026"
            subtitle = "Stopped \u2014 press Play to continue"
        else:
            heading = "Nothing playing"
            subtitle = "Pick a playlist, folder or live channel to begin"
        try:
            # The stage stays black in both themes, so the placeholder always
            # uses fixed light-on-black colours rather than the theme's text
            # colour (which would become dark in Light mode).
            self._idle_mark.configure(fg="#6ea8ff")
            self._idle_title.configure(text=heading, fg="#eef3fa")
            self._idle_text.configure(text=subtitle, fg="#97a6bb")
            self._idle_frame.place(in_=self.surface, relx=0.5, rely=0.5, anchor="center")
            self._idle_frame.lift()
        except tk.TclError:
            pass

    def apply_settings(self, settings=None) -> None:
        """Re-read fullscreen overlay appearance/timing preferences."""
        if settings is not None:
            self._settings = settings
        if self._settings is not None:
            try:
                opacity = int(getattr(self._settings, "overlay_opacity", 90))
                timeout = int(getattr(self._settings, "overlay_timeout_ms", 2600))
            except (TypeError, ValueError):
                opacity, timeout = 90, 2600
            self._overlay_base_alpha = max(0.0, min(1.0, opacity / 100.0))
            self._overlay_hide_ms = max(200, timeout)
        if self._fullscreen and self._overlay_window is not None and self._overlay_visible:
            self._set_overlay_alpha(max(0.0, self._fade_level))
            self._bump_overlay_hide()

    def set_fullscreen_controls(self, active: bool, controller: PlayerController,
                                icons: dict, on_exit, settings=None,
                                history=None, on_favorite_changed=None,
                                logos=None) -> None:
        """Enable streaming-style controls that appear on pointer activity."""
        self._fullscreen = active
        self._controller = controller
        self._icons = icons
        if settings is not None:
            self._settings = settings
        self.apply_settings()
        self._history = history
        self._on_favorite_changed = on_favorite_changed
        if logos is not None:
            self._logos = logos
        if active:
            if self._overlay is None:
                self._build_fullscreen_controls(on_exit)
            self._pointer_pos = None
            self._show_overlay()
            self._schedule_fs_tick()
        else:
            self._cancel_overlay_hide()
            self._cancel_fade()
            if self._fs_tick_id is not None:
                try:
                    self.after_cancel(self._fs_tick_id)
                except tk.TclError:
                    pass
                self._fs_tick_id = None
            if self._overlay_window is not None:
                self._overlay_window.withdraw()
                self._release_overlay_focus()
                self._set_overlay_alpha(1.0)
            self._set_pointer_visible(True)
            self._overlay_visible = False

    def refresh_control_bar(self) -> None:
        """Refresh the full-screen overlay bar after favourites/state change."""
        bar = self._overlay
        if bar is not None:
            try:
                bar.refresh()
            except tk.TclError:
                pass

    def _release_overlay_focus(self, window=None) -> None:
        """Return keyboard focus to the main window after hiding the overlay.

        The full-screen controls live in a separate override-redirect toplevel
        which takes focus when clicked. Withdrawing/destroying it while it
        still owns X focus leaves keyboard events going nowhere, so shortcuts
        appear dead until a later click lands on the main window.
        """
        if window is None:
            window = self._overlay_window
        if window is None:
            return
        try:
            focused = self.focus_get()
            focused_window = focused.winfo_toplevel() if focused is not None else None
        except (tk.TclError, KeyError, AttributeError):
            return
        if focused_window is not window:
            return
        try:
            self.winfo_toplevel().focus_set()
        except tk.TclError:
            pass

    def _schedule_fs_tick(self) -> None:
        if self._fullscreen and self._fs_tick_id is None:
            self._fs_tick_id = self.after(200, self._fs_tick)

    def _fs_tick(self) -> None:
        self._fs_tick_id = None
        if not self._fullscreen:
            return
        self._poll_pointer()
        self._schedule_fs_tick()

    def _build_fullscreen_controls(self, on_exit) -> None:
        # Reuse the exact same transport bar as normal mode so the controls
        # look, behave and update identically; only the floating card and the
        # exit-fullscreen button differ.
        from aurorax.ui.controls import ControlBar

        overlay_window = ctk.CTkToplevel(self.winfo_toplevel())
        overlay_window.withdraw()
        overlay_window.overrideredirect(True)
        overlay_window.transient(self.winfo_toplevel())
        overlay_window.configure(fg_color=theme.SURFACE)
        overlay_window.grid_rowconfigure(0, weight=1)
        overlay_window.grid_columnconfigure(0, weight=1)
        try:
            overlay_window.attributes("-topmost", True)
            overlay_window.attributes("-alpha", self._overlay_base_alpha)
        except tk.TclError:
            pass
        self._overlay_window = overlay_window

        bar = ControlBar(
            overlay_window, self._controller, self._icons, self._settings,
            on_fullscreen=on_exit, overlay=True,
            dialog_parent=self.winfo_toplevel(), history=self._history,
            on_favorite_changed=self._on_favorite_changed, logos=self._logos,
        )
        bar.grid(row=0, column=0, sticky="nsew")
        self._overlay = bar
        self._fs_bar = bar

    def _show_overlay(self) -> None:
        if not self._fullscreen or self._overlay is None or self._overlay_window is None:
            return
        self._cancel_overlay_hide()
        self._cancel_fade()
        self._fade_level = 1.0
        self._overlay_visible = True
        self._position_overlay()
        try:
            self._overlay_window.deiconify()
            self._overlay_window.lift()
            self._set_overlay_alpha(1.0)
            self._overlay_window.update_idletasks()
        except tk.TclError:
            pass
        self._shape_overlay()
        self._set_pointer_visible(True)
        self._overlay_after = self.after(self._overlay_hide_ms, self._hide_overlay)

    def _hide_overlay(self) -> None:
        self._overlay_after = None
        if self._fullscreen and self._overlay_window is not None:
            self._cancel_fade()
            self._fade_level = 1.0
            self._fade_step()

    def _fade_step(self) -> None:
        if not self._fullscreen or self._overlay_window is None:
            return
        self._fade_level = max(0.0, self._fade_level - 0.14)
        self._set_overlay_alpha(self._fade_level)
        if self._fade_level <= 0:
            self._overlay_window.withdraw()
            self._release_overlay_focus()
            self._overlay_visible = False
            self._fade_after = None
            self._set_pointer_visible(False)
        else:
            self._fade_after = self.after(30, self._fade_step)

    def _set_pointer_visible(self, visible: bool) -> None:
        """Hide or restore the mouse cursor with the fullscreen controls."""
        cursor = "" if visible else "none"
        for widget in (self.winfo_toplevel(), self, self.surface):
            try:
                widget.configure(cursor=cursor)
            except tk.TclError:
                pass

    def _set_overlay_alpha(self, value: float) -> None:
        if self._overlay_window is None:
            return
        alpha = max(0.0, min(1.0, value * self._overlay_base_alpha))
        try:
            self._overlay_window.attributes("-alpha", alpha)
        except tk.TclError:
            pass

    def _cancel_fade(self) -> None:
        if self._fade_after is not None:
            try:
                self.after_cancel(self._fade_after)
            except tk.TclError:
                pass
            self._fade_after = None

    def _position_overlay(self, _event=None) -> None:
        if self._overlay_window is None or self._overlay is None:
            return
        if not self._overlay_visible:
            return
        try:
            self._overlay_window.update_idletasks()
            width = max(360, int(self.winfo_width() * 0.92))
            height = self._overlay_window.winfo_reqheight()
            x = self.winfo_rootx() + (self.winfo_width() - width) // 2
            y = self.winfo_rooty() + self.winfo_height() - height - 18
            self._overlay_window.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
            self._overlay_window.update_idletasks()
            self._shape_overlay()
        except tk.TclError:
            pass

    def _shape_overlay(self) -> None:
        if self._overlay_window is None or not self._overlay_visible:
            return
        apply_rounded_shape(self._overlay_window, self._overlay_radius)

    def _cancel_overlay_hide(self) -> None:
        if self._overlay_after is not None:
            try:
                self.after_cancel(self._overlay_after)
            except tk.TclError:
                pass
            self._overlay_after = None

    def _bump_overlay_hide(self) -> None:
        if not self._overlay_visible:
            return
        self._cancel_overlay_hide()
        self._overlay_after = self.after(self._overlay_hide_ms, self._hide_overlay)

    def _notify_pointer_activity(self) -> None:
        if not self._fullscreen:
            return
        if self._overlay_visible:
            self._bump_overlay_hide()
        else:
            self._show_overlay()

    def _on_mouse_motion(self, _event=None) -> None:
        self._notify_pointer_activity()

    def _pointer_inside(self, x: int, y: int) -> bool:
        try:
            left, top = self.winfo_rootx(), self.winfo_rooty()
            right, bottom = left + self.winfo_width(), top + self.winfo_height()
        except tk.TclError:
            return False
        return left <= x < right and top <= y < bottom

    def _pointer_over_overlay(self, x: int, y: int) -> bool:
        window = self._overlay_window
        if window is None or not self._overlay_visible:
            return False
        try:
            left, top = window.winfo_rootx(), window.winfo_rooty()
            w, h = window.winfo_width(), window.winfo_height()
        except tk.TclError:
            return False
        return left <= x < left + w and top <= y < top + h

    def _poll_pointer(self) -> None:
        """mpv draws into its own child window, so Tk <Motion> never arrives
        over the video. Polling the pointer is cheap and reliable."""
        try:
            x, y = self.winfo_pointerxy()
        except tk.TclError:
            return
        pos = (x, y)
        moved = pos != self._pointer_pos
        self._pointer_pos = pos
        if not self._pointer_inside(x, y):
            return
        if moved:
            self._notify_pointer_activity()
        elif self._pointer_over_overlay(x, y):
            self._bump_overlay_hide()

    def set_animating(self, animate: bool) -> None:
        if animate and self._art_visible:
            self._art.start()
        else:
            self._art.stop()

    def _on_destroy(self, _event=None) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        self._clip_ready = False
        self._art.stop()
        self._cancel_overlay_hide()
        self._cancel_fade()
        if self._clip_after is not None:
            try:
                self.after_cancel(self._clip_after)
            except tk.TclError:
                pass
            self._clip_after = None
        if self._fs_tick_id is not None:
            try:
                self.after_cancel(self._fs_tick_id)
            except tk.TclError:
                pass
            self._fs_tick_id = None
        window, self._overlay_window = self._overlay_window, None
        bar, self._overlay, self._fs_bar = self._overlay, None, None
        if bar is not None:
            shutdown = getattr(bar, "shutdown", None)
            if callable(shutdown):
                try:
                    shutdown()
                except tk.TclError:
                    pass
        if window is not None:
            self._release_overlay_focus(window)
            try:
                window.destroy()
            except tk.TclError:
                pass

    def destroy(self) -> None:
        self.shutdown()
        super().destroy()
