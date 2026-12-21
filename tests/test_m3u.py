from aurorax.core.models import MediaItem, MediaKind
from aurorax.storage.m3u import (
    append_items,
    parse_m3u_file,
    parse_m3u_text,
    serialize_m3u,
    write_m3u,
)


def test_parse_extended_metadata_and_relative_file(tmp_path):
    song = tmp_path / "song.mp3"
    song.write_bytes(b"audio")
    text = "\n".join([
        "\ufeff#EXTM3U",
        '#EXTINF:-1 tvg-id="ch1" tvg-logo="https://img/logo.png" group-title="News",Channel One, HD',
        "https://stream.example/one.m3u8",
        "#EXTGRP:Group B",
        "#EXTINF:-1,Local Song",
        "song.mp3",
        "#EXTINF:-1,Missing",
        "missing.mp3",
        "#EXTINF:-1,Remote",
        "http://stream.example/two",
    ])
    result = parse_m3u_text(text, base_dir=tmp_path)
    assert len(result.items) == 3
    assert result.skipped_count == 1
    assert result.skipped == [("missing.mp3", "file not found")]

    first = result.items[0]
    assert first.title == "Channel One, HD"
    assert first.uri == "https://stream.example/one.m3u8"
    assert first.kind is MediaKind.UNKNOWN
    assert first.logo == "https://img/logo.png"
    assert first.group == "News"
    assert first.tvg_id == "ch1"
    assert first.is_stream

    second = result.items[1]
    assert second.title == "Local Song"
    assert second.uri == str(song.resolve())
    assert second.kind is MediaKind.AUDIO
    assert second.group == "Group B"
    assert not second.is_stream

    third = result.items[2]
    assert third.title == "Remote"
    assert third.uri == "http://stream.example/two"


def test_plain_urls_and_default_titles():
    text = "https://example.com/a.mp3\n\nhttps://example.com/live\n"
    result = parse_m3u_text(text)
    assert [item.uri for item in result.items] == [
        "https://example.com/a.mp3", "https://example.com/live",
    ]
    assert result.items[0].title == "https://example.com/a.mp3"
    assert result.items[0].kind is MediaKind.AUDIO


def test_parse_file_with_latin1_fallback(tmp_path):
    path = tmp_path / "old.m3u"
    path.write_bytes("#EXTINF:-1,Café Radio\nhttp://radio.example/live\n".encode("latin-1"))
    result = parse_m3u_file(path)
    assert len(result.items) == 1
    assert result.items[0].title == "Café Radio"
    assert result.items[0].uri == "http://radio.example/live"


def test_file_uri_entry_is_resolved(tmp_path):
    song = tmp_path / "a b.mp3"
    song.write_bytes(b"audio")
    text = f"#EXTINF:-1,File URI\n{song.as_uri()}\n"
    result = parse_m3u_text(text)
    assert len(result.items) == 1
    assert result.items[0].uri == str(song.resolve())


def test_serialize_round_trip(tmp_path):
    local = tmp_path / "sub" / "song.mp3"
    local.parent.mkdir()
    local.write_bytes(b"audio")
    items = [
        MediaItem.from_uri("https://stream.example/live", 'News "Live"',
                           logo='https://img/a"b.png', group="News", tvg_id="id1"),
        MediaItem.from_uri(str(local), "  Local   Song  "),
    ]
    text = serialize_m3u(items, base_dir=tmp_path)
    assert text.startswith("#EXTM3U\n")
    assert 'tvg-logo="https://img/a\'b.png"' in text
    assert "Local Song\n" in text
    assert "\nsub/song.mp3\n" in text

    result = parse_m3u_text(text, base_dir=tmp_path)
    assert len(result.items) == 2
    assert result.items[0].title == 'News "Live"'
    assert result.items[0].logo == "https://img/a'b.png"
    assert result.items[0].group == "News"
    assert result.items[0].tvg_id == "id1"
    assert result.items[1].title == "Local Song"
    assert result.items[1].uri == str(local.resolve())


def test_parse_guide_urls_and_match_by_country():
    guides = (
        "https://epg.example/epg_ripper_IT1.xml.gz, "
        "https://epg.example/epg_ripper_US1.xml.gz, "
        "https://epg.example/epg_ripper_UK1.xml.gz"
    )
    text = "\n".join([
        f'#EXTM3U x-tvg-url="{guides}"',
        '#EXTINF:-1 tvg-id="RTL1025TV.it" group-title="Italy",RTL 102.5',
        "https://stream.example/rtl.m3u8",
        '#EXTINF:-1 tvg-id="CinemaxHits.us@East" group-title="Movies",Cinemax Hits',
        "https://stream.example/cinemax.m3u8",
        '#EXTINF:-1 tvg-id="BBCNews.uk",BBC News',
        "https://stream.example/bbc.m3u8",
        '#EXTINF:-1,No Guide',
        "https://stream.example/none.m3u8",
    ])
    result = parse_m3u_text(text)
    assert len(result.guide_urls) == 3
    assert result.items[0].guide_url == "https://epg.example/epg_ripper_IT1.xml.gz"
    assert result.items[1].guide_url == "https://epg.example/epg_ripper_US1.xml.gz"
    assert result.items[2].guide_url == "https://epg.example/epg_ripper_UK1.xml.gz"
    assert result.items[3].guide_url is None

    # A single global guide (IPTV-org style) applies to every stream.
    single = parse_m3u_text(
        '#EXTM3U url-tvg="https://epg.example/guide.xml.gz"\n'
        '#EXTINF:-1 tvg-id="A.us",A\nhttps://stream.example/a\n'
    )
    assert single.guide_urls == ["https://epg.example/guide.xml.gz"]
    assert single.items[0].guide_url == "https://epg.example/guide.xml.gz"

    # Serialisation preserves the guide URL so round-trips keep EPG data.
    reencoded = serialize_m3u(result.items)
    assert reencoded.startswith(
        '#EXTM3U x-tvg-url="https://epg.example/epg_ripper_IT1.xml.gz,'
    )
    reparsed = parse_m3u_text(reencoded)
    assert reparsed.items[0].guide_url == result.items[0].guide_url
    assert reparsed.items[2].guide_url == result.items[2].guide_url


def test_write_and_append_items(tmp_path):
    playlist = tmp_path / "list.m3u"
    first = MediaItem.from_uri("https://example.com/one", "One")
    second = MediaItem.from_uri("https://example.com/two", "Two")
    write_m3u(playlist, [first])
    assert parse_m3u_file(playlist).items[0].uri == first.uri

    append_items(playlist, [second])
    result = parse_m3u_file(playlist)
    assert [item.title for item in result.items] == ["One", "Two"]

    fresh = tmp_path / "fresh.m3u"
    append_items(fresh, [first])
    text = fresh.read_text(encoding="utf-8")
    assert text.startswith("#EXTM3U\n")
    assert parse_m3u_text(text).items[0].uri == first.uri


def test_no_playlist_header_required():
    result = parse_m3u_text("# just a comment\nhttps://example.com/x.mp3\n")
    assert len(result.items) == 1
    assert result.items[0].uri == "https://example.com/x.mp3"
