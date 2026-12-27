# Changelog

All notable changes to AuroraX (project name `AuroraX`) are recorded
here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Video-to-audio conversion**: right-click local video rows in any list, the
  currently playing video on the player stage, or a YouTube result to convert
  it to audio. `AudioConvertDialog` defaults to **MP3 192 kbps** and offers M4A
  (AAC), OGG (Vorbis), Opus, FLAC and WAV with format-specific bitrate choices;
  output is saved under `<Downloads>/Audio` with collision-safe names, source
  videos stay untouched, and pure `services/audio_convert.py` runs ffmpeg
  through `TaskRunner` with progress, pause/resume, cancel and clear errors for
  missing tools or invalid input. YouTube results convert through yt-dlp
  `--extract-audio` (and playlist URLs are not treated as direct videos).
  Conversion progress appears in header/Downloads rows with a thumbnail, and
  converted audio keeps its artwork (a source video frame, existing local
  logo or fetched YouTube thumbnail) in the cache, Downloads, lists and player.
- **Mini player size bounds and Settings controls**: the mini player is
  resizable between the standard 340×230 minimum and a modest 800×560 maximum.
  **Settings → Mini player** offers presets (340×230, 480×320, 640×420,
  800×560), a custom size and Restore standard; changes apply live while mini
  mode is open, and the chosen size is persisted in `settings.json`
  (`mini_width`/`mini_height`) across restarts while the normal window keeps its
  own geometry. The size dropdown is wide enough (176 px) to show the full
  preset labels.
- **Stage-fitting cover artwork, high-resolution thumbnails and small fixed
  placeholders**: real cover artwork is fitted inside the player stage with
  rounded corners in normal, mini and full-screen modes, preserving aspect
  ratio so the entire image stays visible. 16:9 thumbnails fill a 16:9 full
  screen like video and sit centred with black letterbox/pillarbox bars on
  differently shaped stages instead of being cropped. Internet images are
  cached at up to 1280 px (`v3`), YouTube thumbnails request the sharpest
  available size first (`maxresdefault` → `hq720` → `sddefault` → `hqdefault`
  → `mqdefault`) and skip low-resolution placeholder images (under 320×180);
  converted-audio frame thumbnails are also kept up to 1280 px. The animated
  music GIF and no-cover placeholder stay at their small fixed sizes (120 px
  normal/full-screen, 90 px mini).
- **YouTube Select-all toggle**: the Select all button selects every result,
  and clicking it again when all are selected clears the selection; its
  tooltip and status text update accordingly.
- **Audio-only playback toggle**: a headset button in the transport bar, the
  full-screen overlay and the mini player hides video (`vid=no`) while audio
  keeps playing; it switches to a video icon to restore the picture
  (`vid=auto`) without reloading or changing position/history/downloads. The
  user's choice stays sticky across the playback queue, quality reloads and
  YouTube retries, resets on Stop/queue end/playback error, and is never
  persisted. Intrinsically audio-only files/streams remain audio-only without
  creating a user override.
- **Reorder and sort Downloads**: drag rows or use **Move Up / Down**
  (`Alt+↑/↓`) to arrange downloaded files, including files in playlist
  subfolders. The custom order is saved per downloads folder in
  `data/download_order.json`, survives refresh/restart and keeps renames in
  place; new downloads appear at the top in newest-first order, and the reset
  button restores the default newest-first list. A **Sort** menu also orders
  the list by newest/oldest date, name A–Z/Z–A, folder A–Z or largest/smallest
  file; the selected sort is saved in settings, and dragging or moving a sorted
  row switches back to a saved custom order.
- **Download all in the Playlist tab**: a toolbar button downloads every
  YouTube video and playlist link currently in the working Playlist through
  the existing download queue; playlist links still expand into their own
  playlist-named folders, while local files and non-YouTube stream links are
  ignored with a status hint when nothing is downloadable.
- **Drag-and-drop M3U playlists** now import reliably: dropping `.m3u`/`.m3u8`
  files (including `file://` URIs with spaces or encoded characters) parses
  them and loads their entries into the Playlist. A new Settings →
  Window & behaviour → **When adding a playlist** option chooses whether
  imported, dropped or expanded playlists are **appended to** or **replace**
  the current Playlist (default: append).
- **Search the currently playing track** from the YouTube tab: a music-note
  button beside the search box fills in the current radio, TV or audio song
  and runs the search. Live ICY/station metadata is used for both radio/audio
  and TV streams (so music channels such as RTL 102.5 work while watching TV),
  with a fallback to the local audio file title; clear status hints appear when
  nothing is playing, no song metadata is available yet, or a video/TV channel
  has no live metadata.
- YouTube toolbar **Download**, **Watch Later** and **Select all** buttons:
  download the selected video(s) or playlist(s) through the existing download
  queue / playlist expansion, save or remove the selected result(s) from Watch
  Later with status feedback, and select every result for batch actions with
  one click.
- **Watch Later playlist drill-down**: saved YouTube playlist links now open
  into their videos in the Watch Later list (with a back button and playlist
  breadcrumb) so you can pick and play a video; ordinary saved links still
  play directly, and failed/empty playlist expansions restore the saved list
  with a clear error.
- **Organized playlist downloads**: **Download all** on one or more playlists
  saves each playlist's videos inside a sanitized subfolder named after the
  playlist inside the downloads folder (duplicate names get ` (2)`, ` (3)`;
  existing playlist folders are reused). The **Downloads** tab now scans those
  playlist subfolders too, shows the folder name as each row's group, and
  removes empty playlist folders after deleting their files; startup cleanup
  covers playlist subfolders while preserving partial files for saved resume
  queues.
- **Resumable download queue**: closing AuroraX (or an unexpected interruption)
  now preserves the active download instead of deleting it. Partial files live
  in a hidden `.incomplete/` folder inside the downloads folder, queue metadata
  (URL, title, folder, quality, kind, order and which job was active) is saved
  atomically to `data/download_queue.json`, and the next launch resumes the
  active video from its `.part` file before continuing the rest of the queue.
  Explicit **Cancel** still deletes only that job's partial files, failed
  downloads clean up their partials, and startup removes orphaned temporary
  files when no saved queue needs them; completed media is never touched.
- **Rename** action for files in the **Downloads** tab (right-click → *Rename*
  or `F2`): the extension is always preserved, invalid names and existing
  destinations are rejected with themed dialogs, the list refreshes and
  reselects the file, and its Recent/Favorite/resume records move with it.
- YouTube **Playlists** search mode (replaces the old Live mode; legacy `live`
  settings migrate to `playlists`). Playlist results show a thumbnail, title,
  channel and video count; activating one drills into its videos in the same
  list with a **← Playlists** back button and breadcrumb. **Play all**,
  **Add all**, **Save / Saved** and right-click **Download all** work while
  browsing playlists; saved playlists persist in the existing SQLite
  `saved_playlists` table and can be reopened from **Saved playlists** across
  restarts.
- **Copy link** entry in the right-click menu for every list row (copies the
  selected item link, or one link per line for a multi-selection).
- Settings → YouTube & streaming → **Remember last search** toggle: turn it off
  to clear any saved YouTube query and always start with an empty search box
  (the query is neither persisted nor restored).
- Multi-selection in every list (`Ctrl`/`Shift` click, `Shift+↑/↓`, `Ctrl+A`) with
  batch **Add to Playlist**, **Star**, **Save for Later** and **Remove** actions
  via toolbar buttons, the `Delete` / `S` / `A` keys, and a themed right-click
  `PopupMenu`.
- Playlist reordering with **Move Up / Down** buttons, `Alt+↑/↓`,
  `Ctrl+Shift+↑/↓` for moving a selected block, and drag-and-drop rows.
- **Add** and **Star** buttons in the Radio, TV and YouTube tabs (and other
  lists) for adding selected entries to the Playlist or Favorites.
- Native OS **drag-and-drop** of media files, M3U playlists and stream URLs
  onto the app window, enabled by `python-tkdnd`.
- **Playlist restore** on startup (`data/playlist.json`), including the last
  played item and local resume position.
- **Up Next** queue dialog (`Queue` button / `Q`) with jump, move and remove.
- **Watch Later** tab backed by the existing `saved_playlists` SQLite table
  (right-click → *Save for Later*).
- TV **Now / Next** EPG strip using cached XMLTV guides, with startup pruning of
  `.epg` cache files (older than 60 days or over 150 MB).
- Radio Browser **sort selector** (Popular, Most votes, Bitrate, Name A–Z),
  persisted in settings.
- **Playback speed** control (`1×` button cycling 0.75×–2×) and optional
  **audio normalization** (`dynaudnorm`) in Settings.
- **M3U export/import** and persistent **reordering** (Move Up/Down,
  `Alt+↑/↓`, drag rows) for Favorites.
- **Resume playback** for local files and YouTube videos (never IPTV/radio):
  positions stored in SQLite schema v4 with canonical YouTube video keys,
  `4:55 / 23:40` badges in Recent, *Start from beginning* context action,
  brief "Resumed at …" header notice and a Settings toggle.
- Full-screen mouse cursor now hides together with the auto-hiding controls
  and returns on pointer movement or leaving full screen.
- **Mini player** mode (`Mini` button / `Ctrl+Shift+M`): compact 340×230
  always-on-top window docked to the side of the screen with a small transport
  bar; restores the normal window and geometry on exit.
- Removed the redundant close button from the Up Next queue dialog (window
  manager `×` and `Escape` close it).
- Mini-player transport now uses the same rounded, shaped override-redirect
  toplevel as the fullscreen controls, so its corners show the video instead of
  a square black backing.
- Modals larger than their owner (e.g. quit confirmation in mini mode) now
  centre on the screen instead of overflowing the mini window.
- Mini-player transport gained a mute/unmute button to the left of Previous.
- **YouTube downloads & Downloads tab**: right-click any YouTube video in any
  tab → *Download video*, with an optional quality prompt (default) or reuse of
  the YouTube quality setting, streaming progress in the header, downloads
  saved to `~/Downloads/AuroraX` (configurable), and a new Downloads section
  with Open Folder, play, search, Remove/Clear with confirmation, Add to
  Playlist and Star, plus persistent progress rows with thumbnails for active
  downloads.
- Download options dialog now shows the video thumbnail and lets you choose
  **Video + audio**, **Video only** or **Audio only** alongside quality.
- Hover tooltips on every list now show the full title and group of truncated
  rows.
- Multiple selected YouTube videos download **one at a time** in a FIFO queue
  (header and Downloads progress row show `x of N · K queued`), so the list
  stays scrollable and only the current download occupies the progress area.
  Thumbnails in the options dialog and progress row now render at full size
  instead of being clipped to the default label height.
- Active downloads can be **paused/resumed** and **cancelled** from buttons on
  the Downloads progress row; cancelling kills the yt-dlp/ffmpeg process group,
  removes that run's partial files and moves on to the next queued video.
- Downloaded YouTube files now show their real **thumbnail** in the Downloads
  tab (taken from the video ID yt-dlp keeps in the filename and cached through
  the logo service); local files without a YouTube ID keep the letter avatar.
- Download percentage now advances live during transfers. Previously
  `--no-progress` suppressed every yt-dlp progress line, so the UI stayed at
  `0%` for the whole download; progress rows now show `Starting…` until bytes
  begin flowing.
- Mini-player transport is now a docked child bar inside the mini window
  instead of a floating shaped toplevel, so it moves with the window with no
  lag and no separate popup; closing uses the window's own `×`.

### Changed
- **Audio-only artwork sizes**: the animated music GIF and no-artwork
  placeholder keep small fixed sizes (120 px normal/full-screen, 90 px mini)
  instead of scaling with the stage, while real cover artwork is fitted inside
  the whole stage (letterboxed/pillarboxed, never cropped) from the
  high-resolution `v3` cache described above.
- **Header `?` and Settings buttons** now share Mini/Queue's rounded bordered
  surface-button styling instead of transparent ghost buttons.
- **Compact transport spacing** folds volume/sleep controls earlier on narrow
  windows so the new audio-only toggle leaves the seek bar usable.
- **Playlist toolbar icons**: **Download all** now uses the tray-and-arrow
  download glyph, Playlist **Import** uses a distinct playlist-style glyph,
  and the **Downloads** navigation entry uses the download glyph. **Download
  all** also has a clear gap from the favorite star button. The Playlist
  **Move** caption was removed so the compact **Up** and **Down** buttons have
  room for their full labels without clipping.
- Mini-player mode now opens centered on the screen, and restores the saved
  full-window geometry on exit.
- YouTube controls reflowed into compact rows: the wider
  **Videos / Music / Playlists** switch gets a full row, **Play all** +
  **Add all** + add selected + star + Download share the next, the results
  stepper + Select all + Watch Later + copy + refresh share the row below, and
  playlist-only **Save** / **Saved playlists** buttons stay on their own row.
- Keyboard shortcuts dialog is now scrollable with a capped height.
- Empty or invalid working-playlist snapshots are ignored defensively on startup.
- **README screenshots refreshed** at 1280×780 from the current interface:
  YouTube Playlists, Recent (with resume badges), the centred Settings dialog
  including the Appearance **Theme** control, and the **Light** theme. The new
  captures show the rounded workspace and player cards.

### Fixed
- **Downloads sort/reorder controls no longer clipped**: removed the separate
  "Move" caption from the reorder bar so **Up**, **Down**, reset and the
  **Sort** button keep their full requested widths inside the Downloads panel,
  including longer labels such as `Sort: Name Z–A ▾` and narrow windows.
- **YouTube Select all checkbox button no longer clipped**: the results
  toolbar's flexible spacer column also held the Select all button, so the row
  squeezed that button below its requested width while the neighbouring icon
  buttons kept full size. The spacer is now its own column and the row's
  paddings/limit entry were tightened slightly so every action button renders
  at full width inside the panel; the integration test checks their requested
  widths.
- **Folder episodes play in episode order**: The **Folder** tab now sorts
  numbered episodes by season and episode number instead of alphabetical title
  order, understanding both compact names such as `S02E30 - …` and existing
  YouTube names such as `Title | FULL EPISODE 30 | Season 2`. Folders without
  episode numbers keep the existing natural sort (`track2` before `track10`).
- **Downloads toolbar favourite button no longer clipped**: the toolbar uses
  4 px outer padding and 2 px gaps (none after the final button), so the
  icon-only favourite star fits fully inside the Downloads panel card with its
  full requested width. The toolbar buttons are exposed on `DownloadsPanel`
  (`btn_open`, `btn_remove`, `btn_clear`, `btn_star`) and covered by an
  integration check that every button renders at least its requested width
  inside the panel.
- **Rounded corners on the right-side content card are visible**: the
  transparent content wrapper inside `LibrarySidebar` now has a small inset, so
  its rectangular panel children no longer paint over the outer card's
  `corner_radius=14` corners and border. The Playlist toolbar gaps were
  tightened to keep all six buttons fully visible at the new inner width.
- **The player card now has rounded corners too**: `VideoView` insets its mpv
  surface inside the rounded card and clips the surface (and mpv's descendant
  video window) to a matching rounded shape on X11/Windows, so video does not
  cover the corners. Where window shaping is unavailable or fails, the surface
  uses a safe 5 px inset instead. Fullscreen and mini mode keep the player
  rectangular and restore the rounded clip when returning to the normal
  layout.
- **Playlist edits and YouTube search settings survive an abrupt restart**:
  every intended working-Playlist change (add, import, clear, remove, reorder,
  drag, add from panels) is written immediately instead of waiting for a clean
  window close, and YouTube search mode, query, result count and quality are
  saved as soon as they change. Startup restore is guarded so restoring the
  saved Playlist does not rewrite it, a saved resume position is only applied
  to its matching item, and the Playlist snapshot only records the current item
  when it actually belongs to the working Playlist. Turning off **Remember
  last search** clears and persists the stale query immediately.
- **YouTube playback errors no longer stop playback after a bot check or
  unusable format**: yt-dlp lookups now pin one YouTube player client per
  extraction (falling back through other clients within a shared deadline)
  instead of mixing formats from several clients, and mpv receives the same
  single client through `ytdl-raw-options`. Downloads use the reliable clients
  together so yt-dlp can merge/fallback them. If mpv's own hook still fails
  on a YouTube item (e.g. *Sign in to confirm you're not a bot*, EDL open
  failure, unsupported file format or no streams selected), the controller
  resolves one fresh direct stream on a background thread and retries once
  before showing the normal Retry / Next error state.
- **Dropping an M3U playlist** no longer fails with an internal attribute error
  when the background parser is submitted; `file://` URIs with encoded spaces
  are decoded before parsing. The **Watch Later** toolbar now sits closer to
  its search box because the empty status row and search top padding no longer
  leave a gap.
- **Header, list and player logos no longer vanish** when the logo cache evicts
  an entry: widgets/canvas rows keep local references to their live
  `PhotoImage`, so LRU eviction and garbage collection can no longer blank the
  AuroraX brand mark, header artwork, list channel logos or audio-stream logo.
- **Keyboard shortcuts work in full screen** while the auto-hiding controls own
  focus. The overlay toplevel receives the same shortcut bindings as the main
  window, and withdrawing, fading out, exiting full screen or destroying the
  overlay returns focus to the main window instead of leaving key events
  stranded until an extra click.
- **Radio/TV now-playing text matches the tuned station**: Radio 105's
  tilde-delimited ICY metadata (`Title~Artist~~Year~ISRC~…`, including empty
  Trap slots) is decoded into a clean `Artist - Title` for display/search, and
  station identity matching is exact so separate channels such as Radio Italia
  Cina TV/Trend and RTL 102.5 Traffic/+ Plus/Best no longer borrow the main
  station's song provider.
- **Download progress no longer sticks at 100% before the file appears**:
  fragmented HLS progress uses the completed fragment count instead of a bogus
  early 100% estimate, progress drops/resets when yt-dlp starts a second
  format, streaming progress is capped at 99% until the saved file is verified
  and then emits 100%, and direct HTTPS DASH video+audio formats are preferred
  over slow/fragile HLS variants.
- **Downloads no longer fail near completion from stray partial cleanup**:
  when `AURORAX_HOME` is set (tests/probes/portable runs), the default download
  folder is isolated inside that home instead of pointing at the real
  `~/Downloads/AuroraX`, so startup cleanup can never delete an active live
  download's `.incomplete` fragments; explicit download-folder settings remain
  honored.
- **Interrupted downloads** no longer start over or leave stray files behind:
  closing the app preserves the active job's partial files under
  `downloads/.incomplete/` and restores the full queue on the next launch
  (resuming with yt-dlp `--continue`), while explicit cancel/failed jobs clear
  their own partials and startup removes orphaned `.part`, `.ytdl`, fragment
  files and `.temp`/`.orig` leftovers when no saved queue needs them. Completed
  media is never deleted, including user-renamed files such as
  `holiday.temp.mp4`; the Downloads list also hides temporary files while a
  download is active.
- TV tab placeholder text in the query and Country fields no longer disappears
  on first open until the fields are focused and blurred. Empty-entry clears
  (`RemoteFilterBar.reset`, list/YouTube search clears and dialog fields) now
  skip `delete()` while a CTkEntry is only displaying its placeholder.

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
