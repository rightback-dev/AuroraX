import random

import pytest

from aurorax.core.models import MediaItem, MediaKind, RepeatMode
from aurorax.core.play_queue import PlayQueue


def make_items(count=4):
    return [
        MediaItem(uri=f"/music/track{i}.mp3", title=f"Track {i}", kind=MediaKind.AUDIO)
        for i in range(1, count + 1)
    ]


def titles(queue):
    return [item.title for item in queue.items]


def test_empty_queue():
    queue = PlayQueue()
    assert len(queue) == 0
    assert queue.current is None
    assert queue.current_index == -1
    assert queue.next() is None
    assert queue.next(auto=True) is None
    assert queue.previous() is None
    assert queue.peek_next() is None
    assert queue.items == ()


def test_load_and_start_clamping():
    items = make_items()
    queue = PlayQueue()
    queue.load(items, start=2)
    assert len(queue) == 4
    assert queue.current.title == "Track 3"
    assert queue.current_index == 2
    assert titles(queue) == ["Track 1", "Track 2", "Track 3", "Track 4"]

    queue.load(items, start=-10)
    assert queue.current.title == "Track 1"
    queue.load(items, start=99)
    assert queue.current.title == "Track 4"
    queue.load([])
    assert queue.current is None
    assert queue.current_index == -1


def test_next_previous_and_boundaries_without_repeat():
    queue = PlayQueue()
    queue.load(make_items())
    assert queue.peek_next().title == "Track 2"
    assert queue.next().title == "Track 2"
    assert queue.next().title == "Track 3"
    assert queue.next().title == "Track 4"
    assert queue.peek_next() is None
    assert queue.next() is None
    assert queue.current.title == "Track 4"
    assert queue.next(auto=True) is None

    assert queue.previous().title == "Track 3"
    assert queue.previous().title == "Track 2"
    assert queue.previous().title == "Track 1"
    assert queue.previous().title == "Track 1"


def test_repeat_all_wraps_both_directions():
    queue = PlayQueue()
    queue.load(make_items())
    queue.repeat = RepeatMode.ALL
    assert queue.repeat is RepeatMode.ALL
    assert queue.next().title == "Track 2"
    queue.load(make_items(), start=3)
    assert queue.peek_next().title == "Track 1"
    assert queue.next().title == "Track 1"
    assert queue.previous().title == "Track 4"


def test_repeat_one_repeats_on_auto_but_not_manual_next():
    queue = PlayQueue()
    queue.load(make_items(), start=1)
    queue.repeat = RepeatMode.ONE
    assert queue.peek_next(auto=True).title == "Track 2"
    assert queue.next(auto=True).title == "Track 2"
    assert queue.current.title == "Track 2"
    assert queue.next().title == "Track 3"

    queue.load(make_items(), start=3)
    assert queue.next(auto=True).title == "Track 4"
    assert queue.next(auto=False) is None


def test_shuffle_and_repeat_are_mutually_exclusive():
    queue = PlayQueue(random.Random(7))
    queue.load(make_items(5))
    queue.set_shuffle(True)
    assert queue.shuffle is True
    assert queue.repeat is RepeatMode.OFF

    queue.repeat = RepeatMode.ALL
    assert queue.shuffle is False
    assert queue.repeat is RepeatMode.ALL

    queue.set_shuffle(True)
    assert queue.shuffle is True
    assert queue.repeat is RepeatMode.OFF

    queue.repeat = RepeatMode.ONE
    assert queue.shuffle is False
    assert queue.repeat is RepeatMode.ONE


def test_shuffle_keeps_current_and_visits_everything_once():
    items = make_items(5)
    queue = PlayQueue(random.Random(1234))
    queue.load(items, start=2)
    assert queue.current.title == "Track 3"

    queue.set_shuffle(True)
    assert queue.shuffle is True
    assert queue.current.title == "Track 3"
    assert queue.current_index == 2

    visited = [queue.current.title]
    while True:
        nxt = queue.next()
        if nxt is None:
            break
        visited.append(nxt.title)
    assert len(visited) == 5
    assert len(set(visited)) == 5
    assert visited[0] == "Track 3"
    assert set(visited) == {item.title for item in items}


def test_shuffle_toggle_off_restores_sequential_order():
    track_titles = [f"Track {i}" for i in range(1, 6)]
    queue = PlayQueue(random.Random(42))
    queue.load(make_items(5), start=3)
    assert queue.current.title == "Track 4"
    queue.set_shuffle(True)
    assert queue.current.title == "Track 4"  # toggling shuffle keeps the current item
    moved = queue.next().title
    assert queue.current.title == moved
    queue.set_shuffle(False)
    assert queue.shuffle is False
    assert queue.current.title == moved
    position = track_titles.index(moved)
    if position < len(track_titles) - 1:
        assert queue.next().title == track_titles[position + 1]
    else:
        assert queue.next() is None


def test_peek_next_does_not_change_position():
    queue = PlayQueue()
    queue.load(make_items())
    queue.repeat = RepeatMode.ALL
    assert queue.current.title == "Track 1"
    assert queue.peek_next().title == "Track 2"
    assert queue.current.title == "Track 1"
    queue.load(make_items(), start=3)
    assert queue.peek_next().title == "Track 1"
    assert queue.current.title == "Track 4"
    assert queue.next().title == "Track 1"


def test_repeat_setter_rejects_unknown_value():
    queue = PlayQueue()
    with pytest.raises(ValueError):
        queue.repeat = "sometimes"
