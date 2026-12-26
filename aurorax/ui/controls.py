"""The transport bar. Reads controller state and calls controller commands only."""
from __future__ import annotations

import logging
import tkinter as tk

import customtkinter as ctk

from aurorax.core.formatting import format_time
from aurorax.core.models import PlaybackStatus, RepeatMode
from aurorax.services.controller import PlayerController
from aurorax.storage.settings import Settings
from aurorax.ui import dialogs, theme
from aurorax.ui.widgets import ElidedLabel, Tooltip

log = logging.getLogger(__name__)

_TICK_MS = 200
_LOGO_UNSET = object()


def _clock(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class ControlBar(ctk.CTkFrame):
    def __init__(self, master, controller: PlayerController, icons: dict, settings: Settings,
                 on_fullscreen=None, *, overlay: bool = False, dialog_parent=None,
                 history=None, on_favorite_changed=None, logos=None,
                 show_now: bool = True) -> None:
        super().__init__(master, fg_color=theme.SURFACE, corner_radius=16 if overlay else 14)
        self._c = controller
        self._icons = icons
        self._settings = settings
        self._history = history
        self._on_favorite_changed = on_favorite_changed
        self._logos = logos
        self._overlay = overlay
        self._show_now = bool(show_now)
        # Dialogs opened from the full-screen overlay must still centre over
        # the main app window, not the small floating control bar.
        self._dialog_parent = dialog_parent or master
        self._dragging = False
        self._seekable: bool | None = None
        self._tick_id: str | None = None
        self._last_elapsed: str | None = None
        self._last_duration: str | None = None
        self._last_seek: float | None = None
        self._last_sleep_text: str | None = None
        self._last_volume_shown: int | None = None
        self._last_now_title: str | None = None
        self._last_now_meta: str | None = None
        self._last_now_meta_color: str | None = None
        self._last_logo_key: object = _LOGO_UNSET
        self._last_favorite_key: tuple[bool, bool] | None = None
        self._last_audio_only_key: tuple[bool, bool] | None = None
        self._title_tooltip: Tooltip | None = None
        self._compact_volume: bool | None = None
        self._compact_sleep: bool | None = None

        self.configure(border_width=1, border_color=theme.BORDER)

        if self._show_now:
            # Full-screen overlay: now playing left, timeline + transport centre,
            # output options right.
            self.grid_columnconfigure(0, weight=1, minsize=130)
            self.grid_columnconfigure(1, weight=1)
            self.grid_columnconfigure(2, weight=0)
        else:
            # Normal mode is a compact single row: transport, wide timeline,
            # output options. The now-playing title already lives in the header.
            self.grid_columnconfigure(0, weight=0)
            self.grid_columnconfigure(1, weight=1, minsize=140)
            self.grid_columnconfigure(2, weight=0)

        self.logo_label: tk.Label | None = None
        self.now_title: ElidedLabel | None = None
        self.now_meta: ElidedLabel | None = None
        self.btn_favorite: ctk.CTkButton | None = None

        if self._show_now:
            self._build_now_row()

        centre: ctk.CTkFrame | None = None
        if self._show_now:
            centre = ctk.CTkFrame(self, fg_color="transparent")
            centre.grid(row=0, column=1, sticky="ew", padx=(2, 6), pady=(8, 9))
            centre.grid_columnconfigure(0, weight=1)
        stage = centre if centre is not None else self

        timeline = ctk.CTkFrame(stage, fg_color="transparent")
        timeline.grid_columnconfigure(1, weight=1)

        self.elapsed_label = ctk.CTkLabel(
            timeline, text="00:00", width=42, anchor="e",
            font=theme.font(11), text_color=theme.TEXT_MUTED,
        )
        self.elapsed_label.grid(row=0, column=0, padx=(0, 8))

        self.seek_slider = ctk.CTkSlider(
            timeline, from_=0, to=1, number_of_steps=1000,
            progress_color=theme.SEEK_PROGRESS, fg_color=theme.SURFACE_3,
            button_color=theme.ACCENT, button_hover_color=theme.ACCENT_HOVER,
            corner_radius=6, command=self._on_seek_drag,
        )
        self.seek_slider.set(0)
        self.seek_slider.grid(row=0, column=1, sticky="ew")
        self.seek_slider.bind("<ButtonPress-1>", self._on_seek_press)
        self.seek_slider.bind("<ButtonRelease-1>", self._on_seek_release)

        self.duration_label = ctk.CTkLabel(
            timeline, text="00:00", width=42, anchor="w",
            font=theme.font(11), text_color=theme.TEXT_MUTED,
        )
        self.duration_label.grid(row=0, column=2, padx=(8, 0))

        transport = ctk.CTkFrame(stage, fg_color="transparent")
        self.btn_shuffle = self._button(transport, "shuffle", controller.toggle_shuffle)
        self.btn_prev = self._button(transport, "prev", controller.previous_track)
        self.btn_back = self._button(transport, "backward", lambda: controller.seek_by(-settings.seek_step))
        self.btn_play = self._button(
            transport, "play", controller.toggle_pause, primary=True,
            size=46 if self._show_now else 42,
        )
        self.btn_fwd = self._button(transport, "forward", lambda: controller.seek_by(settings.seek_step))
        self.btn_next = self._button(transport, "next", controller.next_track)
        self.btn_loop = self._button(transport, "loop_off", controller.cycle_repeat)
        self.btn_audio_only = self._button(
            transport, "headset", controller.toggle_audio_only,
        )
        self._audio_only_tooltip = Tooltip(self.btn_audio_only, "Audio only")
        self.btn_stop = self._button(transport, "stop", controller.stop)

        transport_buttons: list[ctk.CTkButton] = []
        if self._show_now:
            self.btn_favorite = self._button(transport, "star_outline", self._toggle_favorite)
            Tooltip(self.btn_favorite, "Toggle favourite")
            transport_buttons.append(self.btn_favorite)
        transport_buttons.extend((
            self.btn_shuffle, self.btn_prev, self.btn_back, self.btn_play,
            self.btn_fwd, self.btn_next, self.btn_loop, self.btn_audio_only,
            self.btn_stop,
        ))
        for index, widget in enumerate(transport_buttons):
            pad = 0 if index == len(transport_buttons) - 1 else 2
            widget.pack(side="left", padx=(0, pad), pady=2)

        if self._show_now:
            timeline.grid(row=0, column=0, sticky="ew")
            transport.grid(row=1, column=0, pady=(6, 0))
        else:
            transport.grid(row=0, column=0, sticky="w", padx=(12, 6), pady=8)
            timeline.grid(row=0, column=1, sticky="ew", padx=(4, 4), pady=8)

        # Right: screen, volume and sleep controls.
        extras = ctk.CTkFrame(self, fg_color="transparent")
        extras.grid(row=0, column=2, sticky="e", padx=(2, 12 if not overlay else 10), pady=8)
        self.btn_speed = ctk.CTkButton(
            extras, text=f"{settings.playback_speed:g}×", width=46, height=34,
            corner_radius=10, border_spacing=0, font=theme.font(11),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._cycle_speed,
        )
        self.btn_speed.pack(side="left", padx=(0, 6))
        self._speed_tooltip = Tooltip(self.btn_speed, "Playback speed (click to cycle)")
        fullscreen_icon = "exit_fullscreen" if overlay else "expand"
        self.btn_fullscreen = self._button(
            extras, fullscreen_icon, on_fullscreen or (lambda: None), size=34,
        )
        self.btn_fullscreen.pack(side="left", padx=(0, 6))
        self.btn_mute = self._button(extras, "volume_on", controller.toggle_mute, size=34)
        self.btn_mute.pack(side="left", padx=(0, 3))
        self.volume_slider = ctk.CTkSlider(
            extras, from_=0, to=100, number_of_steps=100, width=80,
            progress_color=theme.ACCENT, fg_color=theme.SURFACE_3,
            button_color=theme.ACCENT, button_hover_color=theme.ACCENT_HOVER,
            corner_radius=6, command=self._on_volume,
        )
        self.volume_slider.pack(side="left", padx=(0, 2))
        self.volume_slider.bind("<MouseWheel>", self._wheel_volume)
        self._volume_tooltip = Tooltip(self.volume_slider, f"Volume {self._c.volume}%")
        self.volume_label = ctk.CTkLabel(
            extras, text="80%", width=34, font=theme.font(11), text_color=theme.TEXT_MUTED
        )
        self.volume_label.pack(side="left", padx=(0, 6))

        self.btn_sleep = ctk.CTkButton(
            extras, text="Sleep", image=icons["moon"], compound="left", width=82, height=34,
            corner_radius=10, border_spacing=0, font=theme.font(11),
            fg_color=theme.SURFACE_2, hover_color=theme.SURFACE_3,
            text_color=theme.TEXT, command=self._show_sleep_dialog,
        )
        self.btn_sleep.pack(side="left")
        self._sleep_tooltip = Tooltip(self.btn_sleep, "Sleep timer")

        # Narrow windows: fold the volume percentage into a tooltip / narrow
        # the slider first, and turn Sleep into an icon-only button when tight.
        self.bind("<Configure>", self._on_configure_layout, add="+")
        try:
            self.after_idle(self._init_compact_layout)
        except tk.TclError:
            pass

        controller.subscribe(self.refresh)
        self.refresh()
        self._tick()
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ------------------------------------------------------------------ layout helpers
    def _build_now_row(self) -> None:
        now_row = ctk.CTkFrame(self, fg_color="transparent")
        now_row.grid_columnconfigure(1, weight=1)
        now_row.grid(row=0, column=0, sticky="ew", padx=(12, 6), pady=10)
        self._now_row = now_row
        if self._logos is not None:
            self.logo_label = tk.Label(
                now_row, image="", width=36, height=36, bg=theme.SURFACE, bd=0,
            )
            self.logo_label.grid(row=0, column=0, rowspan=2, padx=(0, 10), sticky="w")
        self.now_title = ElidedLabel(
            now_row, text="Nothing playing", font=theme.font(11, "bold"),
            text_color=theme.TEXT, height=18,
        )
        self.now_title.grid(row=0, column=1, sticky="ew")
        self.now_meta = ElidedLabel(
            now_row, text="Ready", font=theme.font(9),
            text_color=theme.TEXT_MUTED, height=14,
        )
        self.now_meta.grid(row=1, column=1, sticky="ew")

    # ------------------------------------------------------------------ widgets
    def _button(self, parent, icon: str, command, *, primary: bool = False, size: int = 34) -> ctk.CTkButton:
        if primary:
            fg, hover, radius = theme.ACCENT, theme.ACCENT_HOVER, size // 2
        else:
            fg, hover, radius = theme.SURFACE_2, theme.SURFACE_3, 10
        return ctk.CTkButton(
            parent, text="", image=self._icons[icon], width=size, height=size,
            corner_radius=radius, border_spacing=0,
            fg_color=fg, hover_color=hover, command=command,
        )

    def _init_compact_layout(self) -> None:
        try:
            self._apply_compact_layout(self.winfo_width())
        except tk.TclError:
            pass

    def _on_configure_layout(self, event) -> None:
        self._apply_compact_layout(int(getattr(event, "width", 0) or 0))

    def _apply_compact_layout(self, width: int) -> None:
        if width <= 1:
            return
        # Thresholds include room for the audio-only toggle in the transport;
        # compacting earlier keeps a usable seek slider on 880-1024 px windows.
        compact_volume = width < (980 if not self._show_now else 1010)
        compact_sleep = width < (940 if not self._show_now else 980)
        try:
            if compact_volume != self._compact_volume:
                self._compact_volume = compact_volume
                if compact_volume:
                    self.volume_label.pack_forget()
                    self.volume_slider.configure(width=48)
                else:
                    self.volume_slider.configure(width=80)
                    self.volume_label.pack(
                        side="left", padx=(0, 6), after=self.volume_slider,
                    )
            if compact_sleep != self._compact_sleep:
                self._compact_sleep = compact_sleep
                if compact_sleep:
                    self.btn_sleep.configure(width=34, text="")
                else:
                    self.btn_sleep.configure(width=82, text=self._last_sleep_text or "Sleep")
        except tk.TclError:
            pass

    _SPEEDS = (0.75, 1.0, 1.25, 1.5, 2.0)

    def _cycle_speed(self) -> None:
        current = self._c.speed
        nxt = next((value for value in self._SPEEDS if value > current + 0.01), self._SPEEDS[0])
        self._c.set_speed(nxt)

    def _show_sleep_dialog(self) -> None:
        minutes = dialogs.SleepTimerDialog(self._dialog_parent, self._c.sleep_remaining).show()
        if minutes is not None:
            self._c.set_sleep_timer(minutes)

    def _toggle_favorite(self) -> None:
        item = self._c.current
        if item is None or self._history is None:
            return
        try:
            favourite = not self._history.is_favorite(item.uri)
            self._history.set_favorite(item, favourite)
        except Exception:  # noqa: BLE001 - a broken DB must not stop playback
            log.exception("could not update favourite")
            return
        self._last_favorite_key = None
        self._refresh_now_playing()
        callback = self._on_favorite_changed
        if callable(callback):
            callback()

    # ------------------------------------------------------------ state -> view
    def refresh(self) -> None:
        playing = self._c.status is PlaybackStatus.PLAYING
        image_key = "pause_dark" if playing else "play_dark"
        self.btn_play.configure(image=self._icons[image_key])

        repeat = self._c.queue.repeat
        loop_icon = {RepeatMode.OFF: "loop_off", RepeatMode.ALL: "loop_all", RepeatMode.ONE: "loop_one"}[repeat]
        loop_colours = {
            RepeatMode.OFF: (theme.SURFACE_2, theme.SURFACE_3),
            RepeatMode.ALL: (theme.ACCENT_SOFT, theme.ACCENT_SOFT_HOVER),
            RepeatMode.ONE: (theme.ACCENT_ALT_SOFT, theme.SURFACE_3),
        }[repeat]
        self.btn_loop.configure(image=self._icons[loop_icon], fg_color=loop_colours[0], hover_color=loop_colours[1])

        shuffle_on = self._c.queue.shuffle
        self.btn_shuffle.configure(
            fg_color=theme.ACCENT_SOFT if shuffle_on else theme.SURFACE_2,
            hover_color=theme.ACCENT_SOFT_HOVER if shuffle_on else theme.SURFACE_3,
        )
        self._refresh_audio_only()
        speed_text = f"{self._c.speed:g}×"
        self.btn_speed.configure(text=speed_text)
        self._speed_tooltip.update(f"Playback speed · {speed_text}")
        self.btn_mute.configure(image=self._icons["volume_off" if self._c.muted else "volume_on"])
        volume = 0 if self._c.muted else self._c.volume
        if volume != self._last_volume_shown:
            self._last_volume_shown = volume
            self.volume_slider.set(volume)
        volume_text = "Muted" if self._c.muted else f"{self._c.volume}%"
        self.volume_label.configure(text=volume_text)
        self._volume_tooltip.update(
            "Volume muted" if self._c.muted else f"Volume {self._c.volume}%"
        )

        remaining = self._c.sleep_remaining
        sleep_text = _clock(remaining) if remaining is not None else "Sleep"
        self._last_sleep_text = sleep_text
        self._sleep_tooltip.update(
            f"Sleep timer · {sleep_text}" if remaining is not None else "Sleep timer"
        )
        self.btn_sleep.configure(
            text="" if self._compact_sleep else sleep_text,
            fg_color=theme.ACCENT_ALT_SOFT if remaining is not None else theme.SURFACE_2,
            hover_color=theme.SURFACE_3 if remaining is None else theme.ACCENT_ALT_SOFT,
            text_color=theme.ACCENT_ALT if remaining is not None else theme.TEXT,
        )
        self._refresh_now_playing()

    def _refresh_audio_only(self) -> None:
        override = self._c.audio_only_override
        can_toggle = self._c.can_toggle_audio_only
        if override:
            hint = "Back to video + audio" if can_toggle else "Back to video for the next item"
        elif can_toggle:
            hint = "Audio only (hide video)"
        else:
            hint = "Audio only (no video available)"
        self._audio_only_tooltip.update(hint)
        key = (override, can_toggle)
        if key == self._last_audio_only_key:
            return
        self._last_audio_only_key = key
        try:
            self.btn_audio_only.configure(
                image=self._icons["video" if override else "headset"],
                state="normal" if can_toggle else "disabled",
                fg_color=theme.ACCENT_SOFT if override else theme.SURFACE_2,
                hover_color=theme.ACCENT_SOFT_HOVER if override else theme.SURFACE_3,
            )
        except tk.TclError:
            pass

    def _refresh_now_playing(self) -> None:
        if not self._show_now:
            return
        current = self._c.current
        error = self._c.last_error
        if current is not None:
            stream_title = self._c.stream_title
            if error:
                title, meta, meta_colour = current.title, "Playback error", theme.ERROR_TEXT
            elif stream_title:
                title = stream_title
                group = current.group or ("LIVE STREAM" if current.is_stream else "LOCAL FILE")
                meta = f"{current.title}  ·  {group}  ·  {self._c.status.value.upper()}"
                meta_colour = theme.TEXT_MUTED
            else:
                title = current.title
                group = current.group or ("LIVE STREAM" if current.is_stream else "LOCAL FILE")
                meta = f"{group}  ·  {self._c.status.value.upper()}"
                meta_colour = theme.TEXT_MUTED
            favourite = bool(self._history is not None and self._history.is_favorite(current.uri))
        else:
            title, meta, meta_colour = "Nothing playing", "Ready", theme.TEXT_MUTED
            favourite = False

        if self.now_title is not None and title != self._last_now_title:
            self._last_now_title = title
            self.now_title.set_text(title)
            # The visible label is elided; retain the full title in a tooltip.
            # Reuse one tooltip: creating a new one on every track change would
            # pile up duplicate <Enter>/<Leave> bindings on the canvas.
            if self._title_tooltip is None:
                self._title_tooltip = Tooltip(self.now_title, title)
            else:
                self._title_tooltip.update(title)
        if self.now_meta is not None:
            if meta != self._last_now_meta:
                self._last_now_meta = meta
                self.now_meta.set_text(meta)
            if meta_colour != self._last_now_meta_color:
                self._last_now_meta_color = meta_colour
                self.now_meta.configure(text_color=meta_colour)
        enabled = bool(self._history is not None and current is not None)
        favorite_key = (favourite, enabled)
        if self.btn_favorite is not None and favorite_key != self._last_favorite_key:
            self._last_favorite_key = favorite_key
            self.btn_favorite.configure(
                image=self._icons["star_active" if favourite else "star_outline"],
                state="normal" if enabled else "disabled",
                fg_color=theme.STAR if favourite else theme.SURFACE_2,
                hover_color=theme.STAR_HOVER if favourite else theme.SURFACE_3,
            )
        self._refresh_logo(current)

    def _refresh_logo(self, current) -> None:
        if self._logos is None or self.logo_label is None:
            return
        key = None if current is None else (current.uri, current.logo or "")
        if key == self._last_logo_key:
            return
        self._last_logo_key = key
        try:
            if current is None:
                image = self._logos.app_icon(36)
            else:
                uri = current.uri
                image = self._logos.photo(
                    current, 36,
                    lambda _path, uri=uri: self._logo_ready(uri),
                )
            self.logo_label.configure(image=image)
            self.logo_label.image = image
        except tk.TclError:
            self._last_logo_key = _LOGO_UNSET

    def _logo_ready(self, uri: str) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        current = self._c.current
        if current is None or current.uri != uri:
            return
        self._last_logo_key = _LOGO_UNSET
        self._refresh_logo(current)

    def _on_volume(self, value: float) -> None:
        self._c.set_volume(int(value))
        if self._c.muted:
            self._c.toggle_mute()

    def _wheel_volume(self, event) -> None:
        step = 5 if event.delta > 0 else -5
        self._c.set_volume(self._c.volume + step)

    def _set_text(self, label: ctk.CTkLabel, text: str, attr: str) -> None:
        if getattr(self, attr) != text:
            setattr(self, attr, text)
            label.configure(text=text)

    def _tick(self) -> None:
        position, duration = self._c.position, self._c.duration
        stopped = self._c.status is PlaybackStatus.STOPPED
        seekable = bool(duration) and not stopped
        if seekable != self._seekable:
            self._seekable = seekable
            self.seek_slider.configure(state="normal" if seekable else "disabled")
        if not self._dragging:
            if seekable:
                fraction = min(1.0, position / duration)
                if self._last_seek is None or abs(fraction - self._last_seek) > 0.0004:
                    self._last_seek = fraction
                    self.seek_slider.set(fraction)
            elif stopped and self._last_seek != 0:
                self._last_seek = 0
                self.seek_slider.set(0)
            if stopped:
                self._set_text(self.elapsed_label, "00:00", "_last_elapsed")
                self._set_text(self.duration_label, "00:00", "_last_duration")
            elif duration:
                self._set_text(self.elapsed_label, format_time(position), "_last_elapsed")
                self._set_text(self.duration_label, format_time(duration), "_last_duration")
            else:
                self._set_text(self.elapsed_label, format_time(position), "_last_elapsed")
                self._set_text(self.duration_label, "LIVE", "_last_duration")
        remaining = self._c.sleep_remaining
        if remaining is not None:
            text = _clock(remaining)
            if text != self._last_sleep_text:
                self._last_sleep_text = text
                self._sleep_tooltip.update(f"Sleep timer · {text}")
                if not self._compact_sleep:
                    self.btn_sleep.configure(text=text)
        try:
            self._tick_id = self.after(_TICK_MS, self._tick)
        except Exception:  # noqa: BLE001 - widget is being destroyed
            self._tick_id = None

    # --------------------------------------------------------------- seek bar
    def _on_seek_press(self, _event) -> None:
        self._dragging = True

    def _on_seek_drag(self, value: float) -> None:
        duration = self._c.duration
        if self._dragging and duration:
            self.elapsed_label.configure(text=format_time(value * duration))

    def _on_seek_release(self, _event) -> None:
        self._dragging = False
        self._c.seek_fraction(self.seek_slider.get())  # one seek on release, not one per pixel

    def _on_destroy(self, _event=None) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        self._cancel_after()
        unsubscribe = getattr(self._c, "unsubscribe", None)
        if callable(unsubscribe):
            unsubscribe(self.refresh)

    def _cancel_after(self) -> None:
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except Exception:  # noqa: BLE001
                pass
            self._tick_id = None

    def destroy(self) -> None:
        self.shutdown()
        super().destroy()
