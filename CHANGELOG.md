# Changelog

All notable changes to AuroraX (project name `aurorax-player`) are recorded
here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-21

### Added
- YouTube **Quality** selector (360p, 480p, 720p, 1080p, Best) on the YouTube
  tab and in Settings. Changing it while a YouTube video is playing reloads
  that video at the new quality and resumes from the previous position.
- YouTube **results per search** control (1–100) with a stepper, validated
  entry and matching Settings option.
- Remembered last YouTube search query between runs.
- **Theme modes** (Dark / Light / System) in Settings → Appearance, with a
  new light palette, immediate live re-theming (no restart) and persisted
  choice. Dark remains the default; System follows the desktop appearance.
- **Remove** action for individual rows in the Recent panel (Favourites already
  had one), alongside the existing search boxes in both panels.
- **About** section in Settings showing the app version, licence and a link to
  the GitHub repository.
- Helpful YouTube status hints when `yt-dlp` is missing or YouTube support is
  switched off.
- Live **now-playing metadata** for TV and radio streams: mpv ICY metadata
  plus XMLTV EPG programme/film/series titles (cached guides, canonical
  channel-id matching, stale epgshare URL remapping and title fallback) and
  station providers for RTL 102.5, Radio Italia and Radio Bruno TV/radio.
- M3U/M3U8 playlists keep `x-tvg-url`/`url-tvg` guide links on each channel,
  persistence stores the guide link in history schema v3 across replays and
  favourites, and the bundled TV playlist uses current guide URLs.
- Unit and integration test suite under `tests/`: pure core logic, queue,
  settings, M3U, SQLite history, mocked `yt-dlp`, low-memory helpers, controller
  regression tests with a fake engine, optional real-libmpv engine check and
  full-app smoke tests.
- GitHub Actions CI workflow (`.github/workflows/tests.yml`) running lint and
  the full test suite under Xvfb on Python 3.10 and 3.12.
- Ruff configuration and `CHANGELOG.md`.

### Changed
- **Interface redesign**: a clean three-column workspace (grouped navigation
  sidebar, video stage and section content card) with a fixed header, a compact
  single-row transport bar, flat list rows with crisp rectangular selection, restyled
  dialogs and a refreshed dark/light palette. Navigation is grouped into
  **Library** and **Live & Online**, collapses to an icon rail below 1060 px,
  and the fullscreen overlay keeps the now-playing row and favourite toggle.
- The header now shows the real bundled AuroraX app icon (brand mark and idle
  state), and TV/radio playback surfaces the stream's current song or programme
  title (ICY/stream metadata) in the header and the TV/Radio on-air strip.
- In-app branding now reads **AuroraX** consistently (header wordmark, window
  title and dialogs) instead of "AuroraX Player" / "AURORA X".
- Sidebar simplified to seven sections, now ordered Playlist, Folder, Recent,
  Favorites, TV, Radio, YouTube (grouped as Library and Live & Online, with
  `Alt+1…7` matching); the Anime tab and YouTube preset buttons were removed.
- Low-memory optimisations for small machines: smaller mpv demuxer cache and
  deeper audio buffer, memory-aware background prefetch/logo downloads,
  focus-paused artwork animation, lazy panel creation, virtualised lists and
  frozen long-lived Tk objects.
- `run.sh` and `run.bat` now both bootstrap a local `.venv`, install
  `requirements.txt` and launch the app without machine-specific paths.
- `yt-dlp` is listed as a standard dependency in `requirements.txt` and
  `pyproject.toml`.
- Settings/About and related dialogs use the shared themed modal style.

### Fixed
- TV stations whose XMLTV ids differ in punctuation, quality tags or country
  versions (for example `Rete4.it` ↔ `Rete.4.it`, `La7.it` ↔ `LA7.HD.it`,
  `.us` ↔ `.us2`) now resolve and show their current programme/film title;
  Radio Bruno TV reports its current song and falls back to the programme name.
- The header channel/app logo is no longer clipped: its label now matches the
  40 px artwork instead of cropping it in a 38 px box.
- Audio-only playback without cover art now falls back cleanly to the animated
  artwork visual.
- Ogg/Opus/other audio files no longer receive an invalid cover-art attempt.
- YouTube playlist expansion skips channel/browse links instead of adding
  non-video URLs.
- Corrupt settings/history files are quarantined safely instead of crashing.
- Tkinter callback exceptions are now logged to `aurorax.log` rather than only
  printed to stderr.
- `yt-dlp` timeout errors use a generic message suitable for both searches and
  link lookups.
- Removed unused imports and unused bundled images (`music.png`,
  `app_win.png`).
