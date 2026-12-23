"""Shared helpers for the library panels."""
from __future__ import annotations


def _selected_or_first(panel):
    """Return all selected items, falling back to the first visible item."""
    items = panel.list_view.selected_items()
    if items:
        return items
    all_items = panel.list_view.items
    return (all_items[0],) if all_items else ()


def add_selected_to_playlist(panel, items=None) -> int:
    """Append the panel's selected item(s) to the working playlist.

    Catalogue tabs (Radio, TV, YouTube) keep their own result list, so this
    bridges the panel to the App's ``on_add_to_playlist`` callback and reports
    the result in the panel's own status line.
    """
    callback = getattr(panel, "_on_add_to_playlist", None)
    if not callable(callback):
        return 0
    items = tuple(items) if items is not None else _selected_or_first(panel)
    if not items:
        return 0
    added = callback(items)
    count = len(items) if added is None else int(added)
    status = getattr(panel, "status_label", None)
    if status is not None:
        text = (
            f"Added to Playlist: {items[0].title}"
            if count == 1 else f"Added {count} items to Playlist."
        )
        status.configure(text=text)
    return count


def add_selected_to_favorites(panel, items=None) -> int:
    """Star all selected items (or the first item) and refresh star displays."""
    history = getattr(panel, "_history", None)
    if history is None:
        return 0
    items = tuple(items) if items is not None else _selected_or_first(panel)
    if not items:
        return 0
    for item in items:
        history.set_favorite(item, True)
    list_view = panel.list_view
    list_view.refresh_favorites()
    callback = getattr(list_view, "on_favorite_changed", None)
    if callable(callback):
        callback()
    status = getattr(panel, "status_label", None)
    if status is not None:
        text = (
            f"Starred: {items[0].title}"
            if len(items) == 1 else f"Starred {len(items)} items."
        )
        status.configure(text=text)
    return len(items)
