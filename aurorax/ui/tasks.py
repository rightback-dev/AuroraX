"""Run slow work (folder scans, later: network) off the UI thread, safely.

Tkinter widgets may only be touched from the main thread. Workers therefore put
their result in a queue and the main thread collects it with ``after()``.
"""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from typing import Any, Callable

log = logging.getLogger(__name__)


class TaskRunner:
    def __init__(self, widget: tk.Misc, poll_ms: int = 100, idle_poll_ms: int = 250) -> None:
        self._widget = widget
        self._poll_ms = poll_ms
        self._idle_poll_ms = max(poll_ms, idle_poll_ms)
        self._outstanding = 0
        self._results: "queue.SimpleQueue[tuple[Callable[[Any], None] | None, Any]]" = queue.SimpleQueue()
        self._after_id: str | None = None
        self._closed = False
        self._poll()

    def submit(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        self._outstanding += 1

        def target() -> None:
            try:
                self._results.put((on_done, work()))
            except Exception as exc:  # noqa: BLE001 - reported back to the UI thread
                if not getattr(exc, "log_quiet", False):
                    log.exception("background task failed")
                self._results.put((on_error, exc))

        threading.Thread(target=target, daemon=True).start()

    def close(self) -> None:
        self._closed = True
        if self._after_id is not None:
            try:
                self._widget.after_cancel(self._after_id)
            except tk.TclError:
                pass

    def _poll(self) -> None:
        if self._closed:
            return
        while True:
            try:
                callback, value = self._results.get_nowait()
            except queue.Empty:
                break
            self._outstanding = max(0, self._outstanding - 1)
            if callback is not None:
                try:
                    callback(value)
                except Exception:  # noqa: BLE001
                    log.exception("task callback failed")
        # Wake up often only while work is pending; otherwise stay asleep and
        # let the CPU go to mpv / the browser.
        delay = self._poll_ms if self._outstanding else self._idle_poll_ms
        try:
            self._after_id = self._widget.after(delay, self._poll)
        except tk.TclError:  # widget already destroyed
            self._closed = True
