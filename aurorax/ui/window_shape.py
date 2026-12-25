"""Clip a window (or an embedded child window) to a rounded rectangle.

A Tk window is rectangular, so a rounded CTkFrame inside an override-redirect
Toplevel still shows the square corners of the window behind it. On X11 the
Shape extension lets us clip the window itself; on Windows ``SetWindowRgn``
does the same. On platforms where neither is available the caller simply keeps
its square backing (no crash).
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys
import tkinter as tk

log = logging.getLogger(__name__)

_x11 = None
_xext = None
_x11_checked = False


class _XErrorEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("resourceid", ctypes.c_ulong),
        ("serial", ctypes.c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


_XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(_XErrorEvent))
_x_error_seen = False


@_XErrorHandler
def _quiet_x_error(_display, _event):
    # Xlib's default error handler prints "X Error of failed request" and exits
    # the whole process. A cosmetic call on a window that was just destroyed
    # (e.g. closing full screen) must never kill the player; record it and let
    # the caller skip shaping instead.
    global _x_error_seen
    _x_error_seen = True
    return 0


@_XErrorHandler
def _swallow_x_error(_display, _event):
    # Tk installs a process-wide X error handler that hands unmatched errors
    # to Xlib's default handler, which exits the application. Tk itself calls
    # XQueryTree on windows that may just have been destroyed (for example
    # after closing a modal dialog), so a BadWindow there would kill the app.
    # Keep a guard installed that records the error and returns so Tk survives.
    global _x_error_seen
    _x_error_seen = True
    return 0


_guard_pointer = None


def install_x_error_guard() -> bool:
    """Replace the fatal default X error handler with a non-fatal guard.

    Call after Tk exists (and cheaply from the UI pump, in case Tk restored
    its own handler while creating/deleting a temporary error trap).
    """
    global _guard_pointer
    x11, _xext = _load_x11()
    if x11 is None:
        return False
    try:
        if _guard_pointer is None:
            _guard_pointer = ctypes.cast(_swallow_x_error, ctypes.c_void_p)
        x11.XSetErrorHandler(_guard_pointer)
        return True
    except Exception:  # noqa: BLE001 - guard is best-effort
        return False


def _load_x11():
    global _x11, _xext, _x11_checked
    if _x11_checked:
        return _x11, _xext
    _x11_checked = True
    if not sys.platform.startswith("linux"):
        return None, None
    try:
        x11_name = ctypes.util.find_library("X11")
        xext_name = ctypes.util.find_library("Xext")
        if not x11_name or not xext_name:
            return None, None
        x11 = ctypes.CDLL(x11_name)
        xext = ctypes.CDLL(xext_name)
        c_void_p, c_ulong, c_int, c_uint, c_char_p = (
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint, ctypes.c_char_p,
        )
        x11.XOpenDisplay.argtypes = [c_char_p]
        x11.XOpenDisplay.restype = c_void_p
        x11.XCloseDisplay.argtypes = [c_void_p]
        x11.XFlush.argtypes = [c_void_p]
        x11.XSync.argtypes = [c_void_p, c_int]
        x11.XSync.restype = c_int
        x11.XSetErrorHandler.argtypes = [c_void_p]
        x11.XSetErrorHandler.restype = c_void_p
        x11.XCreatePixmap.argtypes = [c_void_p, c_ulong, c_uint, c_uint, c_uint]
        x11.XCreatePixmap.restype = c_ulong
        x11.XFreePixmap.argtypes = [c_void_p, c_ulong]
        x11.XCreateGC.argtypes = [c_void_p, c_ulong, c_ulong, c_void_p]
        x11.XCreateGC.restype = c_void_p
        x11.XFreeGC.argtypes = [c_void_p, c_void_p]
        x11.XSetForeground.argtypes = [c_void_p, c_void_p, c_ulong]
        x11.XFillRectangle.argtypes = [c_void_p, c_ulong, c_void_p, c_int, c_int, c_uint, c_uint]
        x11.XFillArc.argtypes = [c_void_p, c_ulong, c_void_p, c_int, c_int, c_uint, c_uint, c_int, c_int]
        x11.XQueryTree.argtypes = [
            c_void_p, c_ulong,
            ctypes.POINTER(c_ulong), ctypes.POINTER(c_ulong),
            ctypes.POINTER(ctypes.POINTER(c_ulong)), ctypes.POINTER(c_uint),
        ]
        x11.XQueryTree.restype = c_int
        x11.XFree.argtypes = [c_void_p]
        xext.XShapeCombineMask.argtypes = [c_void_p, c_ulong, c_int, c_int, c_int, c_ulong, c_int]
        _x11, _xext = x11, xext
    except (OSError, AttributeError) as exc:
        log.debug("X Shape extension unavailable: %s", exc)
        _x11, _xext = None, None
    return _x11, _xext


def _round_mask(x11, xext, display, window_id: int, width: int, height: int, radius: int) -> None:
    pixmap = x11.XCreatePixmap(display, window_id, width, height, 1)
    if not pixmap:
        return
    gc = x11.XCreateGC(display, pixmap, 0, None)
    if not gc:
        x11.XFreePixmap(display, pixmap)
        return
    try:
        # Start fully clipped (0), then paint the rounded rectangle as 1.
        x11.XSetForeground(display, gc, 0)
        x11.XFillRectangle(display, pixmap, gc, 0, 0, width, height)
        x11.XSetForeground(display, gc, 1)
        r = max(0, min(radius, width // 2, height // 2))
        # Central cross.
        x11.XFillRectangle(display, pixmap, gc, r, 0, width - 2 * r, height)
        x11.XFillRectangle(display, pixmap, gc, 0, r, width, height - 2 * r)
        if r > 0:
            d = 2 * r
            # X11 arc angles: 0 = right (3 o'clock), 90 = up, 180 = left,
            # 270 = down. Each entry fills the quarter disk that joins the
            # central cross, producing a rounded (not notched) rectangle.
            for bx, by, start in (
                (0, 0, 90),                    # top-left corner
                (width - d, 0, 0),             # top-right corner
                (width - d, height - d, 270),  # bottom-right corner
                (0, height - d, 180),          # bottom-left corner
            ):
                x11.XFillArc(display, pixmap, gc, bx, by, d, d, start * 64, 90 * 64)
        # ShapeBounding = 0, ShapeSet = 0
        xext.XShapeCombineMask(display, window_id, 0, 0, 0, pixmap, 0)
        x11.XFlush(display)
    finally:
        x11.XFreeGC(display, gc)
        x11.XFreePixmap(display, pixmap)


def _parent_of(x11, display, window_id: int) -> tuple[int, int]:
    """Return (root, parent) window ids for an X11 window."""
    root = ctypes.c_ulong()
    parent = ctypes.c_ulong()
    children = ctypes.POINTER(ctypes.c_ulong)()
    count = ctypes.c_uint()
    if not x11.XQueryTree(display, window_id, ctypes.byref(root), ctypes.byref(parent),
                          ctypes.byref(children), ctypes.byref(count)):
        return 0, 0
    if children:
        x11.XFree(children)
    return root.value, parent.value


def _shape_x11(window_id: int, width: int, height: int, radius: int,
               *, include_parent: bool = True) -> bool:
    x11, xext = _load_x11()
    if x11 is None or xext is None:
        return False
    display = x11.XOpenDisplay(None)
    if not display:
        return False
    global _x_error_seen
    _x_error_seen = False
    handler = ctypes.cast(_quiet_x_error, ctypes.c_void_p)
    previous = x11.XSetErrorHandler(handler)
    try:
        # Tk wraps each toplevel in a rectangular X11 parent window. Shaping
        # only winfo_id() leaves that wrapper visible as a square backing
        # around the rounded child, so clip the wrapper too. Embedded child
        # windows (the mpv surface) must NOT shape their parent card: clipping
        # the child also clips its descendant video window.
        targets = [window_id]
        if include_parent:
            root, parent = _parent_of(x11, display, window_id)
            if parent and parent != root:
                targets.append(parent)
        for target in targets:
            if _x_error_seen:
                break
            _round_mask(x11, xext, display, target, width, height, radius)
        x11.XSync(display, 0)
        if _x_error_seen:
            log.debug("window disappeared while shaping; skipped")
            return False
        return True
    finally:
        x11.XSetErrorHandler(previous)
        x11.XCloseDisplay(display)


def _shape_windows(window_id: int, width: int, height: int, radius: int,
                   *, include_parent: bool = True) -> bool:
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        if include_parent:
            hwnd = user32.GetAncestor(wintypes.HWND(window_id), 2) or window_id  # GA_ROOT
        else:
            hwnd = window_id
        if radius <= 0:
            # Reset any previous region so fullscreen/mini stays rectangular.
            return bool(user32.SetWindowRgn(wintypes.HWND(hwnd), None, True))
        rgn = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2)
        if not rgn:
            return False
        if not user32.SetWindowRgn(wintypes.HWND(hwnd), rgn, True):
            gdi32.DeleteObject(rgn)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 - shaping is cosmetic
        log.debug("could not shape window on Windows: %s", exc)
        return False


def apply_rounded_shape(window: tk.Misc, radius: int, *,
                        include_parent: bool = True) -> bool:
    """Clip ``window`` to a rounded rectangle of ``radius`` pixels.

    Returns True when the platform applied the clip. ``include_parent`` is
    disabled for embedded child windows so only the child and its descendants
    are clipped, not the surrounding card.
    """
    try:
        if not window.winfo_exists():
            return False
        window.update_idletasks()
        width, height = window.winfo_width(), window.winfo_height()
        if width <= 2 or height <= 2:
            return False
        window_id = window.winfo_id()
        if sys.platform.startswith("linux"):
            return _shape_x11(
                window_id, width, height, radius, include_parent=include_parent,
            )
        if sys.platform.startswith("win"):
            return _shape_windows(
                window_id, width, height, radius, include_parent=include_parent,
            )
        return False
    except Exception:  # noqa: BLE001 - cosmetic; never break full screen
        log.debug("could not shape window", exc_info=True)
        return False
