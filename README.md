<div align="center">

<img src="aurorax/resources/icons/app_posix.png" alt="AuroraX Logo" width="80" />

# AuroraX

**Lightweight, cross-platform media player built with CustomTkinter and mpv**

[Report a Bug](../../issues/new) · [Suggest a Feature](../../issues/new)

</div>

---

A lightweight, cross-platform media player for local audio/video, playlists,
and IPTV / internet radio streams (M3U / M3U8), all in one small app.

![AuroraX YouTube Playlists tab with playlist results and live playback](docs/screenshots/youtube.png)

*AuroraX in its dark theme, browsing YouTube playlists with thumbnails,
channel names, the 1–100 result stepper, the Play all / Add / Star / Download
and Watch Later toolbar buttons, and the quality selector — with RTL 102.5
playing and the current song title in the header.*

## Features
- Clean three-column workspace: a grouped navigation sidebar (collapses to a
  compact icon rail on narrow windows), the video stage and the active section
  card, plus a compact single-row transport bar
- Local audio & video playback, with a folder browser (optional recursive scan)
- Playlists: add files, add a stream URL, or **import an M3U/M3U8 playlist**
  from a local file or a URL (IPTV lists, e.g. Free‑TV/IPTV, keep their channel
  names, logos and groups). Reorder rows with **Move Up / Down** (`Alt+↑/↓`),
  **Ctrl+Shift+↑/↓** for a selected block, or by **dragging rows**; use
  **Download all** to send every YouTube video/playlist in the working Playlist
  through the download queue; the working playlist, last played item and local
  resume position are restored on restart, and every Playlist edit is saved
  immediately so a crash or forced restart cannot bring back an older list
- **Add to Playlist** and **Star** buttons on the Radio, TV and YouTube tabs
  (and in other lists), working on the whole multi-selection, plus a themed
  right-click context menu with Add to Playlist, Star, Save for Later, Copy
  link, Download, Rename (in Downloads) and Remove
- **Mini player** (**Mini** button or `Ctrl+Shift+M`): shrink AuroraX to a
  340×230 always-on-top window centered on the screen with a compact transport
  bar, so you can keep watching while you work. Drag the window edges or pick a
  size in **Settings → Mini player** (340×230 standard, 480×320, 640×420,
  800×560 maximum, a custom size, or Restore standard) to resize within the
  modest 340×230–800×560 bounds; changes apply live in mini mode, and the chosen
  size is saved and restored on the next launch while exiting restores the
  previous normal window geometry
- **Audio-only mode**: toggle the headset button in the transport bar, the
  full-screen controls or the mini player to hide video while audio keeps
  playing; the choice stays sticky across the queue until Stop. Audio playback
  shows small fixed animated artwork or a placeholder (120 px normal, 90 px
  mini), while real cover artwork is fitted inside the player stage with black
  letterbox/pillarbox bars and rounded corners in normal, mini and full-screen
  modes, keeping the whole image visible from high-resolution cached sources so
  it stays sharp
- **Convert videos to audio**: right-click a local video in any list (Playlist,
  Folder, Recent, Favorites, Downloads, Watch Later), the currently playing
  video on the player stage, or a YouTube result → *Convert to audio…*. The
  dialog defaults to **MP3 at 192 kbps** and offers M4A (AAC), OGG (Vorbis),
  Opus, FLAC and WAV with per-format bitrates; converted files are saved to
  `<Downloads>/Audio`, source videos are never modified, and duplicate names
  get ` (2)`, ` (3)` suffixes instead of overwriting existing audio. Conversion
  runs in the background with header/Downloads progress rows (with pause,
  resume, cancel and a preserved video thumbnail), and the extracted/fetched
  artwork stays with converted audio in Downloads, lists and the player. Clear
  hints explain if `ffmpeg` (or `yt-dlp` for YouTube items) is missing or an
  input cannot be decoded
- **Up Next** queue view (**Queue** button in the header or `Q`): see upcoming
  items, jump to one, move or remove queue entries
- **Watch Later** tab for saved stream/playlist links (right-click → *Save for
  Later*), backed by the local SQLite database. Saved YouTube playlists open
  into their videos with a back button and breadcrumb so you can pick one to
  play; ordinary saved links play directly
- **YouTube downloads** to `~/Downloads/AuroraX` (configurable in Settings):
  right-click any YouTube video in **any tab** → *Download video*, choose the
  quality each time (default) or reuse the YouTube playback quality, pick
  Video + audio / Video only / Audio only with the video thumbnail, follow
  progress in the header and in persistent progress rows (batches download
  one at a time in a queue, with pause/resume and cancel controls), and
  manage saved files in the **Downloads** tab (with video thumbnails in the
  list): play, search, Open Folder, **Rename** (right-click or `F2`, keeping
  the file extension), reorder by dragging rows or with **Move Up / Down**
  (`Alt+↑/↓`, persisted per downloads folder, with a reset button for
  newest-first order), sort by **newest/oldest date, name, folder or file
  size**, Remove / Clear with confirmation, Add to Playlist and
  Star. **Download all** on YouTube playlists saves each playlist's videos
  into a subfolder named after the playlist inside the downloads folder, and
  the Downloads tab groups those files by playlist folder. Interrupted downloads are **resumable**: closing the app stops the
  active yt-dlp process while keeping its partial files in a hidden
  `.incomplete/` folder inside the download folder, saves the active + queued
  jobs in `data/download_queue.json`, and on the next launch continues the
  active video from where it stopped before carrying on with the rest of the
  queue. **Cancel** on the progress row still removes that job's partial file
  and moves to the next item; completed files are never touched, and orphaned
  temporary files are cleaned up at startup.
- **Drag & drop** media files, M3U playlists or stream URLs onto the window to
  add them to the Playlist (powered by `tkdnd`, included in the requirements);
  a Settings option chooses whether added/dropped playlists append to or
  replace the current Playlist
- A **TV** tab that loads a local M3U/M3U8 channel list (with logos and groups),
  remembers the file between runs, and shows a **Now / Next** EPG strip for the
  tuned channel; cached EPG guides are pruned at startup (older than 60 days or
  over 150 MB)
- TV and radio streams show their **current song or programme/film/series
  title** in the header, window title and TV/Radio on-air strip, using mpv's
  ICY metadata, cached XMLTV EPG guides and station metadata for RTL 102.5,
  Radio Italia and Radio Bruno; the Radio tab also lets you sort stations by
  Popular, Most votes, Bitrate or Name
- A **YouTube** tab for videos, music and **Playlists**, with a configurable
  result count per search (1–100), selectable video quality
  (360p / 480p / 720p / 1080p / Best) that can be changed while watching, and
  an optional remembered last search query (powered by `yt-dlp`, installed
  with the requirements). Playlist results show thumbnail, title, channel and
  video count; open one to drill into its videos in the same list with a
  **← Playlists** back button and breadcrumb. Playlists can be saved from the
  **Save** button, reopened from **Saved playlists** across restarts, played or
  added in full, and right-clicked → **Download all**; right-click **Copy link**
  is available on every list row. The **music-note button** beside the search
  box searches YouTube for the **currently playing radio, TV or audio track**,
  using live ICY / station metadata (so music TV channels such as RTL 102.5
  work too) and falling back to the local audio title; it shows a clear hint
  when nothing playable is on or no song metadata is available yet. Toolbar
  buttons also **Select all** results — clicking it again when every result is
  already selected deselects all, with matching tooltip and status feedback —
  **Download** the selected video(s) or
  playlist(s) and save the selection to **Watch Later**. YouTube lookups pin
  one player client per yt-dlp extraction and fall back through other clients
  within a time budget; if mpv's own lookup still hits a bot check, EDL/format
  or missing-stream error, AuroraX resolves one fresh direct stream and retries
  playback once.
- **Resume playback** for local files and YouTube videos: your position is
  saved automatically and restored when you play the item again, with a
  `4:55 / 23:40` badge in the Recent tab and a right-click *Start from
  beginning* action. Live TV/IPTV and radio are never resumed; can be turned
  off in Settings
- Recently played, kept in a small local SQLite database, with search and
  multi-select removal; Favorites supports **reordering** (Move Up/Down,
  `Alt+↑/↓`, drag rows, persisted in SQLite), **M3U export/import**, search and
  multi-select removal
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
- Shuffle / repeat (off, all, one), seek bar, volume, mute, playback speed
  (`1×` cycles 0.75×–2×), optional audio normalization (`dynaudnorm`), sleep
  timer, copy-link button, player full screen with mouse-activated auto-hiding
  controls and cursor (F11)
- Settings (volume, last folder, YouTube query/mode/quality and whether the
  last search is remembered, radio sort, playback speed, audio normalization,
  resume playback, download folder and quality mode, window size, ...)
  persisted between runs; YouTube controls and Playlist edits are saved as they
  change, not only on a clean exit

### Keyboard & mouse shortcuts

| Input | Action |
| --- | --- |
| `Space`, `← / →`, `Shift+← / →` | Play/pause, seek |
| `M`, `F` / `F11`, `Esc` | Mute, full screen, exit full screen |
| `Alt+1…9` | Switch library section |
| `Ctrl+F`, `Ctrl+A` | Focus list search, select all visible rows |
| `↑ / ↓`, `Shift+↑ / ↓` | Move selection, extend selection |
| `Ctrl / Shift + Click` | Toggle / range-select multiple rows |
| `Enter`, `Double-click` | Play selected item |
| `Delete`, `S`, `A` | Remove, star, or add selected row(s) to Playlist |
| `F2` | Rename the selected download (extension preserved) |
| Right-click | Context menu (Add, Star, Save for Later, Copy link, Download video / Download all, Convert to audio, Rename, Remove) |
| `Alt+↑ / ↓`, `Ctrl+Shift+↑ / ↓`, drag rows | Reorder the Playlist, Favorites, Downloads or Up Next queue |
| `Q` | Open the Up Next queue |
| `Ctrl+Shift+M` | Toggle the mini player |
| Drop files / links | Add media, M3U or stream URLs to the Playlist |

The `?` button in the header opens the full in-app shortcut reference.

## Install & run

Python 3.10+ is required.

```bash
# Linux (Debian/Ubuntu/Mint)
sudo apt install python3 python3-venv python3-pip libmpv2 ffmpeg   # older releases: libmpv1
./run.sh

# macOS (Homebrew Python 3.10+)
brew install mpv ffmpeg
./run.sh

# Windows
# 1. Download the latest mpv-dev-x86_64-*.7z archive (for 64-bit Windows) from
#    https://github.com/shinchiro/mpv-winbuild-cmake/releases
#    (avoid i686, aarch64, or x86_64-v3 unless your CPU supports AVX2).
# 2. Extract the .7z archive (with 7-Zip or Windows 11 Explorer) and put
#    libmpv-2.dll into the "libs" folder next to this README.
# 3. Download yt-dlp.exe from https://github.com/yt-dlp/yt-dlp/releases
#    and put it into the same "libs" folder (required by libmpv for YouTube playback).
# 4. For video-to-audio conversion, install ffmpeg from https://ffmpeg.org/
#    and make sure ffmpeg.exe is on PATH.
# 5. Run run.bat (uses the Python launcher: py -3; requires 64-bit Python).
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

![AuroraX Recent tab with resume badges](docs/screenshots/recent.png)

*The Recent tab shows `4:55 / 2:46:40` and `1:13:55 / 39:00` badges for local
files and YouTube videos that can be resumed; live TV and radio channels never
show one. Right-click a row to start it from the beginning.*

![AuroraX Settings dialog](docs/screenshots/settings.png)

*Settings uses grouped cards; the Theme control switches Dark, Light or System.*

![AuroraX in the light theme](docs/screenshots/light.png)

*AuroraX in the **Light** theme with the TV tab and a live DW broadcast; switch
between Dark, Light and System in Settings → Appearance.*

See `docs/ARCHITECTURE.md` for how the pieces fit together, and
`docs/CHANGES_EXPLAINED.md` for a beginner-friendly walkthrough of the YouTube
quality/results controls, the layout changes and the low-memory optimisations.

## License
MIT — see `LICENSE`.
