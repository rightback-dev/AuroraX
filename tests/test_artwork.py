"""Player-stage artwork sizing: fixed small placeholders/GIFs, cover fits stage."""
from aurorax.ui.video_view import (
    ART_SIZE_MINI,
    ART_SIZE_NORMAL,
    art_size_for_stage,
    cover_size_for_stage,
)


def test_art_size_is_fixed_small_for_placeholder_and_gif():
    assert (ART_SIZE_NORMAL, ART_SIZE_MINI) == (120, 90)
    for width, height in ((0, 0), (100, 100), (520, 448), (1280, 1024), (4000, 4000)):
        assert art_size_for_stage(width, height) == 120
        assert art_size_for_stage(width, height, fullscreen=True) == 120
        assert art_size_for_stage(width, height, mini=True) == 90


def test_cover_size_matches_the_actual_stage_rectangle():
    assert cover_size_for_stage(520, 448) == (520, 448)
    assert cover_size_for_stage(340, 178, mini=True) == (340, 178)
    assert cover_size_for_stage(1280, 1024, fullscreen=True) == (1280, 1024)
    assert cover_size_for_stage(800, 560, mini=True) == (800, 560)


def test_cover_size_unknown_or_invalid_stage_uses_mode_fallbacks():
    assert cover_size_for_stage(0, 0) == (520, 448)
    assert cover_size_for_stage(1, 1) == (520, 448)
    assert cover_size_for_stage(0, 500, mini=True) == (340, 230)
    assert cover_size_for_stage(1, 1, mini=True) == (340, 230)
    assert cover_size_for_stage(0, 0, fullscreen=True) == (1280, 720)
    assert cover_size_for_stage("bad", None) == (520, 448)
