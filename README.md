# AuroraX Player

A lightweight, cross-platform media player built with **CustomTkinter** and
**mpv** (via `python-mpv`): local audio/video, playlists, and IPTV / internet
radio streams (M3U / M3U8), all in one small app.

![AuroraX YouTube tab with results, result count and quality controls](docs/screenshots/youtube.png)

*AuroraX in its dark theme, with sample YouTube results, the 1–100 result
stepper and the quality selector. Screenshots use demo data.*

## Features
- Clean three-column workspace: a grouped navigation sidebar (collapses to a
  compact icon rail on narrow windows), the video stage and the active section
  card, plus a compact single-row transport bar
- Local audio & video playback, with a folder browser (optional recursive scan)
- Playlists: add files, add a single stream URL, or **import an M3U/M3U8
  playlist** from a local file or a URL (IPTV lists, e.g. Free‑TV/IPTV, keep
  their channel names, logos and groups)
- A **TV** tab that loads a local M3U/M3U8 channel list (with logos and groups)
  and remembers the file between runs
- TV and radio streams show their **current song or programme/film/series
  title** in the header, window title and TV/Radio on-air strip, using mpv's
  ICY metadata, cached XMLTV EPG guides and station metadata for RTL 102.5,
  Radio Italia and Radio Bruno
- A **YouTube** tab for videos, music and live streams, with a configurable
  result count per search (1–100), selectable video quality
  (360p / 480p / 720p / 1080p / Best) that can be changed while watching, and
  a remembered last search query (powered by `yt-dlp`, installed with the
  requirements)
- Recently played, kept in a small local SQLite database, with search and
  remove-one-row actions; Favorites has the same search and row actions
- **Theme modes**: Dark (default), Light, or **System** to follow the desktop
  appearance, selectable in Settings → Appearance and applied immediately
  without restarting playback. The palette uses calm slate surfaces with a
  restrained blue accent; buttons and lists restyle live with the theme
- Settings with an About section (version, licence and GitHub link) and
  helpful hints when `yt-dlp` is missing or YouTube support is switched off
- Tuned for low-RAM machines: playback keeps a modest mpv cache and a deeper
  audio buffer (fewer dropouts while a browser is open), background prefetch
  and logo downloads back off when free RAM is low, decorative animation pauses
  when another app has focus, and lists only paint visible rows
- Shuffle / repeat (off, all, one), seek bar, volume, mute, sleep timer,
  copy-link button, player full screen with mouse-activated auto-hiding controls (F11)
- Settings (volume, last folder, YouTube query/mode/quality, window size, ...)
  persisted between runs

## Install & run

Python 3.10+ is required.

```bash
# Linux (Debian/Ubuntu/Mint)
sudo apt install python3 python3-venv python3-pip libmpv2   # older releases: libmpv1
./run.sh

# macOS (Homebrew Python 3.10+)
brew install mpv
./run.sh

# Windows
# 1. Download the latest mpv-dev-x86_64-*.7z archive (for 64-bit Windows) from
#    https://github.com/shinchiro/mpv-winbuild-cmake/releases
#    (avoid i686, aarch64, or x86_64-v3 unless your CPU supports AVX2).
# 2. Extract the .7z archive (with 7-Zip or Windows 11 Explorer) and put
#    libmpv-2.dll into the "libs" folder next to this README.
# 3. Download yt-dlp.exe from https://github.com/yt-dlp/yt-dlp/releases
#    and put it into the same "libs" folder (required by libmpv for YouTube playback).
# 4. Run run.bat (uses the Python launcher: py -3; requires 64-bit Python).
```

`run.sh` / `run.bat` create a local virtual environment (`.venv`), install
`requirements.txt` (including `yt-dlp` for YouTube), and start the app; they
also repair an existing `.venv` that is missing dependencies. To do it by hand
instead:

```bash
python3 -m venv .venv && source .venv/bin/activate   # .venv\Scripts\activate on Windows
pip install -r requirements.txt
python -m aurorax
```

## Adding an IPTV playlist

### Bundled TV channels

A community M3U8 list with ~1,850 channels ships at
`aurorax/resources/playlists/freetv.m3u8` and is loaded automatically by the **TV**
tab, so a fresh clone needs no setup. Use **Bundled** in that tab to return to it
after opening another list. The bundled list carries XMLTV guide links for
channels that have EPG data; guides are downloaded on demand and cached under
the app's data folder. See `aurorax/resources/playlists/README.md` for
file details, usage notes and disclaimer.

In the **Playlist** tab, click **Import…**, then either browse for a local
`.m3u`/`.m3u8` file or paste a playlist URL. A single channel's stream URL
(e.g. an `index.m3u8` link) can be added directly with **+ Stream URL** — it
doesn't need to be imported as a playlist.

## Development

```bash
pip install -r requirements-dev.txt
pytest                      # unit tests + real-libmpv engine check (GUI test skips without a display)
xvfb-run -a pytest          # Linux: also runs the full-app smoke tests in tests/test_integration.py
ruff check aurorax tests    # lint (ruff is included in requirements-dev.txt)
```

The GitHub Actions workflow in `.github/workflows/tests.yml` runs lint and the
full suite (on `xvfb` with `libmpv2`) for Python 3.10 and 3.12. See
`CHANGELOG.md` for notable changes.

![AuroraX Settings dialog](docs/screenshots/settings.png)

*Settings uses grouped cards; the Theme control switches Dark, Light or System.*

![AuroraX in the light theme](docs/screenshots/light.png)

*AuroraX in the **Light** theme; switch between Dark, Light and System in
Settings → Appearance.*

See `docs/ARCHITECTURE.md` for how the pieces fit together, and
`docs/CHANGES_EXPLAINED.md` for a beginner-friendly walkthrough of the YouTube
quality/results controls, the layout changes and the low-memory optimisations.

## License
MIT — see `LICENSE`.
