# Architecture

```
aurorax/
  config.py            constants + per-OS paths (config/data/log dirs)
  resources/playlists/  bundled freetv.m3u8 + provenance README (package data)
  core/                 pure data + logic, no tkinter, no mpv, no I/O
    models.py            MediaItem, MediaKind, RepeatMode, PlaybackStatus
    play_queue.py         PlayQueue: order/shuffle/repeat + move_item(), unit-tested directly
    download_sort.py       Downloads tab sort modes, labels and stable sort keys (pure)
    formatting.py          format_time(), natural_key() for "track2" < "track10"
    metadata.py            ICY/stream title + embedded ID3 songInfo extraction,
                           track_search_query() for current-track lookup (pure)
    epg.py                 XMLTV scanner, canonical channel matching, current/next programme (pure)
  engine/
    base.py               MediaEngine protocol + EngineEvent (LOADED/ENDED/ERROR)
    mpv_engine.py          the only file that imports python-mpv
  storage/               everything persisted to disk
    fileio.py               atomic_write_text() - a crash never half-writes a file
    m3u.py                   M3U/M3U8 parser + writer (keeps tvg-id/logo/group + guide_url)
    settings.py              JSON settings, validated field-by-field
    history.py               SQLite: recently played + favourites + saved playlists
                             + playback_positions (schema v4); rename_local_item()
                             moves records with a renamed download
    playlist_state.py        JSON snapshot of the working playlist + resume point
    download_order.py        JSON manual row order per downloads folder
    download_queue.py        atomic JSON snapshot of unfinished YouTube downloads;
                             defensive load + corrupt-file quarantine
  services/
    controller.py         PlayerController: the only class that drives engine+queue
                           (also owns the sleep timer and async now-playing lookup;
                           worker results arrive via SimpleQueue in pump())
    library.py             folder scanning (pure function, no dialogs)
    network.py             fetch_text() for remote playlists
    logos.py               download/cache tvg-logo images; Tk images made on UI thread
    radio_browser.py       Radio Browser API client + offline station fallback
    ytdlp.py               YouTube video/music/playlist search, expansion, quality formats, stream resolve
    epg.py                 downloads/caches XMLTV guides under data/epg, remaps stale URLs
    now_playing.py         station providers (RTL 102.5, Radio Italia, Radio Bruno) + EPG
    downloads.py           streaming yt-dlp downloads to a local folder via a
                           hidden .incomplete temp path, resumable process
                           controls + safe rename helpers
  ui/                    tkinter/CustomTkinter. Thin: reads controller state, calls
                          controller commands. No playback logic lives here.
    main_window.py        header, three-column workspace, compact transport bar
    sidebar.py            grouped NavigationSidebar + LibrarySidebar content card
    controls.py, video_view.py, dialogs.py, icons.py, widgets.py,
    filter_bar.py, now_playing.py, popup_menu.py, queue_dialog.py
    theme.py             dark/light palettes, accent foreground tokens, live
                         re-theming, ttk style
    tasks.py (background threads -> Tk main thread)
    media_list.py          Canvas-based flat list: logos, stars, multi-selection,
                           drag reordering, batch shortcuts and context menu
    panels/  playlist_panel.py  folder_panel.py  recent_panel.py
             favorites_panel.py  watch_later_panel.py  downloads_panel.py
             radio_panel.py
             tv_panel.py  youtube_panel.py
```

## Data flow

```
User click  ->  Panel  ->  PlayerController command  ->  MediaEngine (mpv)
                                    ^                          |
                                    |                          v
                            controller.subscribe()      poll_events() every
                            callbacks (UI refresh)       100ms in App._pump()
```

`PlayerController` is the only class that knows both "what should play next"
(`PlayQueue`) and "what is actually playing" (`MediaEngine`). Panels never talk
to mpv directly, and `PlayQueue`/`m3u.py`/`settings.py`/`history.py` have zero
GUI or mpv imports - that's what the unit tests under `tests/` exercise without
ever opening a window. `tests/test_integration.py` adds an optional real-libmpv
engine check and a full-app smoke test (run under `xvfb-run` on Linux CI).

## Why events, not polling

The previous version polled mpv's position/duration every 150ms and *guessed*
"track ended" from `duration - position < 0.1`. That misfired on short/loading
tracks and, when mpv was momentarily idle, called `stop()` and wiped the
playlist. `mpv_engine.py` instead listens for mpv's real `end-file` event
(EOF vs. error) and only ever reports what actually happened.

## Low-memory behaviour

The app targets small dual-core machines (and often runs alongside Firefox).
A few deliberate choices keep playback smooth there:

- `mpv_engine.py` sizes the demuxer cache from `config.available_memory_mb()`
  (16 MB + 4 MB back buffer below ~1 GB free, 32 MB + 8 MB otherwise), enables
  `cache-pause`, and asks mpv for a larger `audio-buffer` (0.5 s) so a CPU
  spike does not turn into an audio underrun.
- `services/ytdlp.py` runs yt-dlp at a lower CPU priority (`nice -n 10` where
  available). `StreamPrefetcher` skips optional next-stream work below ~768 MB
  free and remote logo downloads back off below ~384 MB; playback still falls
  back to mpv's own lookup.
- `ui/tasks.py` polls quickly only while work is outstanding and slowly when
  idle. `ui/main_window.py` freezes long-lived Tk objects out of the cyclic GC
  and pauses the audio artwork animation while another window has focus.
- `ui/media_list.py` paints only visible rows, builds search strings lazily on
  the first search, and reads only favourite URIs from SQLite. The audio
  artwork keeps one `PhotoImage` per frame and unloads its frames while hidden;
  `services/logos.py` caps both the total and the number of large cached logos;
  its on-disk logo cache is pruned at startup (files older than 60 days, then
  least-recently-used files until the folder fits under 150 MB).

## Layout and navigation

`App` builds a fixed header (brand mark, now-playing info and quick actions), a
three-column body and a compact `ControlBar(show_now=False)` transport bar. The
columns are `NavigationSidebar` on the left, `VideoView` in the middle and a
`LibrarySidebar` content card on the right; panels live only inside that card.
`sidebar.SECTIONS` defines the order and grouping (Library, then Live & Online)
and also drives the `Alt+1…9` shortcuts. Below a 1060 px window width the
navigation collapses to a 64 px icon rail (`_sync_nav_width`). The fullscreen
overlay reuses `ControlBar(show_now=True)` on top of the video, keeping the
now-playing row and favourite toggle.

An audio-only toggle (headset / video icon) is shared by the compact control
bar, the fullscreen overlay and the mini player. `PlayerController` keeps the
explicit user choice in `audio_only_override`, separate from media that is
intrinsically audio-only: while playing it stays sticky across queue items,
quality reloads and YouTube retry loads, hiding video with mpv's `vid=no`
without reloading audio (`vid=auto` restores the picture).
`EngineEvent.video_available` distinguishes a video track hidden by `vid=no`
from media with no video track, and `LOADED` events never clear an explicit
override.
Stop, queue exhaustion and playback errors reset the override, which is a
session-only state and is never written to settings. Audio-mode fallback
artwork (the animated `music.gif` frames and no-cover placeholder tile) keeps a
small fixed size via `video_view.art_size_for_stage()` — 120 px in normal and
full-screen modes, 90 px in mini mode. Real cover artwork instead fits inside
the whole stage: `video_view.cover_size_for_stage(width, height, *,
fullscreen=False, mini=False)` returns the live stage rectangle (with 520×448,
340×230 and 1280×720 fallbacks), and `LogoService.cover_photo()` renders it
through `_cover_from_file()` as a centred whole image on a black canvas with
letterbox/pillarbox bars where aspect ratios differ and a rounded-corner alpha
mask. Anything that is not 16:9 is fully visible, and a matching 16:9
thumbnail fills a 16:9 full screen just like video. Radio station favicons
(`core.models.is_radio_stream()`) are the exception: `App._refresh_video()`
uses `LogoService.native_photo()` / `_native_from_file()` for them, so a small
favicon is centred at its native pixel size on the black stage rather than
being enlarged and blurred (images larger than the stage are only shrunk).
`App` selects
those sizes in `_audio_art_size()` / `_stage_cover_size()`, `_refresh_video()`
calls `VideoView.show_logo(..., fill=...)` and reloads on resize (debounced via
`_apply_stage_art_size()`) and mode changes; `LogoService` fetches remote
artwork through `ytdlp.thumbnail_url_candidates()` (YouTube `maxresdefault` →
`hq720` → `sddefault` → `hqdefault` → `mqdefault`, skipping placeholders
smaller than 320×180) and caches 1280 px logo sources under the versioned `v3`
cache key so enlarged covers stay sharp while shared cache images are never
mutated in place. Square list/header icons keep using `_from_file()` /
`photo()`.

## Now-playing metadata and EPG

TV/radio streams display the current song or programme in the header, window
title, fullscreen overlay and TV/Radio on-air strip (`ui/now_playing.py`
promotes the stream title and keeps the channel name underneath). The
`PlayerController.stream_title` property combines three sources:

1. **Engine metadata** — `MpvEngine` observes mpv's `metadata` property, caches
   `stream_title`, and `core/metadata.py` extracts `icy-title`/`StreamTitle`,
   artist+title, programme-title or media-title fields. Radio 105's
   tilde-delimited ICY format (`Title~Artist~~Year~ISRC~…`) is decoded to
   `Artist - Title` or `""` when no song is published. mpv callbacks never
   touch Tk; the UI reads the cached string.
2. **Station providers** — `NowPlayingService` recognises a few broadcasters
   whose streams do not publish changing ICY tags: RTL 102.5 (song info
   embedded as ID3 JSON in HLS segments, with the public API as fallback),
   Radio Italia (`onAir` JSON) and Radio Bruno / Radio Bruno TV (XDevel
   `meta1` current-song endpoint with current-programme fallback).
   `detect_station()` matches exact station titles/URL identities and rejects
   separate channels with similar names (Radio Italia Cina TV/Trend, RTL 102.5
   Traffic/+ Plus/Best) so another station's provider never displays there.
3. **XMLTV EPG** — `EpgService` downloads guides linked from the M3U header
   (`x-tvg-url`/`url-tvg` → `MediaItem.guide_url`) on a background thread and
   caches them under `<AURORAX_HOME>/data/epg` for six hours. `core/epg.py`
   parses XMLTV with a dependency-free scanner and canonical channel matching
   (punctuation, quality tags such as HD/4K, alias suffixes and epgshare
   country-version suffixes `.us`/`.us2`, while keeping `+` timeshift
   channels distinct). When a playlist id does not match any guide id,
   `EpgService` falls back to matching the channel title against display
   names. Known stale epgshare filenames are remapped before downloading.
   `PlayerController` runs the lookup on a daemon thread, guards results with
   a generation token and drains them via `SimpleQueue` in `pump()`, so a
   channel change or stop discards stale results.

The bundled `freetv.m3u8` uses current epgshare guide links; channels with no
guide id or no matching programme simply keep showing their channel name.
History schema v3 stores `guide_url` on recent/favourite rows so replays keep
EPG metadata.

The YouTube tab's music-note button uses the pure `core.metadata.track_search_query()`
helper: live `PlayerController.stream_title` metadata (from ICY, station song
providers or EPG) is used for both radio/audio and TV streams, so a TV music
channel like RTL 102.5 is searchable while it plays. When there is no live
metadata, only audio playback (`MediaItem.kind` audio or the controller's
`audio_only` flag) falls back to the local audio item title; a video/TV channel
name alone is never mistaken for a song.

## Theming

`ui/theme.py` owns both palettes (`DARK_PALETTE`, `LIGHT_PALETTE`) and exposes
their colours as `theme.X` tokens. `storage/settings.py` persists `theme_mode`
(`dark`, `light` or `system`), and `App.__init__` applies it before creating
the Tk root so startup opens directly in the saved theme. Changing the choice
in Settings calls `theme.apply_theme(mode, root=app)`: it updates the palette
globals, switches CustomTkinter's appearance mode, re-colours existing
widgets/canvases/ttk styles and refreshes tinted icons and list paints without
restarting. Dedicated foreground tokens (`ACCENT_FG`, `ACCENT_ALT_FG`) keep
text and icons readable on solid accent buttons in both themes, while
`ACCENT_SOFT`/`ACCENT_SOFT_HOVER` mark active navigation and selection. Lists
are flat (`ODD_ROW`) and draw crisp rectangular selection/hover highlights
instead of zebra striping. System mode checks `darkdetect` periodically (15 s) to follow desktop
appearance changes. UI tables that compute colours once at import time must
instead read the `theme` tokens when creating a widget.

The video stage stays black in both themes; the idle placeholder
(`VideoView.show_idle`) therefore uses fixed light-on-black colours and is
refreshed after a live theme switch.

For the plain-language explanation of these changes (and the YouTube quality
and result-quantity controls), see [`CHANGES_EXPLAINED.md`](CHANGES_EXPLAINED.md).

## Selection, persistence and drag-and-drop

- `ui/media_list.py` owns multi-selection (`_selected_set`): Ctrl/Shift click and
  Shift+Up/Down extend it, `Ctrl+A` selects all visible rows, and
  `App._wire_list_view()` attaches the batch callbacks (Add to Playlist, Star,
  Save for Later, Remove) used by `PopupMenu` and the `Delete` / `S` / `A` keys.
  Playlist dragging and `Alt+↑/↓` / `Ctrl+Shift+↑/↓` call the pure
  `core/play_queue.move_item()` helper via `PlaylistPanel._reorder()`.
  `PlaylistPanel`'s **Download all** button filters the working Playlist to
  YouTube URLs and calls `App._download_playlist_items()`, which routes playlist
  rows through `_download_playlists()` (folder-per-playlist expansion) and
  videos through `_download_items()`; local files and non-YouTube streams are
  skipped and the panel reports when there is nothing downloadable.
- Settings validate/clamp field-by-field; a corrupt file is moved to
  `settings.json.bak` and a corrupt history DB becomes `history.db.corrupt`.
  The working playlist, last played item and local resume point go to
  `data/playlist.json` (`storage/playlist_state.py`) on close and are restored on
  startup; `PlayerController.set_resume()` seeks when that item is next played.
  Favourite order is stored in SQLite via `HistoryStore.set_favorites_order()`
  (re-stamping `added`, no schema bump). Downloads tab order is stored per
  downloads folder as relative paths in `data/download_order.json` through
  `storage/download_order.py`: refresh places new files on top (newest first),
  then existing files in the saved order, ignoring deleted entries; renames
  update the saved path in place, and the reset button clears the folder's
  saved order and returns to newest-first. `Settings.download_sort` stores the
  chosen sort mode (`core/download_sort.py` supplies the labels and pure stable
  sorting by date, name, folder or size); custom mode applies the saved manual
  order, while choosing any other sort leaves the saved order untouched until a
  drag or Move Up/Down switches back to custom. Playback positions live in the v4
  `playback_positions` table keyed by `core/metadata.resume_key()` (canonical
  YouTube video ID or raw URI); `core/models.is_resumable()` restricts resuming
  to finite-duration, non-EPG, non-radio items and `PlayerController` throttles
  writes to every 5 s plus stop/track-change/close, clearing on EOF. The
  controller tracks `_loaded_item` separately from `queue.current` so switching
  items can never save the outgoing position under the incoming item's URI.
- Full-screen `VideoView` hides the mouse cursor (`cursor="none"` on the root,
  view and surface) once the overlay fade completes, restoring it on pointer
  activity or exit. The overlay is a separate override-redirect `CTkToplevel`,
  so `App._bind_shortcut_keys(overlay)` attaches the same shortcut bindings
  there, and `VideoView._release_overlay_focus()` returns focus to the main
  window whenever the overlay hides/fades/exits or is destroyed.
- `LogoService` photos are `ImageTk.PhotoImage` objects held in a bounded LRU;
  because an evicted Tk image would be collected while still displayed, widgets
  (`brand_logo`, `header_logo`, `VideoView._logo_image`) and the painted canvas
  rows (`MediaListView._painted_photos`) keep their own live references.
- Mini-player mode (`App._enter_mini_mode()` / `_exit_mini_mode()`) hides the
  chrome, lowers `minsize`, places an always-on-top mini window centered on the
  virtual screen (`_mini_position()`) and keeps `VideoView` / mpv's
  surface mapped. The window is resizable: `storage.settings.clamp_mini_size()`
  enforces screen-aware bounds (`MINI_MIN_WIDTH` 340, `MINI_MIN_HEIGHT` 230,
  `MINI_MAX_WIDTH` 800, `MINI_MAX_HEIGHT` 560; `MINI_SIZE_PRESETS` lists the
  340×230 standard, 480×320, 640×420 and 800×560 maximum choices),
  `Settings.mini_width` / `mini_height` default to 340×230 and persist the
  user's chosen size (root `<Configure>` updates them and debounces saving via
  `_remember_mini_size()` / `_save_mini_size()`). `SettingsDialog` exposes the
  presets, custom width×height entries and Restore standard; `_apply_settings_changes()`
  clamps and live-resizes/re-centres the open mini player. Exiting restores the
  saved normal geometry and topmost state, and closing while mini persists the
  saved full-window geometry rather than the mini size. Live resize also
  recalculates cover dimensions through `cover_size_for_stage()`.
  The mini transport is a normal docked child row (`_mini_bar` at grid row 2),
  so it moves with the window natively without a separate toplevel or position
  syncing. `dialogs._centre()` falls back to the screen centre whenever a modal
  is larger than its owner window (mini mode), so the normal window `×` quit
  confirmation fits cleanly.
- YouTube downloads live in `services/downloads.py` (streaming yt-dlp process,
  DASH video+audio merging / video-only / audio-only formats, live progress
  via `SimpleQueue` drained in `_pump()`, plus `fetch_thumbnail()`).
  `build_download_command()` uses `--continue`, `-P <folder>`,
  `-P temp:<folder>/.incomplete` and a relative `-o` template, so yt-dlp keeps
  in-progress files in the hidden `.incomplete/` folder and moves the completed
  media into the downloads folder. Format selectors prefer direct HTTPS DASH
  video+audio over fragmented HLS. Progress parsing uses fragment counts when
  present, resets on each new `Destination:` format, caps streaming at 99% and
  emits 100% only after the saved file path is verified. `DownloadControl` exposes thread-safe
  `pause()`/`resume()`/`cancel()`/`interrupt()` for the running subprocess
  (`SIGSTOP`/`SIGCONT`/`SIGKILL` on its own POSIX process group,
  `NtSuspendProcess`/`taskkill` on Windows); explicit `cancel()` raises
  `DownloadCancelled` (logged quietly by `TaskRunner`), removes that run's
  partials via `clear_incomplete_downloads()` and moves on, while
  `interrupt()` raises `DownloadInterrupted` and preserves `.incomplete/` for
  a later resume. Failed/finished runs clear their temporary folder.
  `cleanup_partial_downloads()` still removes legacy/root yt-dlp/ffmpeg
  temporary leftovers (`.part`, `.ytdl`, `.part-Frag*`, and `.temp`/`.orig`
  next to a yt-dlp `[id]` marker so user-renamed files like
  `holiday.temp.mp4` survive). `storage/download_queue.py` persists the active
  and pending jobs to `data/download_queue.json` atomically (quarantining
  corrupt state); `App` saves it on every queue change and on close, loads it
  at startup before deciding whether `.incomplete/` is orphaned, then
  re-queues entries in order via `_restore_download_queue()` so the active
  video resumes and the rest of the queue continues. The right-click
  `PopupMenu` offers *Download video* for YouTube URLs in any list;
  `Settings.download_dir` defaults to `~/Downloads/AuroraX` (or
  `<AURORAX_HOME>/Downloads/AuroraX` when `AURORAX_HOME` is set, keeping tests
  and probes isolated from live partials) and
  `Settings.download_quality_mode` defaults to `"ask"` (`DownloadOptionsDialog`
  with thumbnail, content type and quality), with `"youtube"` reusing
  `youtube_quality`. Active jobs live in `App._download_jobs` with
  `App._download_active_task` (one at a time; `App._download_queue` is a FIFO
  drained by `_start_next_download()` from the done/error callbacks) and render
  as a progress row with thumbnail, `Starting…`/`Paused`/`x of N · K queued`
  detail, pause/resume and cancel buttons via
  `DownloadsPanel.update_progress()`. `download_youtube()` /
  `build_download_command()` also accept `audio_format`, `audio_bitrate` and
  `output_template`, enabling yt-dlp `--extract-audio --audio-format ...`
  output for YouTube-to-audio conversions.
- **Video-to-audio conversion** is a pure local ffmpeg service in
  `services/audio_convert.py` (no Tk/mpv imports): `AUDIO_FORMATS` defines MP3
  (default 192 kbps), M4A/AAC, OGG/Vorbis, Opus, FLAC and WAV, with
  `normalize_audio_format()`, `normalize_bitrate()`, `unique_output_path()` and
  `convert_to_audio()` streaming ffmpeg progress and handling cancel/interrupt
  while never modifying the source. Output lands in
  `<settings.effective_download_dir>/Audio`. `App._convert_items_to_audio()`
  filters items with `is_convertible_video_item()` (local videos or non-playlist
  YouTube video URLs), validates `ffmpeg_executable()` (and `ytdlp_command()`
  for YouTube), asks `dialogs.AudioConvertDialog` for format/bitrate, then
  queues one `TaskRunner` job at a time via `_queue_audio_conversion()` /
  `_start_next_audio_conversion()` with pause/resume/cancel controls,
  `_audio_jobs` progress rows merged into the Downloads panel (including lazily
  built Downloads panels), and collision-safe names for both local and yt-dlp
  templates. `MediaListView` exposes the shared right-click
  `on_convert_to_audio` entry used by every list including Downloads and
  YouTube results; `VideoView.on_context_menu` adds the same action for the
  currently playing stage item. There is no standalone file-picker conversion
  entry. `services/thumbnails.py` keeps decorative artwork for converted audio
  keyed by output filename (`store_thumbnail()`, `cached_thumbnail()`,
  `rename_thumbnail()`, `remove_thumbnail()`); `source_thumbnail_bytes()`
  preserves a local logo, fetches a YouTube thumbnail or extracts a video frame
  through ffmpeg (`extract_video_thumbnail_bytes()`, up to 1280 px) without
  modifying the source. The worker sends thumbnail bytes on
  `_audio_thumb_results` for the progress row, and stores the cached artwork
  after conversion succeeds.
- The Downloads tab derives each local file's thumbnail from the cached
  converted-audio artwork (`thumbnails.cached_thumbnail_uri()`) or the
  `[video_id]` suffix yt-dlp adds to saved filenames
  (`downloads.thumbnail_url_for_filename`) and attaches it as the item's
  `logo`, so the shared `LogoService` caches and renders the thumbnail in the
  list; `LogoService.photo()` / `cover_photo()` / `has_artwork()` also fall back
  to the converted-audio cache by filename so local converted files show their
  cover in lists and the player. Renaming/deleting a download in the Downloads
  panel moves/removes its cache entry; non-matching plain files keep the letter
  placeholder.
  `DownloadsPanel` scans the folder with `MEDIA_EXTS`, skips temporary
  download artefacts, and confirms deletions on the Tk thread. It also scans
  one level of non-hidden playlist subfolders, sets each nested item's `group`
  to its folder name, and removes empty playlist folders after deletions.
  `DownloadsPanel` passes `on_reorder=self._reorder` to `MediaListView` and
  exposes Move Up / Down, a **Sort** menu and a reset button in its reorder bar
  (without a separate "Move" caption, so the Sort control keeps its full
  requested width in the narrow panel):
  `core/download_sort.py` sorts by newest/oldest (file mtime), name A–Z/Z–A
  (natural title order), folder A–Z and largest/smallest, with relative-path
  tie-breaks; `Settings.download_sort` persists the mode (custom by default so
  existing manual orders keep working) and a drag or keyboard move saves the
  full visible folder order relative to the downloads root through
  `DownloadOrderStore` and switches back to custom. Refresh merges newly found
  files at the top and stale entries are ignored. Renaming a file rewrites its
  stored order entry in place so it does not jump to the top in custom mode.
  Startup cleanup walks direct child folders too (clearing orphaned
  `.incomplete/` and temporary files while skipping folders still referenced
  by a saved download queue). It wires `on_rename` from
  `App._wire_list_view()`: `MediaListView` exposes a
  single-selection **Rename** context entry and `F2`, `downloads.renamed_file_path()`
  validates names while preserving the extension, and `HistoryStore.rename_local_item()`
  moves the file's Recent/Favorite/resume records. `MediaListView` shows a hover
  tooltip with the full title and group for truncated rows.
- OS drag-and-drop uses `python-tkdnd`: `App._load_tkdnd()` loads the bundled
  extension into the existing CustomTkinter root, then `_register_drop_target()`
  registers `DND_Files` / `DND_Text` and binds `<<Drop:File>>` / `<<Drop:Text>>`
  to `App._on_drop()`. `_on_drop()` decodes `file://` URIs, parses dropped
  `.m3u`/`.m3u8` files through `App.tasks` / `parse_m3u_file()`, and imports
  them via `PlaylistPanel.import_items()`. `Settings.playlist_import_mode`
  (`"append"` default or `"replace"`) controls whether imported/dropped or
  expanded playlists append to or replace the working Playlist; the Playlist
  panel shows a status message and selects that tab on drop.
- Cached EPG guides (`data/epg/*.epg`) are pruned on startup by
  `EpgService.prune_cache()` (older than 60 days or over 150 MB, with a 5-minute
  grace period), mirroring the logo cache policy; stale guides stay usable as an
  offline fallback within that window.

## YouTube Playlists, search memory and list menu

- `services/ytdlp.py` searches YouTube playlists through the playlist-filter
  results URL and parses flat playlist entries (`YouTubePlaylist`); missing
  video counts are filled in parallel with lightweight `--playlist-end 1`
  lookups (best effort). Opening a playlist reuses `expand_youtube()`;
  `is_youtube_playlist_url()` identifies canonical `playlist?list=` links.
- `ui/panels/youtube_panel.py` has three modes: Videos, Music and Playlists
  (legacy `live` settings migrate to `playlists` in `storage/settings.py`).
  Playlists mode searches playlist rows, supports a **Saved playlists** view
  backed by the existing SQLite `saved_playlists` table (filtered to YouTube
  playlist URLs), and drills into one playlist in the same `MediaListView`
  with a back row (`← Playlists`) and breadcrumb. Save / unsave, Play all,
  Add all, **Select all**, selected **Download** / **Watch Later** buttons and
  right-click Download all are wired in the panel/App; the toolbar groups
  actions into compact rows (Play all + Add all + add selected + star +
  Download; results stepper + Select all + Watch Later/copy/refresh;
  playlist-only Save/Saved row). Select all calls
  `MediaListView.set_selected_indices()` for batch actions, and clicking it
  again when all results are already selected clears the selection; the
  button's dynamic tooltip switches between *Select all results* and *Deselect
  all results* and the status line confirms *Selected all N result(s).* or
  *Deselected all N result(s).*. The Download button
  routes selected playlist rows through `App._download_playlists` and selected
  videos through `App._download_items`; Watch Later calls
  `App._save_for_later`. Download all expands the playlist on `TaskRunner`
  before queueing its videos through the normal sequential download pipeline
  with per-playlist folder overrides: `safe_folder_name()` sanitizes the
  playlist title into a cross-platform subfolder name under the downloads
  root, duplicate titles in one batch get ` (2)`/` (3)` suffixes, and an
  existing directory is reused when the same playlist is downloaded again.
- `ui/panels/watch_later_panel.py` treats saved YouTube playlist rows like
  YouTube playlist results: activating one expands it through `expand_youtube()`
  on `TaskRunner` into a drill-down video list with a back button + breadcrumb,
  disables Remove/Clear while browsing the playlist, saves/restores the saved
  list search query, and restores the saved list with an error dialog if the
  expansion fails. Ordinary saved stream links still call `play_items()`
  directly.
- Settings has `youtube_remember_query` (default `True`). When off, the settings
  loader, `App._apply_settings_changes()` and the YouTube panel all clear
  `youtube_last_query`; the panel neither restores nor saves a search query.
- `ui/media_list.py` shows **Copy link** / **Copy links** in its context menu
  (newline-separated URIs for multi-selections), and the App supplies
  `on_download_playlists` so playlist rows offer **Download all**.
- `CTkEntry` treats its placeholder as real entry content shared with
  `get() == ""` while focused. Empty-field clears in `RemoteFilterBar.reset()`,
  `MediaListView._clear_search()`, `YouTubePanel._clear_search_entry()` and
  Settings/URL dialog entries therefore check `get()` before `delete()`, so the
  TV tab placeholders survive the initial background `_load()`/`_reset_filters()`.

## Playlist persistence and YouTube playback reliability

- The working Playlist is saved by `App._save_playlist_state()` through
  `storage/playlist_state.py`. `MediaListView` accepts `on_items_changed` and
  calls it after `set_items()`; `PlaylistPanel._items_changed()` forwards to
  `App._save_playlist_state()`, so additions, imports, clears, removals,
  reorders, drops and panel adds persist immediately rather than only in
  `App._on_close()`. `App._restore_playlist()` guards its startup `set_items`
  with `_restoring_playlist` to avoid a restore-triggered rewrite. The save
  only records `current_uri`/position when the controller's current item is
  actually in the working Playlist, only preserves a saved resume point when
  the current URI matches it, and restore only applies the saved position to a
  matching item.
- `YouTubePanel` receives `on_settings_changed` from `App` (wired to
  `_settings_store.save()`). Search, clear, category/mode, quality and result
  limit changes save immediately; when `youtube_remember_query` is off, any
  stale saved query is cleared and persisted (including when a lazily built
  panel first opens).
- YouTube extraction in `services/ytdlp.py` pins one player client per yt-dlp
  invocation (`YOUTUBE_PLAYER_CLIENTS = ("visionos", "android_vr",
  "web_safari", "web")`; primary `visionos`) through `youtube_ytdl_args()` /
  `youtube_extractor_args()` and `_youtube_command()`. Search, expansion,
  playlist counts and stream resolution use a single client so video and
  audio formats cannot be mixed across clients; `resolve_youtube_stream()`
  walks the ordered clients inside one shared timeout (minimum fallback budget
  `YOUTUBE_MIN_FALLBACK_SECONDS`) and requests `--dump-single-json`.
  Downloads intentionally pass `visionos,android_vr` together because yt-dlp
  merges downloads rather than assembling an mpv EDL. `MpvEngine` passes
  `ytdl_raw_options=youtube_ytdl_raw_options()` so mpv's yt-dlp hook uses the
  same primary single client.
- `PlayerController` keeps a bounded one-shot retry for eligible YouTube
  playback errors. On an mpv error for a YouTube item with yt-dlp enabled (and
  after the prefetched-stream fallback has been consumed), it starts one
  background `resolve_youtube_stream()` attempt, tracks it with a generation
  and in-flight URI, delivers the result through a `SimpleQueue` drained in
  `pump()`, and loads the fresh stream with `engine.load_resolved()`. Stop,
  track change, shutdown, retry exhaustion or a stale generation discard the
  result; a failed fresh resolution produces the normal stopped error state so
  the UI offers Retry / Next rather than skipping dead links.

## Extending

- **Another catalogue tab** (e.g. Podcasts): add a pure service returning
  `MediaItem`s (same shape as `network.py` / `radio_browser.py` / `ytdlp.py`),
  a panel that owns a `MediaListView`, and one entry in `sidebar.SECTIONS`
  (plus `_NAV_GROUPS` so it appears in the right group) and
  `App._ensure_panel`. No changes needed to the controller or engine.
- **VLC instead of mpv**: implement `MediaEngine` in a new `engine/vlc_engine.py`
  and pass it into `PlayerController` - the controller and every panel are
  engine-agnostic.

- **Add or change a theme colour**: define the token in both `DARK_PALETTE` and
  `LIGHT_PALETTE` in `ui/theme.py`, update `tests/test_theme.py` parity checks
  and keep the module-level token names in sync so both cold startup and live
  switching work. Use `theme.ACCENT_FG` / `theme.ACCENT_ALT_FG` for content on
  solid accent fills.
