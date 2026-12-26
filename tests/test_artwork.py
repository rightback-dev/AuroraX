"""Responsive player-stage artwork sizing."""
from aurorax.ui.video_view import art_size_for_stage


def test_art_size_unknown_stage_uses_mode_fallbacks():
    assert art_size_for_stage(0, 0) == 240
    assert art_size_for_stage(1, 1, fullscreen=True) == 560
    assert art_size_for_stage(0, 500, mini=True) == 144


def test_art_size_normal_mini_and_fullscreen_scaling():
    assert art_size_for_stage(520, 448) == 276
    assert art_size_for_stage(340, 178, mini=True) == 144
    assert art_size_for_stage(1280, 1024, fullscreen=True) == 640


def test_art_size_respects_bounds_and_quantises_to_four_pixels():
    assert art_size_for_stage(100, 100) == 140
    assert art_size_for_stage(4000, 4000) == 420
    assert art_size_for_stage(100, 100, mini=True) == 96
    assert art_size_for_stage(4000, 4000, mini=True) == 420
    assert art_size_for_stage(100, 100, fullscreen=True) == 240
    assert art_size_for_stage(4000, 4000, fullscreen=True) == 640

    for width in range(120, 2200, 73):
        for height in range(100, 1400, 89):
            for kwargs, low, high in (
                ({}, 140, 420),
                ({"mini": True}, 96, 420),
                ({"fullscreen": True}, 240, 640),
            ):
                size = art_size_for_stage(width, height, **kwargs)
                assert size % 4 == 0
                assert low <= size <= high


def test_art_size_grows_monotonically_with_stage():
    previous = 0
    for shortest in range(100, 1200, 50):
        size = art_size_for_stage(shortest * 2, shortest)
        assert size >= previous
        previous = size
