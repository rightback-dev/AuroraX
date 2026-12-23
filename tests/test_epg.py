"""XMLTV parsing, EPG selection and the cached EPG service."""
from __future__ import annotations

import gzip
import os
from datetime import datetime, timezone

from aurorax.core.epg import (
    Programme,
    current_programme,
    lookup_schedule,
    match_channel_id,
    next_programme,
    parse_xmltv,
    parse_xmltv_document,
    parse_xmltv_time,
)
from aurorax.core.models import MediaItem
from aurorax.services.epg import EpgService, canonical_guide_url


def xmltv_time(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y%m%d%H%M%S +0000")


def sample_guide(now: float) -> str:
    earlier = now - 3600
    end = now + 3600
    later = now + 7200
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<tv date="20261221">
  <channel id="CinemaxHits.us@East"><display-name>Cinemax Hits</display-name></channel>
  <channel id="TVOne.us"><display-name>TV One</display-name></channel>
  <programme start="{xmltv_time(earlier)}" stop="{xmltv_time(end)}" channel="CinemaxHits.us@East">
    <title lang="en">The Judge</title>
    <desc>A lawyer returns home.</desc>
    <category>movie</category>
  </programme>
  <programme start="{xmltv_time(end)}" stop="{xmltv_time(later)}" channel="CinemaxHits.us@East">
    <title>The Lobster</title>
    <category>Movie</category>
  </programme>
  <programme start="{xmltv_time(earlier)}" stop="{xmltv_time(end - 1800)}" channel="TVOne.us">
    <title>News at Six</title>
    <sub-title>Evening Edition</sub-title>
    <category>news</category>
  </programme>
  <programme start="{xmltv_time(end - 1800)}" stop="{xmltv_time(end + 1800)}" channel="TVOne.us">
    <title>News at Six</title>
    <sub-title>Evening Edition</sub-title>
    <category>news</category>
  </programme>
  <programme start="{xmltv_time(now - 72 * 3600)}" stop="{xmltv_time(now - 60 * 3600)}" channel="TVOne.us">
    <title>Too Old To Keep</title>
  </programme>
</tv>"""


def test_parse_xmltv_time_handles_offsets_and_invalid_values():
    assert parse_xmltv_time("20261221150000 +0000") == parse_xmltv_time("20261221150000")
    assert parse_xmltv_time("20261221160000 +0100") == parse_xmltv_time("20261221150000 +0000")
    assert parse_xmltv_time("20261221100000 -0500") == parse_xmltv_time("20261221150000 +0000")
    assert parse_xmltv_time("202612211500") == parse_xmltv_time("20261221150000 +0000")
    assert parse_xmltv_time("") is None
    assert parse_xmltv_time("not-a-date") is None
    assert parse_xmltv_time("20261399999999") is None


def test_parse_xmltv_filters_window_dedupes_and_reads_metadata():
    now = 1_800_000_000.0
    schedule = parse_xmltv(sample_guide(now).encode("utf-8"), now=now)
    assert set(schedule) == {"CinemaxHits.us@East", "TVOne.us"}
    cinemax = schedule["CinemaxHits.us@East"]
    assert [p.title for p in cinemax] == ["The Judge", "The Lobster"]
    assert cinemax[0].is_movie and cinemax[1].is_movie
    assert cinemax[0].display_title == "The Judge"
    assert [p.title for p in schedule["TVOne.us"]] == ["News at Six", "News at Six"]
    assert schedule["TVOne.us"][0].display_title == "News at Six - Evening Edition"
    assert schedule["TVOne.us"][0].category == "news"

    # Gzip data is decompressed transparently, and channel filtering works.
    gz = gzip.compress(sample_guide(now).encode("utf-8"))
    filtered = parse_xmltv(gz, channel_ids={"CinemaxHits.us@East"}, now=now)
    assert list(filtered) == ["CinemaxHits.us@East"]

    # Malformed XML never raises from EPG parsing.
    assert parse_xmltv(b"<tv><programme", now=now) == {}


def test_current_programme_selection_and_channel_id_fallbacks():
    now = 1_800_000_000.0
    schedule = parse_xmltv(sample_guide(now).encode("utf-8"), now=now)
    cinemax = schedule["CinemaxHits.us@East"]
    active = current_programme(cinemax, now)
    assert active is not None and active.title == "The Judge"

    # At the exact boundary the next programme takes over.
    end = cinemax[0].stop
    assert current_programme(cinemax, end).title == "The Lobster"
    assert current_programme(cinemax, end + 10000) is None

    # Overlapping entries: the one that started last wins.
    overlapping = (
        Programme("c", 0.0, 100.0, "Long Show"),
        Programme("c", 50.0, 80.0, "Short Show"),
    )
    assert current_programme(overlapping, 60.0).title == "Short Show"

    assert lookup_schedule(schedule, "CinemaxHits.us@East") == cinemax
    # tvg-id variants from playlists (region suffix / case) still resolve.
    assert lookup_schedule(schedule, "CinemaxHits.us@East@HD") == cinemax
    assert lookup_schedule(schedule, "cinemaxhits.us@east") == cinemax
    assert lookup_schedule(schedule, "Missing.us") == ()
    assert lookup_schedule(schedule, "") == ()


def test_next_programme_selects_earliest_upcoming():
    now = 1_795_000_000.0
    schedule = parse_xmltv(sample_guide(now).encode("utf-8"), now=now)
    programmes = schedule["CinemaxHits.us@East"]
    assert current_programme(programmes, now).title == "The Judge"
    assert next_programme(programmes, now).title == "The Lobster"
    assert next_programme(programmes, now + 10_000) is None


def test_epg_service_lookup_with_next(tmp_path):
    now = 1_795_000_000.0
    data = sample_guide(now).encode("utf-8")
    service = EpgService(
        tmp_path, clock=lambda: now, fetch_bytes=lambda _url: data,
    )
    item = MediaItem.from_uri(
        "https://tv.example/live", "Cinemax Hits",
        tvg_id="CinemaxHits.us@East", guide_url="https://guide.example/us.xml.gz",
    )
    current, upcoming = service.lookup_with_next(item)
    assert current.title == "The Judge"
    assert upcoming.title == "The Lobster"


def test_epg_service_caches_and_uses_fresh_programme(tmp_path):
    now = 1_800_000_000.0
    clock = [now]
    downloads: list[str] = []

    def fetch(url: str) -> bytes:
        downloads.append(url)
        return gzip.compress(sample_guide(now).encode("utf-8"))

    service = EpgService(tmp_path / "epg", clock=lambda: clock[0], fetch_bytes=fetch)
    item = MediaItem.from_uri(
        "https://tv.example/cinemax", "Cinemax Hits", tvg_id="CinemaxHits.us@East",
        guide_url="https://guide.example/us.xml.gz",
    )
    programme = service.lookup(item)
    assert programme is not None and programme.title == "The Judge"
    assert downloads == ["https://guide.example/us.xml.gz"]
    cache_files = list((tmp_path / "epg").iterdir())
    assert len(cache_files) == 1

    # Repeated lookups hit the in-memory schedule, not the network.
    clock[0] = now + 60
    assert service.lookup(item).title == "The Judge"
    assert len(downloads) == 1

    # A fresh service reuses the disk cache.
    second = EpgService(tmp_path / "epg", clock=lambda: clock[0], fetch_bytes=fetch)
    assert second.lookup(item).title == "The Judge"
    assert len(downloads) == 1

    # Advancing past the programme boundary returns the next show from the
    # same cached schedule (no new download).
    clock[0] = programme.stop + 10
    assert second.lookup(item).title == "The Lobster"
    assert len(downloads) == 1

    # Missing guide/channel data is simply "no programme".
    no_guide = MediaItem.from_uri("https://tv.example/x", "X", tvg_id="X.us")
    assert service.lookup(no_guide) is None
    wrong_channel = MediaItem.from_uri(
        "https://tv.example/x", "X", tvg_id="Unknown.us",
        guide_url="https://guide.example/us.xml.gz",
    )
    assert service.lookup(wrong_channel) is None
    # Scanning the cached file for an unknown channel does not re-download it.
    assert len(downloads) == 1

    # A second channel on the same cached guide is added lazily, still with no
    # extra download, and the original channel keeps working.
    tv_one = MediaItem.from_uri(
        "https://tv.example/one", "TV One", tvg_id="TVOne.us",
        guide_url="https://guide.example/us.xml.gz",
    )
    assert second.lookup(tv_one).title == "News at Six"
    assert second.lookup(item).title == "The Lobster"
    assert len(downloads) == 1


def test_channel_id_normalization_handles_punctuation_quality_and_aliases():
    now = 1_800_000_000.0
    start, stop = xmltv_time(now - 600), xmltv_time(now + 1800)

    def channel(channel_id: str, display: str, title: str, category: str = "") -> str:
        return (
            f'  <channel id="{channel_id}"><display-name>{display}</display-name></channel>\n'
            f'  <programme start="{start}" stop="{stop}" channel="{channel_id}">'
            f'<title>{title}</title>'
            + (f"<category>{category}</category>" if category else "")
            + "</programme>\n"
        )

    guide = "<tv>\n" + "".join([
        channel("Rete.4.it", "Rete 4", "Rete Quattro Film", "movie"),
        channel("LA7.HD.it", "LA7 HD", "La7 News"),
        channel("cielo.it", "cielo", "Cielo Show"),
        channel("Boing.it", "Boing", "Boing Cartoon"),
        channel("Giallo.TV.it", "Giallo TV", "Giallo Crime"),
        channel("Sky.Uno.it", "Sky Uno", "Sky Uno Show"),
        channel("Sky.Uno.+.it", "Sky Uno +", "Sky Uno Plus Show"),
        channel("CNN.HD.us2", "CNN HD", "CNN Tonight"),
        channel("CBC.Toronto.HD.ca2", "CBC Toronto HD", "CBC Movie"),
    ]) + "</tv>"
    data = gzip.compress(guide.encode("utf-8"))

    schedule = parse_xmltv(data, now=now)
    expected = {
        "Rete4.it": ("Rete.4.it", "Rete Quattro Film"),
        "La7.it": ("LA7.HD.it", "La7 News"),
        "CieloTV.it": ("cielo.it", "Cielo Show"),
        "BoingItaly.it": ("Boing.it", "Boing Cartoon"),
        "Giallo.it": ("Giallo.TV.it", "Giallo Crime"),
        "CNN.us": ("CNN.HD.us2", "CNN Tonight"),
        "SkyUno.it": ("Sky.Uno.it", "Sky Uno Show"),
        "SkyUno+.it": ("Sky.Uno.+.it", "Sky Uno Plus Show"),
    }
    for wanted, (guide_id, title) in expected.items():
        programmes = lookup_schedule(schedule, wanted)
        assert programmes, wanted
        assert programmes[0].channel == guide_id
        assert programmes[0].title == title

    # Quality-tag variants and loudness markers in playlist ids still match.
    assert lookup_schedule(schedule, "Rete.4.HD.it")[0].channel == "Rete.4.it"
    assert lookup_schedule(schedule, "LA7.it")[0].channel == "LA7.HD.it"
    # A timeshift channel must not resolve to its non-timeshift sibling.
    assert lookup_schedule(schedule, "SkyUno+.it")[0].channel == "Sky.Uno.+.it"
    assert lookup_schedule(schedule, "SkyUno.it")[0].channel == "Sky.Uno.it"

    # Channel filtering uses the same canonical matching and keeps the guide's
    # own channel id in the resulting schedule.
    filtered = parse_xmltv(data, channel_ids={"Rete4.it"}, now=now)
    assert list(filtered) == ["Rete.4.it"]


def test_title_fallback_resolves_mismatched_guide_ids_without_false_matches():
    now = 1_800_000_000.0
    start, stop = xmltv_time(now - 600), xmltv_time(now + 1800)
    guide = f"""<tv>
  <channel id="CBC.Toronto.HD.ca2"><display-name>CBC Toronto HD</display-name></channel>
  <channel id="Rai.1.HD.it"><display-name>Rai 1 HD</display-name></channel>
  <channel id="Sky.Sport.4K.it"><display-name>Sky Sport 4K</display-name></channel>
  <programme start="{start}" stop="{stop}" channel="CBC.Toronto.HD.ca2">
    <title>CBC Movie</title><category>movie</category>
  </programme>
  <programme start="{start}" stop="{stop}" channel="Rai.1.HD.it">
    <title>Rai Show</title>
  </programme>
  <programme start="{start}" stop="{stop}" channel="Sky.Sport.4K.it">
    <title>Sky Match</title>
  </programme>
</tv>"""
    schedule, channels = parse_xmltv_document(guide.encode("utf-8"), now=now)
    assert set(schedule) == {"CBC.Toronto.HD.ca2", "Rai.1.HD.it", "Sky.Sport.4K.it"}

    assert match_channel_id(channels, "CBCTDT.ca", "CBC Toronto") == "CBC.Toronto.HD.ca2"
    # "4K" is part of a channel name, not a droppable quality tag: Rai 4K must
    # not fall back to Rai 1, while Sky Sport 4K still resolves by id.
    assert match_channel_id(channels, "Rai4K.it", "Rai 4K") == "Rai4K.it"
    assert lookup_schedule(schedule, "SkySport4K.it")[0].title == "Sky Match"


def test_epg_service_normalizes_stale_guide_url_and_uses_title_fallback(tmp_path):
    now = 1_800_000_000.0
    start, stop = xmltv_time(now - 600), xmltv_time(now + 1800)
    data = gzip.compress(f"""<tv>
  <channel id="CBC.Toronto.HD.ca2"><display-name>CBC Toronto HD</display-name></channel>
  <programme start="{start}" stop="{stop}" channel="CBC.Toronto.HD.ca2">
    <title>CBC Movie</title><category>movie</category>
  </programme>
</tv>""".encode("utf-8"))
    downloads: list[str] = []

    def fetch(url: str) -> bytes:
        downloads.append(url)
        return data

    service = EpgService(tmp_path / "epg", clock=lambda: now, fetch_bytes=fetch)
    item = MediaItem.from_uri(
        "https://tv.example/cbc", "CBC Toronto", tvg_id="CBCTDT.ca",
        guide_url="https://epgshare01.online/epgshare01/epg_ripper_CA1.xml.gz",
    )
    programme = service.lookup(item)
    assert programme is not None and programme.title == "CBC Movie"
    assert downloads == ["https://epgshare01.online/epgshare01/epg_ripper_CA2.xml.gz"]

    # A single-guide item without tvg-id can still resolve by channel title.
    title_only = MediaItem.from_uri(
        "https://tv.example/cbc2", "CBC Toronto",
        guide_url="https://epgshare01.online/epgshare01/epg_ripper_CA1.xml.gz",
    )
    assert service.lookup(title_only).title == "CBC Movie"
    assert len(downloads) == 1
    assert canonical_guide_url("https://x/epg_ripper_US1.xml.gz?token=1") == (
        "https://x/epg_ripper_US2.xml.gz?token=1"
    )
    assert canonical_guide_url("https://x/custom.xml.gz") == "https://x/custom.xml.gz"


def test_epg_cache_prune_removes_old_files_and_keeps_fresh(tmp_path):
    now = 1_795_000_000.0
    old = tmp_path / "old.epg"
    fresh = tmp_path / "fresh.epg"
    other = tmp_path / "readme.txt"
    old.write_bytes(b"x" * 1000)
    fresh.write_bytes(b"y" * 500)
    other.write_bytes(b"z" * 200)
    os.utime(old, (now - 100 * 86_400, now - 100 * 86_400))
    os.utime(fresh, (now - 60, now - 60))

    service = EpgService(tmp_path, clock=lambda: now)
    removed, freed = service.prune_cache()
    assert removed == 1
    assert freed == 1000
    assert not old.exists()
    assert fresh.exists()
    assert other.exists()


def test_epg_cache_prune_respects_size_limit_and_grace(tmp_path):
    now = 1_795_000_000.0
    newest, middle, oldest = (
        tmp_path / "new.epg", tmp_path / "mid.epg", tmp_path / "old.epg",
    )
    for path, size in ((newest, 300), (middle, 400), (oldest, 500)):
        path.write_bytes(b"x" * size)
    os.utime(oldest, (now - 10 * 86_400, now - 10 * 86_400))
    os.utime(middle, (now - 5 * 86_400, now - 5 * 86_400))
    os.utime(newest, (now - 30, now - 30))  # inside grace period

    service = EpgService(tmp_path, clock=lambda: now)
    removed, freed = service.prune_cache(max_age_days=365, max_bytes=500)
    assert (removed, freed) == (2, 900)
    assert not oldest.exists()
    assert not middle.exists()
    assert newest.exists()  # inside the grace period


def test_epg_service_ttl_refresh_and_stale_fallback(tmp_path):
    now = 1_800_000_000.0
    clock = [now]
    calls = {"count": 0}

    def fetch(url: str) -> bytes:
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("offline")
        return sample_guide(now).encode("utf-8")

    service = EpgService(
        tmp_path / "epg", ttl=600, clock=lambda: clock[0], fetch_bytes=fetch,
    )
    item = MediaItem.from_uri(
        "https://tv.example/cinemax", "Cinemax Hits", tvg_id="CinemaxHits.us@East",
        guide_url="https://guide.example/us.xml.gz",
    )
    assert service.lookup(item).title == "The Judge"

    # Past the TTL the service tries to refresh, and falls back to the stale
    # cache when the network is down.
    clock[0] = now + 700
    service._schedules.clear()
    assert service.lookup(item).title == "The Judge"
    assert calls["count"] == 2
    # The stale fallback is retried after the failure backoff, not on every tick.
    assert service.lookup(item).title == "The Judge"
    assert calls["count"] == 2

    clock[0] = now + 700 + 301
    service._schedules.clear()
    assert service.lookup(item).title == "The Judge"
    assert calls["count"] == 3
