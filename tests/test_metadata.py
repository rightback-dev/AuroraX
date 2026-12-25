"""Stream metadata normalisation used by radio/TV now-playing labels."""
from __future__ import annotations

import json

from aurorax.core.metadata import (
    clean_stream_title,
    extract_embedded_title,
    extract_stream_title,
)


def test_resume_key_normalizes_youtube_links():
    from aurorax.core.metadata import resume_key

    expected = "youtube:mfOFfE5viNU"
    assert resume_key("https://youtu.be/mfOFfE5viNU") == expected
    assert resume_key("https://www.youtube.com/watch?v=mfOFfE5viNU&t=30") == expected
    assert resume_key("https://www.youtube.com/embed/mfOFfE5viNU") == expected
    assert resume_key("https://www.youtube.com/shorts/mfOFfE5viNU") == expected
    assert resume_key("/music/episode.mp4") == "/music/episode.mp4"


def test_extract_prefers_icy_title_and_handles_streamtitle_case():
    assert extract_stream_title(
        {"icy-title": "Artist - Song", "title": "Station name"}
    ) == "Artist - Song"
    assert extract_stream_title(
        {"StreamTitle": "Another Song", "StreamUrl": "https://example.test"}
    ) == "Another Song"
    assert extract_stream_title(
        {"stream_title": "Lower Key", "title": "Other"}
    ) == "Lower Key"


def test_extract_combines_artist_and_title_without_repeating():
    assert extract_stream_title({"artist": "Band", "title": "Track"}) == "Band - Track"
    assert extract_stream_title({"artist": "Band", "title": "Band - Track"}) == "Band - Track"
    assert extract_stream_title({"title": "Programme"}) == "Programme"
    assert extract_stream_title({"program-title": "Late Film"}) == "Late Film"


def test_extract_handles_bytes_control_characters_and_noise():
    assert extract_stream_title(
        {b"icy-title": b"Artist\x00 - Song\r\n"}
    ) == "Artist - Song"
    assert extract_stream_title({"icy-title": "  unknown  "}) == ""
    assert extract_stream_title({"title": "  "}) == ""
    assert extract_stream_title(None) == ""
    assert extract_stream_title("not a dict") == ""
    assert clean_stream_title("- Artist - Song |") == "Artist - Song"
    assert len(clean_stream_title("x" * 400)) == 160


def _syncsafe(value: int) -> bytes:
    return bytes([
        (value >> 21) & 0x7F, (value >> 14) & 0x7F,
        (value >> 7) & 0x7F, value & 0x7F,
    ])


def make_id3_text(text: str) -> bytes:
    payload = b"\x03" + text.encode("utf-8")
    frame = b"TEXT" + _syncsafe(len(payload)) + b"\x00\x00" + payload
    return b"ID3\x04\x00\x00" + _syncsafe(len(frame)) + frame


def wrap_ts(blob: bytes) -> bytes:
    packets = []
    for offset in range(0, len(blob), 184):
        chunk = blob[offset:offset + 184].ljust(184, b"\xff")
        packets.append(b"\x47\x40\x00\x10" + chunk)
    return b"".join(packets)


def test_clean_stream_title_decodes_radio105_tilde_metadata():
    from aurorax.core.metadata import track_search_query

    # Radio 105 publishes "Title~Artist~~Year~ISRC~Seconds~Start~End~Station~…"
    # in icy-title. The raw tag must never leak into the UI/search query.
    raw = "Auto Blu~Shiva ft. Effeil 65~~2020~ITB001234567~241~1718000000~1718000241~Radio 105~"
    assert clean_stream_title(raw) == "Shiva ft. Effeil 65 - Auto Blu"
    assert extract_stream_title({"icy-title": raw}) == "Shiva ft. Effeil 65 - Auto Blu"
    assert track_search_query(raw, "Radio 105", is_audio=True) == (
        "Shiva ft. Effeil 65 - Auto Blu"
    )
    # Artist already contained in the title is not duplicated.
    assert clean_stream_title("Shiva~Shiva~~2024~ISRC~1~2~3~105~") == "Shiva"
    # Empty leading fields (the Trap feed during links/ads) mean no song.
    assert clean_stream_title("~~~2020~ITB001234567~241~1718000000~1718000241~105~Trap~") == ""
    # Normal short titles are untouched.
    assert clean_stream_title("Simple Song") == "Simple Song"


def test_extract_embedded_rtl_song_info_from_id3_and_ts():
    song = json.dumps({
        "songInfo": {
            "show": {"prg_title": "The Flight"},
            "present": {
                "class": "Music", "mus_art_name": "Annalisa",
                "mus_sng_title": "Ragazza",
            },
        }
    })
    id3 = make_id3_text(song)
    assert extract_embedded_title(id3) == "Annalisa - Ragazza"
    assert extract_embedded_title(wrap_ts(id3)) == "Annalisa - Ragazza"

    # During ads the show name is more useful than an empty song slot.
    show_only = json.dumps({
        "songInfo": {
            "show": {"prg_title": "The Flight"},
            "present": {"class": "Commercial", "title": "Advert"},
        }
    })
    assert extract_embedded_title(make_id3_text(show_only)) == "The Flight"
    assert extract_embedded_title(b"not an id3 stream") == ""
    assert extract_embedded_title(make_id3_text("plain text")) == ""


def test_track_search_query_for_radio_tv_and_audio():
    from aurorax.core.metadata import track_search_query

    assert track_search_query(
        "Annalisa - Ragazza", "Radio One", is_audio=True,
    ) == "Annalisa - Ragazza"
    assert track_search_query("", "Local Song", is_audio=True) == "Local Song"
    assert track_search_query("   ", "Local Song", is_audio=True) == "Local Song"
    assert track_search_query("unknown", "Local Song", is_audio=True) == "Local Song"
    # Live song metadata also works while watching a music TV channel.
    assert track_search_query(
        "Annalisa - Ragazza", "RTL 102.5 TV (1080p)", is_audio=False,
    ) == "Annalisa - Ragazza"
    # With no live metadata a video/TV channel name is not mistaken for a song.
    assert track_search_query("", "TV Channel", is_audio=False) == ""
    assert track_search_query("unknown", "Video Title", is_audio=False) == ""
