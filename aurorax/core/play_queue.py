"""The playback queue: what plays next, previous, shuffled, repeated.

Pure Python (no GUI, no mpv) so it can be unit-tested. The old ``AppState``
mixed this logic with flags like ``is_paused``; those now live in the controller.
"""
from __future__ import annotations

import random
from typing import Sequence

from aurorax.core.models import MediaItem, RepeatMode


def move_item(
    items: Sequence[MediaItem], from_index: int, to_index: int
) -> list[MediaItem]:
    """Return ``items`` with the entry at ``from_index`` placed at ``to_index``.

    Pure list reordering shared by the working playlist and its tests. Invalid
    source indices are a no-op; the destination is clamped to the list bounds.
    """
    result = list(items)
    if not (0 <= from_index < len(result)):
        return result
    to_index = max(0, min(int(to_index), len(result) - 1))
    if to_index == from_index:
        return result
    item = result.pop(from_index)
    result.insert(to_index, item)
    return result


class PlayQueue:
    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._items: list[MediaItem] = []
        self._order: list[int] = []  # play order as indices into _items
        self._pos = -1  # position inside _order
        self._shuffle = False
        self._repeat = RepeatMode.OFF

    # ------------------------------------------------------------------ query
    def __len__(self) -> int:
        return len(self._items)

    @property
    def items(self) -> tuple[MediaItem, ...]:
        return tuple(self._items)

    @property
    def current(self) -> MediaItem | None:
        if 0 <= self._pos < len(self._order):
            return self._items[self._order[self._pos]]
        return None

    @property
    def current_index(self) -> int:
        """Index of the current item in ``items`` (-1 when empty)."""
        if 0 <= self._pos < len(self._order):
            return self._order[self._pos]
        return -1

    @property
    def shuffle(self) -> bool:
        return self._shuffle

    @property
    def repeat(self) -> RepeatMode:
        return self._repeat

    @repeat.setter
    def repeat(self, mode: RepeatMode) -> None:
        """Shuffle and repeat are mutually exclusive playback modes."""
        mode = RepeatMode(mode)
        if mode is not RepeatMode.OFF and self._shuffle:
            self.set_shuffle(False)
        self._repeat = mode

    # ---------------------------------------------------------------- changes
    def move(self, from_index: int, to_index: int) -> None:
        """Reorder the queue while keeping the currently playing item current."""
        if not (0 <= from_index < len(self._items)):
            return
        old_current = self.current_index
        to_index = max(0, min(int(to_index), len(self._items) - 1))
        if to_index == from_index:
            return
        self._items = move_item(self._items, from_index, to_index)
        if from_index < to_index:
            if old_current == from_index:
                new_current = to_index
            elif from_index < old_current <= to_index:
                new_current = old_current - 1
            else:
                new_current = old_current
        else:
            if old_current == from_index:
                new_current = to_index
            elif to_index <= old_current < from_index:
                new_current = old_current + 1
            else:
                new_current = old_current
        self._build_order(first=new_current if new_current >= 0 else None)

    def remove_at(self, index: int) -> None:
        """Remove the queue entry at ``index``, keeping the current item if possible."""
        if not (0 <= index < len(self._items)):
            return
        old_current = self.current_index
        del self._items[index]
        if not self._items:
            self._order, self._pos = [], -1
            return
        if old_current == index:
            new_first = min(index, len(self._items) - 1)
        elif old_current > index:
            new_first = old_current - 1
        else:
            new_first = old_current
        self._build_order(first=new_first if new_first >= 0 else None)

    def load(self, items: Sequence[MediaItem], start: int = 0) -> None:
        self._items = list(items)
        if not self._items:
            self._order, self._pos = [], -1
            return
        start = max(0, min(start, len(self._items) - 1))
        self._build_order(first=start)

    def set_shuffle(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._shuffle:
            return
        if enabled and self._repeat is not RepeatMode.OFF:
            # Turning shuffle on cancels loop so the next item is predictable.
            self._repeat = RepeatMode.OFF
        self._shuffle = enabled
        if self._items:
            keep = self.current_index
            self._build_order(first=keep if keep >= 0 else None)

    def next(self, auto: bool = False) -> MediaItem | None:
        """Advance. ``auto=True`` means a track ended by itself.

        Returns the new current item, or ``None`` when the queue is finished
        (position is left on the last item).
        """
        if not self._items:
            return None
        if auto and self.repeat is RepeatMode.ONE:
            return self.current
        if self._pos + 1 < len(self._order):
            self._pos += 1
            return self.current
        if self.repeat is RepeatMode.ALL:
            self._wrap_around()
            return self.current
        return None

    def peek_next(self, auto: bool = False) -> MediaItem | None:
        """The item ``next()`` would return, without changing the queue."""
        if not self._items:
            return None
        if auto and self.repeat is RepeatMode.ONE:
            return self.current
        if self._pos + 1 < len(self._order):
            return self._items[self._order[self._pos + 1]]
        if self.repeat is RepeatMode.ALL:
            if self._shuffle and len(self._order) > 1:
                return None  # wrap-around reshuffles, so the next item is not predictable
            return self._items[self._order[0]]
        return None

    def previous(self) -> MediaItem | None:
        if not self._items:
            return None
        if self._pos > 0:
            self._pos -= 1
        elif self.repeat is RepeatMode.ALL:
            self._pos = len(self._order) - 1
        return self.current

    # ---------------------------------------------------------------- helpers
    def _build_order(self, first: int | None) -> None:
        order = list(range(len(self._items)))
        if self._shuffle:
            self._rng.shuffle(order)
            if first is not None:
                order.remove(first)
                order.insert(0, first)
            self._pos = 0
        else:
            self._pos = first if first is not None else 0
        self._order = order

    def _wrap_around(self) -> None:
        if self._shuffle and len(self._order) > 1:
            last = self._order[self._pos]
            self._rng.shuffle(self._order)
            if self._order[0] == last:  # never repeat the track we just finished
                swap = self._rng.randrange(1, len(self._order))
                self._order[0], self._order[swap] = self._order[swap], self._order[0]
        self._pos = 0
