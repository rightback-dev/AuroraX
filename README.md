<div align="center">

<img src="aurorax/resources/icons/app_posix.png" alt="AuroraX logo" width="96" />

# AuroraX

**A lightweight, cross-platform media player for local media, playlists, IPTV, internet radio and YouTube — built with Python, CustomTkinter and mpv.**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/github/actions/workflow/status/rightback-dev/AuroraX/tests.yml?branch=main&style=flat-square&label=tests)](https://github.com/rightback-dev/AuroraX/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e?style=flat-square)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.1.0-2563eb?style=flat-square)](CHANGELOG.md)

[Features](#features) · [Screenshots](#screenshots) · [Install](#install--run) · [Shortcuts](#keyboard--mouse-shortcuts) · [Development](#development) · [Documentation](#documentation)

[Report a bug](https://github.com/rightback-dev/AuroraX/issues/new) · [Request a feature](https://github.com/rightback-dev/AuroraX/issues/new)

</div>

---

AuroraX brings local audio and video, M3U/M3U8 playlists, IPTV/radio streams and YouTube into one compact desktop app. It is designed to stay responsive on modest, low-RAM machines: interface lists paint only what is visible, background work backs off when memory is tight, and playback protects smooth audio while a browser or other apps are open.

![AuroraX YouTube Playlists tab with playlist results and live playback](docs/screenshots/youtube.png)

*AuroraX in its dark theme, browsing YouTube playlists with thumbnails, channel names, the 1–100 result stepper, the Play all / Add / Star / Download and Watch Later toolbar buttons, and the quality selector — with RTL 102.5 playing and the current song title in the header.*

## Highlights

| Area | What you get |
| --- | --- |
| **All-in-one playback** | Local audio/video, M3U/M3U8 playlists, IPTV channels, Radio Browser stations, direct stream URLs and YouTube videos, music or playlists. |
| **YouTube without the browser** | Search with 1–100 results, switch between 360p–1080p/Best while watching, browse and save playlists, download videos and convert them to audio. |
| **Downloads that survive restarts** | Sequential queue with pause/resume/cancel, resumable partial files, thumbnails in the Downloads tab, drag-to-reorder and sorting. |
| **TV & radio with live info** | Bundled ~1,850-channel Free-TV list, XMLTV Now/Next EPG, live song/programme titles and radio sorting. |
| **Flexible player window** | Resizable 340×230–800×560 always-on-top mini player, sticky audio-only mode, and a full-screen player with auto-hiding controls and cursor. |
| **Thoughtful on small machines** | Memory-aware mpv cache, background work that backs off under low RAM, virtualised lists and animated artwork that pauses when unfocused. |
| **Clear, modern interface** | Dark, Light and System themes, rounded cards, a collapsible navigation rail on narrow windows, and stage-fitting cover artwork with crisp cached thumbnails. |

## Features

### Playback & library

- **Local media:** Audio (`.mp3`, `.wav`, `.flac`, `.aac`, `.ogg`, `.opus`, `.m4a`) and video (`.mp4`, `.mkv`, `.avi`, `.mov`, `.webm`) played through mpv. The **Folder** tab browses local folders with an optional recursive scan.
- **Playlists:** Add files, add a stream URL with **+ Stream URL**, or import `.m3u`/`.m3u8` playlists from a file or URL. IPTV lists keep their channel names, logos and groups. Reorder rows with **Move Up / Down**, `Alt+↑/↓`, `Ctrl+Shift+↑/↓` for a selected block, or by dragging rows. Choose in Settings whether added/dropped playlists append to or replace the current Playlist.
- **Resume & Recent:** Local files and YouTube videos remember playback positions with badges such as `4:55 / 23:40` in the Recent tab. Right-click a row and choose *Start from beginning* to clear a position. Live TV/IPTV and radio are never resumed; resume can be turned off in Settings.
- **Up Next queue:** The **Queue** button or `Q` opens the upcoming items, where you can jump to an item, move it or remove it.
- **Transport controls:** Shuffle/repeat (off, all, one), seek bar, volume/mute, playback speed (`1×` cycles 0.75×–2×), optional audio normalization (`dynaudnorm`), sleep timer and copy-link action.
- **Favorites & Watch Later:** Favorites support reordering, M3U export/import, search and multi-select removal. **Watch Later** saves stream/playlist links in SQLite; saved YouTube playlists open into their videos with a back button and breadcrumb so you can pick one to play.
- **Multi-select and context menus:** Select with `Ctrl`/`Shift` click, `Shift+↑/↓` or `Ctrl+A`. Use toolbar buttons, `Delete`/`S`/`A`, or the right-click menu for **Add to Playlist**, **Star**, **Save for Later**, **Copy link**, **Download**, **Convert to audio**, **Rename** (Downloads) and **Remove**.
- **Drag & drop:** Drop media files, M3U/M3U8 playlists or stream URLs onto the window to add them (powered by `tkdnd`, included in the requirements).

### YouTube & online media

- **Search and browse:** The **YouTube** tab searches **Videos**, **Music** and **Playlists**, with a configurable 1–100 result count per search (default 20) and an optional **Remember last search** setting.
- **Quality control:** Choose **360p / 480p / 720p / 1080p / Best** (default **720p**) and change it while watching; AuroraX reloads at the new quality and keeps your position. A single yt-dlp player client is pinned per lookup with fallbacks, and a failed mpv playback is retried once with a freshly resolved direct stream.
- **Playlists:** Playlist results show a thumbnail, title, channel and video count. Open one to drill into its videos in the same list with a **← Playlists** back button and breadcrumb. Use **Play all**, **Add all**, **Save**/**Saved playlists**, and **Download all** from the row or right-click menu.
- **Current-track search:** The music-note button beside the search box builds a YouTube search from the currently playing radio, TV or audio track, using live ICY/station metadata (falling back to the local audio file title). It shows clear hints when nothing is playing or no song metadata is available yet.
- **Toolbar actions:** **Download** selected video(s)/playlist(s), save or remove selections with **Watch Later**, and use **Select all** to select every result — clicking it again when all results are selected deselects them, with matching tooltip and status text. **Copy link** is available on every list row.

### Downloads & audio conversion

- **YouTube downloads:** Right-click any YouTube video in any tab → **Download video**. Choose the quality each time (default) or reuse the YouTube playback quality, and pick **Video + audio**, **Video only** or **Audio only** with a video thumbnail preview. Downloads save to `~/Downloads/AuroraX` by default (configurable in Settings).
- **Sequential queue with progress:** Batches download one at a time in a FIFO queue. Progress appears in the header and in persistent rows in the Downloads panel, with **pause**, **resume** and **cancel** controls.
- **Resumable across restarts:** Closing AuroraX interrupts the active download but keeps its partial files in a hidden `.incomplete/` folder and saves the active plus queued jobs in `data/download_queue.json`. The next launch resumes from where it stopped before continuing the queue. **Cancel** still deletes only that job's partial files; completed files are never touched, and orphaned temporary files are cleaned up at startup.
- **Downloads tab management:** Play, search, **Open Folder**, **Rename** (right-click or `F2`, keeping the file extension), drag rows or use **Move Up / Down** to reorder, or sort by newest/oldest date, name, folder or size. Custom order is saved per downloads folder; reset restores newest-first. Also supports **Remove** / **Clear** with confirmation, **Add to Playlist** and **Star**.
- **Organized playlist downloads:** **Download all** on one or more playlists saves each playlist's videos in a sanitized folder named after the playlist inside the downloads folder. The Downloads tab scans and groups those files by folder and removes empty playlist folders after deletions.
- **Convert videos to audio:** Right-click a local video in any list (Playlist, Folder, Recent, Favorites, Downloads, Watch Later), the currently playing video on the player stage, or a YouTube result → **Convert to audio…**. The dialog defaults to **MP3 at 192 kbps** and offers **M4A (AAC)**, **OGG (Vorbis)**, **Opus**, **FLAC** and **WAV** with format-appropriate bitrates.
- **Conversion output & progress:** Files go to `<Downloads>/Audio` with collision-safe names (`Name (2).mp3`, `Name (3).mp3`, …); source videos are never modified. Conversion runs in the background with header/Downloads progress rows (pause, resume, cancel) and keeps a video-frame/logo/fetched thumbnail with the converted audio in Downloads, lists and the player. Clear hints explain when `ffmpeg` (or `yt-dlp` for YouTube items) is missing or an input cannot be decoded.

### TV, radio & IPTV

- **Bundled TV channels:** The **TV** tab loads a bundled community M3U8 list of ~1,850 Free-TV channels automatically, so a fresh clone needs no setup. Use **Open List…** for another local M3U/M3U8, and **Bundled** to return to the default. The selected list path is remembered between runs.
- **EPG guide:** Channels with XMLTV guide links show a **Now / Next** strip with the current programme/film/series title. Guides are downloaded on demand, cached under the app data folder and pruned at startup (older than 60 days or over 150 MB).
- **Internet radio:** The **Radio** tab uses Radio Browser with sorting by **Popular**, **Most votes**, **Bitrate** or **Name**, persisted in settings, and falls back to a built-in station list when offline.
- **Live now-playing metadata:** TV and radio streams show their current song or programme title in the header, window title, TV/Radio on-air strip and full-screen overlay, using mpv ICY metadata, cached EPG guides and station metadata providers.
- **Bundled list disclaimer:** The bundled stream URLs and channel logos are maintained by third parties and may be geo-restricted or expire; they are included as-is without warranty. See [`aurorax/resources/playlists/README.md`](aurorax/resources/playlists/README.md) for details.

### Interface, themes & performance

- **Workspace layout:** A calm three-column workspace with a grouped sidebar (**Library** and **Live & Online**), the video stage and the active section card, plus a compact single-row transport bar. On narrow windows the sidebar collapses to a 64 px icon rail.
- **Theme modes:** **Dark** (default), **Light** and **System** (follows the desktop appearance) are selectable in **Settings → Appearance** and apply immediately without restarting playback. Colours, rounded cards and dialogs re-tint live.
- **Cover artwork & thumbnails:** Real cover artwork is fitted inside the whole player stage with rounded corners. Aspect ratio is preserved like video playback: 16:9 thumbnails fill a 16:9 full screen and sit centred with black letterbox/pillarbox bars on differently shaped normal/mini stages, so nothing is cropped. Remote images are cached at up to 1280 px and YouTube thumbnails request the sharpest available size first (`maxresdefault` → `hq720` → `sddefault` → `hqdefault` → `mqdefault`), skipping tiny placeholders. Audio-only fallback GIFs and no-cover placeholders keep small fixed sizes (120 px normal/full-screen, 90 px mini).
- **Mini player:** Toggle with **Mini** or `Ctrl+Shift+M` for an always-on-top 340×230 window centred on screen with a docked compact transport bar. Drag edges/corners or choose a size in **Settings → Mini player** (340×230 standard, 480×320, 640×420, 800×560 maximum, custom width×height or **Restore 340×230**) within the 340×230–800×560 bounds. Changes apply live while mini mode is open, the chosen size is saved for the next launch, and exiting restores the normal window geometry.
- **Audio-only mode:** Toggle the headset button in the transport bar, full-screen controls or mini player to hide video while audio keeps playing (`vid=no` / `vid=auto`) without reloading or changing position/history/downloads. The choice stays sticky across the queue, quality reloads and YouTube retries until Stop, queue end or a playback error, and is never written to settings.
- **Full-screen player:** `F`/`F11` or double-clicking the video stage hides app chrome for an immersive view. Mouse movement wakes auto-hiding transport controls; the controls and cursor hide together after inactivity, and `Esc` exits full screen.
- **Low-memory behaviour:** mpv runs with a modest cache (32 MB forward + 8 MB back buffer normally; 16 MB + 4 MB when free RAM is below 1 GB) and a deeper audio buffer. Background logo downloads and stream prefetch back off automatically when memory is low; lists only paint visible rows, logo caches are bounded and pruned, and decorative animation pauses when another window has focus.

### Settings & persistence

- **Settings:** Volume, last folder, YouTube query/mode/quality/result count and whether the last search is remembered, radio sort, playback speed, audio normalization, resume playback, download folder and quality mode, theme mode, window/mini-player size and more.
- **Saved as you go:** Settings are validated and clamped field-by-field and persisted between runs; a corrupt settings file is moved aside as `settings.json.bak`. YouTube controls and Playlist edits are saved immediately as they change, and the working Playlist, last played item and local resume position are restored on restart.
- **About & hints:** The Settings About section shows the version, licence and GitHub link, with helpful hints when `yt-dlp` is missing or YouTube support is switched off.

## Supported media

| Media | Support |
| --- | --- |
| **Audio** | `.mp3`, `.wav`, `.flac`, `.aac`, `.ogg`, `.opus`, `.m4a` |
| **Video** | `.mp4`, `.mkv`, `.avi`, `.mov`, `.webm` |
| **Playlists** | `.m3u`, `.m3u8` local files or URLs |
| **Streams** | IPTV/HLS stream URLs, Radio Browser stations, YouTube videos, music and playlists |

## Screenshots

| Recent & resume | Settings |
| :---: | :---: |
| ![AuroraX Recent tab with resume badges](docs/screenshots/recent.png) | ![AuroraX Settings dialog](docs/screenshots/settings.png) |
| **Recent** shows `4:55 / 2:46:40` and `1:13:55 / 39:00` resume badges for local files and YouTube videos; live TV and radio never show one. Right-click a row to start from the beginning. | **Settings** uses grouped cards; the Appearance → Theme control switches Dark, Light or System immediately. |

![AuroraX in the light theme](docs/screenshots/light.png)

*AuroraX in the **Light** theme with the TV tab and a live DW broadcast; switch between Dark, Light and System in Settings → Appearance.*

## Install & run

**Requirements:** Python 3.10+, Tkinter (usually bundled with Python; install `python3-tk` on Debian/Ubuntu), and **mpv/libmpv**. **`yt-dlp`** is included in the Python requirements and is needed for YouTube; **`ffmpeg`** enables video-to-audio conversion and is used by yt-dlp when streams need merging.

### Linux (Debian/Ubuntu/Mint)

```bash
sudo apt install python3 python3-venv python3-pip python3-tk libmpv2 ffmpeg
./run.sh
```

Older releases use `libmpv1` instead of `libmpv2`.

### macOS

Requires Homebrew Python 3.10+ with Tk support, plus mpv and ffmpeg:

```bash
brew install mpv ffmpeg
./run.sh
```

### Windows

1. Download the latest `mpv-dev-x86_64-*.7z` archive from [shinchiro/mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake/releases) (avoid `i686`, `aarch64`, or `x86_64-v3` unless your CPU supports AVX2).
2. Extract `libmpv-2.dll` into the `libs` folder next to this README.
3. Download `yt-dlp.exe` from the [yt-dlp releases](https://github.com/yt-dlp/yt-dlp/releases) and place it in the same `libs` folder (required by libmpv for YouTube playback).
4. Install [ffmpeg](https://ffmpeg.org/) and make sure `ffmpeg.exe` is on your `PATH` for video-to-audio conversion.
5. Run `run.bat` (uses the Python launcher `py -3`; requires 64-bit Python).

### How the launchers work

`run.sh` and `run.bat` create a local virtual environment (`.venv`), install `requirements.txt` (which includes `yt-dlp`), repair an existing `.venv` that is missing dependencies, and start the app. To set it up manually instead:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m aurorax
```

After installation you can also launch with `python -m aurorax` (or the `aurorax` console script when the package is installed).

## Keyboard & mouse shortcuts

| Input | Action |
| --- | --- |
| `Space` | Play / pause |
| `← / →`, `Shift + ← / →` | Seek backward/forward, long seek |
| `Ctrl + ↑ / ↓` | Volume up / down |
| `M` | Mute / unmute |
| `F` / `F11`, `Esc` | Toggle full screen, exit full screen |
| `Double-click` video stage | Toggle full screen |
| `Alt + 1…9` | Switch library section |
| `Ctrl + F` | Focus the list search box |
| `↑ / ↓`, `Shift + ↑ / ↓` | Move selection, extend selection |
| `Ctrl / Shift + Click`, `Ctrl + A` | Toggle/range-select multiple rows, select all visible items |
| `Enter`, `Double-click` row | Play selected item |
| `Delete` | Remove selected item(s) |
| `S` / `A` | Star / add selected item(s) to Playlist |
| `F2` | Rename the selected download (extension preserved) |
| Right-click | Context menu (Add, Star, Save for Later, Copy link, Download video / Download all, Convert to audio, Rename, Remove) |
| `Alt + ↑ / ↓`, `Ctrl + Shift + ↑ / ↓`, drag rows | Reorder rows in Playlist, Favorites, Downloads or Up Next |
| `Q` | Open the Up Next queue |
| `Ctrl + Shift + M` | Toggle the mini player |
| Drop files / links | Add media, M3U or stream URLs to the Playlist |

The `?` button in the header opens the full in-app shortcut reference, and hovering list rows shows full-title tooltips when text is truncated.

## Environment variables

| Variable | Effect |
| --- | --- |
| `AURORAX_HOME` | Keeps **all** writable app data in one folder: `<path>/config`, `<path>/data`, `<path>/logs`, and default downloads in `<path>/Downloads/AuroraX`. Handy for isolated profiles, portable setups and tests. |
| `AURORAX_DEBUG` | Enables DEBUG logging. Otherwise AuroraX logs at INFO to stderr and a rotating `logs/aurorax.log` in the app log folder. |

Example: run an isolated copy without touching your normal settings, history or downloads:

```bash
AURORAX_HOME=/tmp/aurorax-profile python -m aurorax
```

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # unit tests + real-libmpv engine check (GUI test skips without a display)
xvfb-run -a pytest          # Linux: also runs full-app smoke tests in tests/test_integration.py
ruff check aurorax tests    # lint
```

`requirements-dev.txt` includes the runtime requirements plus `pytest` and `ruff`. The GitHub Actions workflow in [`.github/workflows/tests.yml`](.github/workflows/tests.yml) runs lint and the full suite (under Xvfb with `libmpv2`) on Python 3.10 and 3.12.

### Project structure

| Path | Responsibility |
| --- | --- |
| `aurorax/core/` | Pure, testable logic: models, playback queue, metadata titling, EPG parsing, formatting, sorting and country helpers — no Tkinter, mpv or I/O. |
| `aurorax/engine/` | The mpv playback backend behind the `MediaEngine` protocol (`mpv_engine.py` is the only module importing `mpv`). |
| `aurorax/services/` | `PlayerController`, yt-dlp integration, downloads, video-to-audio conversion, TV/radio/EPG, logos and thumbnails. |
| `aurorax/storage/` | Defensive settings and SQLite history/favorites plus persisted playlist, queue and download-order state. |
| `aurorax/ui/` | CustomTkinter app shell, panels, dialogs, Canvas media list, video stage, video/audio widgets and themes. |
| `tests/` | Unit tests plus real-libmpv and full-app integration tests. |

For the full code map and invariants, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); for a beginner-friendly plain-language walkthrough, see [`docs/CHANGES_EXPLAINED.md`](docs/CHANGES_EXPLAINED.md).

## Troubleshooting

| Problem | Fix |
| --- | --- |
| App reports `libmpv` is missing | Install `libmpv2` (or older `libmpv1`) / `mpv` for your OS, or place `libmpv-2.dll` in `libs/` on Windows. |
| YouTube search or playback fails | Make sure `yt-dlp` is installed (`yt-dlp.exe` in `libs/` on Windows) and YouTube support is enabled in Settings. Check the log for details. |
| Video-to-audio conversion is unavailable | Install `ffmpeg` and ensure it is on your `PATH`, then restart AuroraX. |
| GUI tests are skipped | They need a display. On Linux run `xvfb-run -a pytest`; headless unit tests still run with plain `pytest`. |
| Need clean settings or logs | Set `AURORAX_HOME` to an empty folder for an isolated profile, or enable `AURORAX_DEBUG=1` for verbose logging. |

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — architecture map, module responsibilities and invariants.
- [`docs/CHANGES_EXPLAINED.md`](docs/CHANGES_EXPLAINED.md) — beginner-friendly explanation of the features, layout changes and low-memory optimisations.
- [`CHANGELOG.md`](CHANGELOG.md) — notable changes and release history.
- [`aurorax/resources/playlists/README.md`](aurorax/resources/playlists/README.md) — bundled Free-TV playlist details and disclaimer.
- [`LICENSE`](LICENSE) — MIT licence.

## License

MIT © RC_PROGRAMS — see [`LICENSE`](LICENSE).
