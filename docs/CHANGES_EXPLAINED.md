# What We Changed — A Beginner-Friendly Guide

This document explains the interface redesign, features and optimisations added
in the YouTube, low-memory and theme-mode updates, in plain language. You do
not need previous experience with this codebase (or with Tkinter/mpv) to follow
it.

**Short version:** the player now has a calm, modern three-column workspace
(grouped navigation, video stage and section card), a compact transport bar,
fresh dark and light palettes, a cleaner list and dialog style, plus the
YouTube quality choice, result-count control, theme modes and the low-memory
work so audio and video survive on a small 2-core / 3.8 GB RAM machine while
Firefox is open.

> This guide covers the work done in this round. For the original feature tour
> and install steps, see [`README.md`](../README.md). For the code map, see
> [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## 1. Before and after

| Area | Before | After | Why it matters |
| --- | --- | --- | --- |
| YouTube quality | One fixed format chosen by the app | Selector with **360p / 480p / 720p / 1080p / Best**, default **720p**, also in Settings | Lower resolution uses much less CPU, network and battery; can be changed while watching |
| YouTube results | Fixed count (20) | **1–100** via `−` / `+`, a typed number, and Settings | You choose how many results to fetch; fewer results are faster and lighter |
| YouTube tab layout | Controls could feel cramped | Controls on clear full-width rows; the **results list stretches across the content card and down to the bottom** | More room to read titles and channels, nothing clipped at the 880 px minimum width |
| Overall layout | Fixed sidebar beside the video, tall transport bar duplicating the now-playing info | **Three-column workspace** (grouped navigation card, video stage, section card) with a compact single-row transport bar and a focused header | More room for the video and list content; calmer and easier to scan |
| Navigation | Eight plain sidebar sections including Anime | **Seven sections in two labelled groups** (Library and Live & Online); full labelled card by default, **64 px icon rail below 1060 px** | Groups related destinations together and keeps small windows roomy |
| Look & feel | Dark palette with teal accent, zebra-striped rows, boxy ad-hoc controls | **Calm slate dark + paper light palettes**, restrained blue accent, flat rows with crisp rectangular selection, grouped settings cards and a consistent button hierarchy | Modern desktop-player feel; readable in Dark, Light and System modes |
| Sidebar | 8 sections including Anime | **7 sections**, grouped and labelled; icon rail collapses on narrow windows | Easier to read and click; fits the 600 px minimum window height |
| YouTube extras | “Free anime”, “Full movies”, “Cartoons” preset buttons | Removed; normal search with **Videos / Music / Playlists** remains | Simpler screen, fewer buttons and less code to maintain |
| Anime section | Separate Anime tab and panel | Removed | One less panel to build and keep in memory |
| mpv cache | 64 MB forward + 16 MB back buffer | **32 MB + 8 MB** normally; **16 MB + 4 MB** when free RAM is below 1 GB | Stops the player from pushing the desktop into swap when Firefox is open |
| Audio buffer | 0.2 seconds | **0.5 seconds**, plus `cache-pause` | A short CPU spike is absorbed instead of becoming a click, stutter or dropout |
| Background work | Prefetch, logo downloads and polling ran regardless of memory | Optional work **backs off automatically** when free RAM is low; yt-dlp runs at low CPU priority | Playback keeps the CPU and RAM it needs |
| UI memory | Always-loaded heavy GIF, larger caches, eager search text | Unloaded GIF frames, capped logo caches, lazy search, lighter favourites query, smaller icon work, GC freeze | Less RAM used by the interface itself |

---

## 2. Words you will see (plain-English glossary)

| Term | What it means here |
| --- | --- |
| **RAM / MB / GB** | The computer’s short-term working memory. 1 GB = 1024 MB. When RAM is full, the system moves data to disk (“swap”), which is much slower and causes audio stutter. |
| **RSS** | “Resident Set Size” — how much real RAM a process is using right now. We use it to measure whether the app got lighter. |
| **mpv** | The playback engine that actually decodes and plays sound and video. Our Python code tells mpv what to do and draws the surrounding controls. |
| **yt-dlp** | A separate tool that searches YouTube and finds the real video/audio stream URLs. It runs as a background process, not inside mpv’s playback thread. |
| **Cache / buffer** | A small storage area. A *cache* keeps downloaded data nearby so playback does not have to wait for the network again. A *buffer* keeps a little audio ready in advance. Think of a lunchbox: too small and you get hungry mid-day; too big and it takes up all your bag. |
| **Prefetch** | Optional work done ahead of time. When a YouTube video is playing, we try to resolve the *next* video’s stream URL in advance so pressing Next feels instant. |
| **Thread** | One path of execution inside the program. The **UI thread** draws the window and handles clicks; background threads do slow work such as searching YouTube or downloading a logo. Background threads must never touch Tk widgets directly. |
| **Tk / CustomTkinter** | The GUI toolkit that draws buttons, labels and windows. All widget changes must happen on the UI thread. |
| **Garbage collector (GC)** | Python’s automatic cleaner for unused objects. It repeatedly scans objects to find ones that are no longer needed. Scanning thousands of long-lived widgets costs time, so we told Python to stop scanning the permanent ones. |
| **JSON / SQLite** | JSON is the text file where your settings live. SQLite is the small database file that stores history and favourites. |
| **Widget** | One visual control, such as a button, search box, list or label. |
| **GIF frames** | An animated GIF is really a stack of still images shown one after another. Each frame must be decoded into memory before it can be shown. |
| **Lazy loading** | Waiting until something is actually needed before building it. For example, a tab is built on first click, not at launch. |
| **Virtualisation** | Drawing only the list rows currently visible on screen, instead of creating widgets for thousands of off-screen rows. |
| **TTL / expiry** | “Time to live”. YouTube stream URLs are signed and expire, so a cached stream URL is checked for freshness before use. |
| **`nice`** | A Linux/macOS command that lowers how much CPU priority a process gets. `nice -n 10` tells the scheduler “let playback go first”. Windows does not have this command, so the prefix is skipped there. |

---

## 3. The 30-second tour of how the app is put together

```
Click / key press
      │
      ▼
Panel (screen widgets: YouTubePanel, PlaylistPanel, …)
      │  calls a command
      ▼
PlayerController ──────────────► MpvEngine  (mpv: plays picture + sound)
      │                               │
      │                               ▼
      │                         events: LOADED / ENDED / ERROR
      │                               │
      └──────────────◄────────────────┘
      │  notifies subscribers
      ▼
App / widgets refresh
```

Three rules keep this manageable:

1. **Panels never talk to mpv directly.** They ask `PlayerController` to play,
   pause, stop or change quality.
2. **`core/` is pure logic.** Queue, models and formatting have no Tkinter, no
   mpv and no disk access, so they are easy to reason about.
3. **Only `services/controller.py` drives both the queue and the engine.**
   Slow work such as YouTube search or logo download runs through
   `TaskRunner`, which passes the result back to the UI thread safely.

---

## 4. What we built, piece by piece

### 4.1 YouTube playback quality selector

**What you see:** on the YouTube tab, a **Quality** row with five buttons:
`360p`, `480p`, `720p`, `1080p`, `Best`. The same choice is in
**Settings → YouTube & streaming → Video quality**. The default is `720p`.

**What happens when you click a quality while watching a YouTube video:**

1. The panel calls `PlayerController.set_ytdl_quality(quality)`.
2. The setting is validated. Unknown values fall back to `720p`.
3. mpv’s `ytdl-format` option is updated through
   `MpvEngine.set_ytdl_quality()`.
4. The prefetcher (`StreamPrefetcher`) switches to the new quality and drops
   cached stream URLs, because an old 1080p URL must not be reused for 360p.
5. If the current item is a playing or paused YouTube video, the controller
   remembers the current time (`_pending_resume`) and reloads it at the new
   quality. When mpv reports `LOADED`, the player jumps back to that time.
6. Local files, radio, TV and non-YouTube links are not reloaded. Clicking the
   quality you already use does nothing.

There may be a brief re-buffer when switching while a video is playing,
because the stream really is reopened at the new size.

**How the format is chosen (`services/ytdlp.py`):**

- `ytdl_format_for_quality()` turns a quality name into a `yt-dlp` format
  expression. For a capped quality it prefers H.264 video (`avc1`) at or below
  the chosen height plus AAC audio (`m4a`), then falls back to the best stream
  within the height limit, then to any best stream.
- H.264/AAC is preferred because the Intel GPU in small laptops can hardware-
  decode it, which saves CPU. `Best` leaves the height limit off for machines
  that can handle it.
- `normalize_youtube_quality()` is the single validator: only the five allowed
  values are accepted; anything else becomes `720p`.

**Where it lives:**

- `aurorax/storage/settings.py` — allowed values, default, validation.
- `aurorax/services/ytdlp.py` — format builder and quality normaliser.
- `aurorax/engine/mpv_engine.py` — sends `ytdl-format` to mpv at startup and
  when changed at runtime.
- `aurorax/services/controller.py` — live reload with resume position.
- `aurorax/ui/panels/youtube_panel.py` — the Quality segmented control.
- `aurorax/ui/dialogs.py` and `aurorax/ui/main_window.py` — Settings row,
  applying changes and saving.

**Newbie note:** think of quality as choosing a box size for a delivery.
A 360p box is much smaller and cheaper to move than a 1080p box. On the
Celeron N3060, **360p or 480p** is the best choice when Firefox is also open.

---

### 4.2 YouTube result quantity: 1–100

**What you see:** on the YouTube tab there is a `Results` control with `−`
and `+` buttons either side of a small number box. You can also type a number
and press Enter. **Settings → YouTube & streaming → Results per search** has a
matching choice.

- Range: **1 to 100**. Default: **20**.
- `−` / `+` step by one and clamp at 1 and 100.
- Typing a number outside 1–100 clamps it (for example `999` becomes `100`).
- Typing something that is not a number (for example `abc`) reverts the box to
  the last valid value.
- Changing the quantity re-runs the current YouTube search if there is one,
  so the new result count is applied immediately.
- Pasting a YouTube video or playlist link still opens that link directly; the
  result count only applies to searches.
- `Play all` and `Add all` still act on the results currently shown.
- The chosen value is stored in settings and validated on load; a corrupt or
  wrong-type value falls back to the default 20.

**Where it lives:**

- `aurorax/storage/settings.py` — `YT_LIMIT_MIN`, `YT_LIMIT_MAX`,
  `YT_LIMIT_DEFAULT`, clamping.
- `aurorax/ui/panels/youtube_panel.py` — stepper, typed box, clamping and
  re-search.
- `aurorax/ui/dialogs.py` — Settings dropdown reflects choices including any
  custom saved value.
- `aurorax/services/ytdlp.py` — `search_youtube(..., limit=...)` uses the
  number and stops once enough usable results are collected. Live searches
  ask for extra candidates because offline/upcoming streams are filtered out.

**Newbie note:** asking YouTube for 100 results downloads more metadata and
makes the list heavier than asking for 10. On a slow connection, lower numbers
are friendlier.

---

### 4.3 YouTube layout, sidebar and cleanup

#### YouTube tab layout

The YouTube tab is arranged in rows, top to bottom:

1. Search box + Search button + current-track music button + Clear button.
2. Full-width `Videos / Music / Playlists` mode switch (so all three labels
   fit at the 372 px panel width).
3. `Play all` + `Add all` + Add selected + Star + Download grouped together.
4. `Results − [number] +` on the left and Select all + Watch Later + Copy +
   Refresh on the right.
5. Playlist-only row: `Save` / `Saved` + `Saved playlists` (hidden outside
   Playlists mode).
6. `Quality` row with its five buttons.
7. Status line (searching, result count, errors, copied link, etc.).
8. Back button (`← Playlists`) + breadcrumb, shown only while inside one
   playlist.
9. The results list.

The results list is configured to **stretch to the full width of the panel and
take all remaining height down to the bottom**. In Tkinter terms, the panel’s
list row has `weight=1`, and the list is placed with `sticky="nsew"` so it
grows and shrinks with the window. The rows above use spacers and flexible
columns so nothing is cut off at the 880 px minimum window width.

#### Sidebar

- Navigation is a **labelled card in two groups**: **LIBRARY** (Playlist,
  Folder, Recent, Favorites) and **LIVE & ONLINE** (TV, Radio, YouTube).
- Each item has an 18 px tinted icon and a label; the active section gets a
  soft accent pill with accent-coloured icon/text. Hovering shows a short hint.
- `Alt + 1` … `Alt + 7` switch sections in the same order:
  Playlist, Folder, Recent, Favorites, TV, Radio, YouTube.
- Below a 1060 px window width the card collapses to a **64 px icon rail**
  (labels and group headings hide, tooltips remain); widening the window
  restores the full 168 px navigation card.
- Only the **Playlist** panel is built at startup. Other panels are built the
  first time you open them (`App._ensure_panel`) and then kept for reuse. This
  keeps startup quick and avoids paying for TV/YouTube lists before you need
  them.

#### Removed clutter

- The **Anime** section and its panel code were removed. There is no Anime
  button and no hidden panel.
- The three YouTube preset buttons (**Free anime**, **Full movies**,
  **Cartoons**) were removed. You can still type any search or choose
  **Videos / Music / Playlists**; the starting category can be set in Settings.
- `README.md` and `docs/ARCHITECTURE.md` were updated to match.

---

### 4.4 Low-memory playback: making audio survive Firefox

This is the largest change. It has several cooperating parts.

#### 4.4.1 Detecting free RAM (`aurorax/config.py`)

Two helper functions answer one question: “is the machine under memory
pressure right now?”

- `available_memory_mb()` returns free/available RAM in MB, or `None` if the
  platform cannot report it.
  - **Linux:** reads `MemAvailable` from `/proc/meminfo`. This is better than
    “MemFree” because it includes memory the OS can quickly reclaim.
  - **Windows:** calls `GlobalMemoryStatusEx` and reads `ullAvailPhys`.
  - **Other Unix-like systems (e.g. macOS):** uses `os.sysconf` page counts.
  - The answer is cached for **2 seconds**, so calling it often is cheap.
- `low_memory(threshold_mb)` returns `True` when the reported value is known
  and lower than the threshold. If detection fails (`None`), it returns
  `False`, meaning the app acts as if there is enough memory rather than
  randomly disabling features.

The thresholds used across the app:

| Condition | What happens | Where |
| --- | --- | --- |
| **< 1024 MB free at app launch** | mpv uses a 16 MB forward cache + 4 MB back buffer and 8 s readahead; otherwise 32 MB + 8 MB and 15 s | `engine/mpv_engine.py` |
| **< 768 MB free** | Optional next-video YouTube prefetch is skipped (both when queued and again right before running) | `services/ytdlp.py` |
| **< 384 MB free** | New remote logo downloads are skipped; cached/local logos and letter placeholders still work | `services/logos.py` |

**Important detail:** mpv’s cache size is chosen **once when the app starts**
(the engine is created with those options). Restart the app to re-measure.
Prefetch and logo checks happen continuously because they are called for each
new item or logo request.

#### 4.4.2 mpv tuning (`engine/mpv_engine.py`)

- **Smaller demuxer cache:** instead of 64 MB forward + 16 MB back buffer, mpv
  now gets 32 MB + 8 MB normally, or 16 MB + 4 MB under 1 GB free RAM.
  The demuxer is the part that reads and separates the incoming file/stream;
  its cache is what can grow huge while watching YouTube or IPTV.
- **`cache-pause=yes`:** if the network is slow, mpv waits for data instead of
  letting audio play into an empty buffer (which sounds like stuttering or
  silence).
- **`audio-buffer=0.5`:** asks mpv for a 0.5-second audio buffer (was 0.2 s).
  This is a cushion for short CPU spikes such as opening a browser tab.
- **Audio stays the clock master (`video_sync=audio`)** and late video frames
  may be dropped (`framedrop=decoder+vo`). If the CPU is briefly overloaded,
  it is better to lose a frame of picture than to break the sound.
- **Decoder threads are capped:** up to 4 video decode threads on big CPUs
  (2 on the 2-core Celeron) and 1 audio decode thread. Too many decode
  threads fight each other on a weak CPU; this keeps one core free for audio
  and the system.
- **Hardware decoding** stays on `auto-safe` by default (or can be turned off
  in Settings) so video decoding can use the Intel GPU instead of the CPU.

#### 4.4.3 Background work backs off

**YouTube prefetch (`services/ytdlp.py`)**

Normally, after the current video starts, a background thread asks yt-dlp for
the next video’s stream URL. That makes Next start faster, but spawning
yt-dlp costs tens of MB and a burst of CPU. Now:

- If free RAM is below **768 MB**, `prefetch()` simply logs and returns.
- A queued task is checked again before running; if memory has dropped, it is
  dropped too.
- Playback still works: when you press Next, mpv’s own yt-dlp integration
  resolves the stream on demand. Prefetch is an optimisation, not a
  requirement.
- Changing quality clears cached streams so old-quality URLs are never used.
- Cached URLs are checked for expiry/freshness before use, and a prefetched
  URL that fails to open is retried once using a fresh normal lookup.

**yt-dlp runs politely (`services/ytdlp.py`)**

Every yt-dlp command now goes through `_run_ytdlp()`. On Linux/macOS it puts
`nice -n 10` in front of the command (when `nice` is available). That lowers
yt-dlp’s CPU priority, so searches and link lookups yield to mpv’s playback
thread instead of starving it. On Windows this step is skipped automatically.

**Logo downloads and caches (`services/logos.py`)**

- Below **384 MB free RAM**, new remote logo downloads are not started. A
  generated coloured letter tile is shown instead, and local/cached logos
  still work normally.
- At most **4** logo downloads are pending at a time.
- The in-memory logo photo cache is capped:
  - **256** photos total; oldest-used entries are evicted first when full.
  - **24** large photos (size ≥ 128 px), because a 180 px now-playing logo is
    roughly 50 times heavier in memory than a 26 px list thumbnail.

**Adaptive task polling (`ui/tasks.py`)**

`TaskRunner` is the helper that runs slow jobs on background threads and
delivers results to the UI thread through a queue. Previously it polled the
queue on a fixed short timer. Now it keeps a count of outstanding jobs:

- **100 ms** between polls while a background job is still running.
- **250 ms** between polls when idle, giving CPU back to mpv and the browser.

The player’s own event pump (`App._pump`) still runs every 100 ms so playback
events and controls stay responsive. The slower timer only applies to the
background-job result queue when there are no jobs.

#### 4.4.4 Keeping the interface itself light

**Animated audio artwork (`ui/video_view.py`, `ui/main_window.py`)**

The bundled `music.gif` has 15 frames. Earlier it was shown through heavier
CTkImage wrappers and stayed loaded once used. Now:

- Frames are drawn at a maximum size of **160 px** (was larger).
- Each frame is stored as a plain `ImageTk.PhotoImage` — one copy per frame
  instead of keeping both a PIL image and a Tk image alive.
- Frames load lazily on first use.
- When the artwork is hidden (stop, video playing, or a real cover/logo wins),
  `GifAnimation.unload()` cancels the animation timer and frees every frame.
  Frames reload if audio artwork is needed again.
- Animation pauses when another application (for example Firefox) has focus.
  The app listens for `<FocusIn>` / `<FocusOut>`, waits 80 ms to avoid doing
  extra work during rapid focus changes, and stops the GIF timer while
  unfocused. When focus returns, it refreshes the picture and resumes only if
  audio art is actually playing.
- All animation/focus timers are cancelled on shutdown so Tk never calls back
  into a destroyed window.

**Fixed artwork fallback logic**

While testing we found the animated artwork was not showing at all for audio
without a cover. The old code tried to load a logo first and always got a
placeholder image back, so the “show animated art” branch was never reached.
`App._refresh_video()` now decides clearly:

1. If audio is active, animated artwork is enabled in Settings, and the item
   has **no** cover/logo → show the animated visual.
2. If the item has a cover/logo → load and show that image (so real station
   or channel logos still win). Radio station favicons are shown at their
   native resolution centred on the black stage (`LogoService.native_photo()`),
   never enlarged — so small station icons stay crisp instead of blurry.
   Local music covers and other artwork still fit the whole stage via
   `cover_photo()`.
3. If artwork is disabled and there is no image → show the neutral
   placeholder.
4. For normal video → hide both and let mpv draw the video.

**Garbage-collector freeze (`ui/main_window.py`)**

After the window and all startup widgets are built, `App.__init__` calls:

```python
gc.collect()
gc.freeze()
```

`gc.collect()` first cleans up temporary startup garbage. `gc.freeze()` moves
all long-lived objects created so far into a permanent generation that
Python’s cyclic GC no longer scans. Since Tkinter creates thousands of
widgets that live for the whole app session, this removes repeated full scans
from the UI thread. New objects created later are still collected normally.
This is safe here because AuroraX Player is a single long-running app, not a
library that creates and destroys many windows in one process.

**List rendering, search and favourites (`ui/media_list.py`,
`storage/history.py`)**

- Every list is a Canvas that **only draws the rows currently visible** on
  screen. A 1,850-channel IPTV list does not create 1,850 Tk widgets.
- Search strings (`title + group + uri`, lowercased) used to be built for
  every item as soon as a list loaded. They are now built **lazily on the
  first search** (`_search_blob = None` until needed) and discarded when the
  items change. Browsing a huge list pays nothing for search until you type.
- For star/favourite display, the list asks SQLite only for the URIs
  (`HistoryStore.favorite_uris()` → `SELECT uri FROM favorites`) instead of
  building full `MediaItem` objects for every favourite. It falls back to
  `favorites()` if an older/mock history object has no `favorite_uris()`.
- Fixed two pre-existing connection bugs in `MediaListView`:
  one duplicate `<Motion>` binding and one duplicate
  `on_favorite_changed()` call when toggling a star.

**Smaller icon working copies (`ui/icons.py`)**

Code-drawn button glyphs were cached at 256 px even though they are displayed
at 48 px or smaller. `_glyph()` now shrinks them to at most **128 px** before
caching. The shapes stay crisp at display size and take less RAM/CPU to keep
around.

**Lazy panels**

Only the Playlist panel is constructed at startup. The other sidebar sections
are created on first visit and reused afterwards, so simply launching the app
does not pay for parsing the TV playlist, loading YouTube, or building radio
controls.

---

### 4.5 Theme modes: Dark, Light and System

**What you see:** in **Settings → Appearance → Theme** you can choose **Dark**
(the default look), **Light**, or **System** from a compact segmented control.
Saving applies the change at once, even while something is playing, and the
choice is remembered next time the app starts.

**How it works:**

1. `aurorax/ui/theme.py` keeps two colour tables, `DARK_PALETTE` and
   `LIGHT_PALETTE`, with the same token names (`BG`, `SURFACE`, `TEXT`,
   `ACCENT`, `ACCENT_FG`, ...). The dark palette uses calm slate surfaces
   (`#0b0e14` background, `#121822` cards, `#6ea8ff` accent); the light palette
   uses paper surfaces (`#f2f5fa` background, `#ffffff` cards, `#2563eb`
   accent). Widgets keep referring to `theme.TEXT`, `theme.SURFACE` and so on,
   so there is still one place for colours. `resolve_theme()` turns a mode into
   `"dark"` or `"light"`: `system` asks `darkdetect` what the desktop is using.
2. `aurorax/storage/settings.py` stores `theme_mode` (`dark`, `light` or
   `system`). Bad or missing values fall back to `dark`.
3. At launch `App.__init__` loads settings and calls `theme.apply_theme()`
   **before** building widgets, so a saved light theme opens light immediately
   with no dark flash.
4. When you save the Settings dialog, `App._apply_theme_mode()` calls
   `theme.apply_theme(mode, root=self)`. That updates the palette, changes
   CustomTkinter's appearance mode, then walks the existing widget tree to
   translate old palette colours to new ones (including raw Tk labels/canvases,
   ttk Treeview styles and OptionMenu dropdowns), regenerates tinted icons and
   primary-button glyphs, refreshes the sidebar icons and repaints visible list
   rows. Playback keeps running throughout.
5. **System** mode checks the desktop preference every 15 seconds with a Tk
   timer (no extra threads). If the desktop switches between dark and light,
   the app follows it live. Choosing Dark or Light stops the timer.
6. Toolbar button colours (`ui/widgets.py`) and entry focus rings are looked up
   when each widget is built, so a panel opened for the first time after a
   theme change is already in the new palette.
7. Dedicated foreground tokens keep contrast readable on solid fills:
   `ACCENT_FG` is used for text and icons on primary accent buttons, and
   `ACCENT_ALT_FG` for the purple sleep-timer accent.

**Newbie note:** the theme tables hold colours; widgets ask by name. Live
switching works like translating labels: every existing widget that still has
an old palette colour is told the matching new colour. The black video area
stays black in both themes because it is the player picture, not app chrome;
the idle "Nothing playing" placeholder therefore uses fixed light-on-black
colours and is refreshed explicitly after a theme switch.

---

### 4.6 Interface redesign: a calmer three-column workspace

**What you see:** the whole app has been visually reorganised into a simple,
modern desktop-player flow that works in both themes:

- **Header** — brand mark (`AuroraX`), the current item with a logo and
  status line, and quick actions (`Copy link`, favourite star, shortcuts `?`,
  settings). The old duplicate now-playing block was removed from the normal
  transport bar.
- **Three-column body** — the grouped navigation card on the left, the video
  stage in the middle, and the active section's content card on the right.
  Windows narrower than 1060 px shrink the navigation to a 64 px icon rail so
  the video and list keep their room.
- **Compact transport bar** — one row with playback buttons on the left, a wide
  seek bar in the middle and fullscreen / volume / sleep on the right. In
  player full screen, the same `ControlBar` is reused as a floating card with
  `show_now=True`, which restores the now-playing row, logo and favourite
  toggle.
- **Flat lists** — the shared Canvas list uses calm flat rows instead of zebra
  stripes, crisp rectangular hover/selection highlights, a slim accent edge marker on the
  currently playing row, a lighter header and a focus-ringed search box.
  Panels share consistent toolbar padding and primary/soft button grouping.
- **Styled dialogs** — modal dialogs share the same border/card language,
  accent icon badge, `ACCENT_FG` text on solid primary buttons, focus-ringed
  entries, and a segmented Dark / Light / System control in Settings.
- **Video stage** — when nothing is playing or playback is stopped, a calm
  placeholder with a play mark, "Nothing playing" (or the stopped item's title)
  and a short hint appears over the black stage. It hides as soon as video,
  channel logo or the animated audio artwork takes over.

**How it is organised:**

1. `ui/sidebar.py` now exports `NavigationSidebar` (the grouped navigation card
   with compact-rail support and live theme refresh) and `LibrarySidebar` (the
   right-hand content card that panels are added into). The order and grouping
   live in `SECTIONS` and `_NAV_GROUPS`, and also drive the `Alt+1…7`
   shortcuts.
2. `ui/controls.py` builds a single-row normal transport bar (`show_now=False`)
   and keeps the richer overlay variant for fullscreen (`show_now=True`). Both
   variants share the same state refresh, compact-width folding and clean
   shutdown.
3. `ui/video_view.py` adds `show_idle()` over the black stage without changing
   how mpv draws into the kept-mapped `surface`, or how the fullscreen overlay
   is positioned and shaped.
4. `ui/theme.py` refreshes the palettes (calm slate dark, paper light) and adds
   `ACCENT_FG`, `ACCENT_ALT_FG` and `ACCENT_SOFT_HOVER`; `ODD_ROW`/`EVEN_ROW`/
   `HEADER` are flat surface aliases now. `ui/widgets.py` adds
   `styled_entry()` (themed input with accent focus ring), updates the
   primary/soft/secondary/alt/danger/ghost button hierarchy, and tints primary
   button icons with `ACCENT_FG` (re-tinted on live theme switches).
5. `ui/main_window.py` wires the header, three columns, fullscreen column
   spanning and compact-navigation threshold (`_sync_nav_width`), and refreshes
   the navigation and new controls on live theme changes.
6. Panels, `ui/filter_bar.py` and `ui/now_playing.py` adopt shared spacing and
   input styling; `ui/media_list.py` paints flat rows with rounded
   hover/selection shapes; `ui/dialogs.py` uses the updated card, badge, button
   and entry styles.

**Why it matters:** the content you are actually using — video and the active
list — gets the full height of the window and shares it more generously with
the stage; navigation and actions are quicker to scan; and both themes keep
consistent contrast without one-off colours in individual widgets.

---

## 5. How it was verified

The optimisation work was validated with temporary standalone scripts that drove
the real classes, real libmpv and a virtual display. A permanent `pytest` suite
was then added under `tests/` during release preparation (`pytest`, or
`xvfb-run -a pytest` on Linux for the full-app smoke test). The original checks
and their results:

| Check | What it exercised | Result |
| --- | --- | --- |
| Quality settings and formats | All five qualities, invalid values, format strings, prefetcher quality change | Passed |
| Quality UI and live reload | Panel switch, Settings dialog, mpv `ytdl-format`, resume after reload, non-YouTube unaffected | Passed |
| Result quantity | 1–100 clamps, invalid text revert, stepper, re-search, Settings sync, pasted link bypass, save/load | Passed |
| Low-resource behaviour | Memory helper, mpv cache/buffer options, prefetch gate, `nice` prefix, logo download backoff, logo cache caps, adaptive polling, GIF unload/reload | Passed |
| UI resource behaviour | Lazy search, `favorite_uris()`, focus-paused GIF, unloaded hidden GIF, logo caps | Passed |
| Audio artwork | Local MP3 plays, 15 frames load and animate; stop hides art and frees frames; cover image wins over art; disabling art shows placeholder | Passed |
| Real playback | Headless YouTube playback at 360p and local video/audio with the new mpv settings | Passed, no playback errors |
| Visual spot-check | Screenshot of playing audio showing the animated artwork correctly | Passed |
| Theme modes | Palette parity/validation, mode resolution including System, live widget/canvas/ttk re-theming, saved light startup, Settings switch, live System follow | Passed (covered by `tests/test_theme.py`, `tests/test_settings.py` and `tests/test_integration.py`) |
| Interface redesign | Dark/light screenshots at 1280×780 and 900×640, compact navigation rail, active playback state, all dialogs and the fullscreen overlay under Xvfb | Passed after fixing light-mode idle-stage contrast and the fullscreen overlay centre column; refreshed README screenshots |
| Full test suite | Unit + real-libmpv engine + full-app smoke tests (`xvfb-run -a pytest`) and Ruff/pyflakes lint | **155 passed**, lint clean |

### Measured memory on the test machine

Test machine: 2-core Intel Celeron N3060, 3.8 GB RAM, Linux/X11, with a
virtual display for headless checks. Numbers are approximate and vary with
what else is running.

| Measurement | Result |
| --- | --- |
| Headless idle app RSS before this round | about 101 MB |
| Headless idle app RSS after this round | about 98 MB |
| After opening all library panels | about 114 MB |
| After also loading the animated artwork | about 117 MB |
| Live app RSS after relaunch (real window) | about 135 MB |
| mpv demuxer cache in low-memory mode | 16 MB forward + 4 MB back (was 64 MB + 16 MB) |
| mpv audio buffer | 0.5 s (was 0.2 s) |

The biggest playback win is not just the app’s own process size: it is the
combination of a **much smaller mpv cache**, **extra audio cushion**, and
**optional background work stopping** so the 3.8 GB machine stays out of
swap while Firefox runs.

---

## 6. File-by-file map

| File | What changed | Why (plain language) |
| --- | --- | --- |
| `aurorax/config.py` | Added `available_memory_mb()` and `low_memory()` | Lets other parts ask “is RAM tight right now?” |
| `aurorax/engine/mpv_engine.py` | Adaptive cache/readahead, `cache-pause`, `audio-buffer=0.5`, thread limits, YouTube quality option | Leaner mpv playback that survives CPU spikes |
| `aurorax/services/ytdlp.py` | Quality validation/format builder, `nice -n 10`, prefetch memory gate, quality-aware prefetcher | Chooses the right YouTube stream, runs yt-dlp politely, skips optional work under pressure |
| `aurorax/services/controller.py` | `set_ytdl_quality()` and resume logic | Changes quality immediately and keeps your place |
| `aurorax/services/logos.py` | Cache caps (256 total, 24 large), download backoff below 384 MB | Stops logo browsing from growing memory forever |
| `aurorax/storage/settings.py` | `youtube_quality` and `youtube_limit` validation/constants | Stores your choices safely; bad values fall back |
| `aurorax/storage/history.py` | `favorite_uris()` | Reads only what the stars need from SQLite |
| `aurorax/ui/panels/youtube_panel.py` | New row layout, quality selector, 1–100 stepper/entry, status, stretched list, removed presets, restyled controls | The visible YouTube improvements |
| `aurorax/ui/sidebar.py` | `NavigationSidebar` (Library / Live & Online groups, labelled card, 64 px compact rail, tooltips, live theme refresh) + `LibrarySidebar` content card | The redesigned navigation and right-hand content column |
| `aurorax/ui/controls.py` | Compact single-row normal transport (`show_now=False`), fullscreen overlay variant (`show_now=True`), compact-width folding, accent play button | Unified, roomier transport bar with no duplicate now-playing info |
| `aurorax/ui/video_view.py` | Lightweight `GifAnimation` (160 px, plain `PhotoImage`, lazy load, unload), animation start/stop, `show_idle()` placeholder, refreshable overlay bar | Cheap animated artwork that frees frames when hidden; calm idle stage |
| `aurorax/ui/main_window.py` | Header + three-column workspace, compact-nav threshold, wire quality setting, focus-aware animation pause, `gc.freeze()`, corrected artwork fallback, lazy panel access | Connects the redesign and keeps the UI thread light |
| `aurorax/ui/dialogs.py` | Settings rows for YouTube results quantity, video quality and segmented Theme control; unified cards, badges, buttons and focus-ringed entries | Makes the same choices available in Settings in the new visual style |
| `aurorax/ui/media_list.py` | Flat rows and crisp rectangular selection/hover highlights, accent current-row marker, lighter header and focus-ringed search; lazy search blob, `favorite_uris()`, duplicate binding fixes | Faster, calmer lists with less memory while browsing |
| `aurorax/core/metadata.py`, `aurorax/engine/mpv_engine.py`, `aurorax/services/controller.py` | Extract ICY/stream metadata (`icy-title`/`title`/artist) on mpv's metadata observer and expose a cleaned `stream_title` through the controller | Shows the current song or programme while TV/radio streams play |
| `aurorax/ui/filter_bar.py`, `aurorax/ui/now_playing.py`, `aurorax/ui/panels/*` | Shared spacing, focus-ringed filters, themed on-air strip and grouped primary/soft toolbar buttons | Consistent panel surfaces and controls |
| `aurorax/ui/tasks.py` | Outstanding-job counter and 100 ms active / 250 ms idle polling | Less idle CPU use for background tasks |
| `aurorax/ui/icons.py` | Glyph working copies capped at 128 px; tinted icons regenerated on theme change | Less image memory for icons; icons keep matching the active palette |
| `aurorax/ui/theme.py`, `aurorax/storage/settings.py` | Calm slate dark / paper light palettes, accent foreground tokens, mode resolution, live widget re-theming, `theme_mode` setting | User-selectable Dark / Light / System theme with readable contrast |
| `aurorax/ui/widgets.py` | Button hierarchy (`primary`/`soft`/`secondary`/`alt`/`danger`/`ghost`), `styled_entry()` focus ring, primary icon tinting, build-time palette tokens | Panels created after a live theme switch use the new theme |
| `aurorax/ui/main_window.py`, `aurorax/ui/sidebar.py`, `aurorax/ui/dialogs.py` | Startup theme, live switch, Settings → Appearance, icon/cache refresh | Makes the theme choice available and applies it across the window |
| `README.md`, `docs/ARCHITECTURE.md` | Document new features and low-memory behaviour | Keeps project docs accurate |
| `docs/CHANGES_EXPLAINED.md` | This guide | Plain-language record of everything changed |

Deleted: the Anime panel (`ui/panels/anime_panel.py`) and the YouTube preset
buttons/widgets. The seven remaining panels are Playlist, Folder, Recent,
Favorites, TV, Radio and YouTube.

Release-prep additions: `tests/` (unit tests for core logic, settings, M3U,
history, yt-dlp helpers and low-memory helpers, plus controller regression
tests with a fake engine, optional real-libmpv and full-app smoke tests), a
GitHub Actions workflow, Ruff lint configuration, `CHANGELOG.md`, README
screenshots, local `.venv` bootstrap in `run.sh`/`run.bat`, `yt-dlp` listed in
`requirements.txt`/`pyproject.toml`, `libs/README.md` for the Windows DLL
folder, and project metadata/ignore rules in `pyproject.toml` and
`.gitignore`. The About section in Settings links to the repository, YouTube
support now shows a clear hint when `yt-dlp` is absent, the last YouTube
search is remembered, Recent rows can be removed individually, and Tkinter
callback exceptions are written to the log. In-app branding uses **AuroraX**
(header wordmark, window title and dialogs); unused bundled images were
removed, and the bundled playlist README now records provenance and
redistribution cautions. The interface redesign also refreshed the README
screenshots and added an integration check for the fullscreen overlay layout.

---

## 7. Recipes for common future changes

| If you want to… | Look at these places (change them together) |
| --- | --- |
| Add or rename a YouTube quality | `storage/settings.py` (`YT_QUALITIES`, default), `services/ytdlp.py` (`_QUALITY_HEIGHTS`, `ytdl_format_for_quality`), `ui/panels/youtube_panel.py` (`_QUALITY_BY_LABEL`), `ui/dialogs.py` (`_QUALITY_LABELS`) |
| Change YouTube result limits | `storage/settings.py` (`YT_LIMIT_MIN/MAX/DEFAULT`), `ui/panels/youtube_panel.py` (`_clamp_limit` fallbacks), `ui/dialogs.py` (choices), `services/ytdlp.py` (`_SEARCH_LIMIT_MAX`) |
| Change when background work backs off | `services/ytdlp.py` (`low_memory(768)` in two places), `services/logos.py` (`low_memory(384)`), `engine/mpv_engine.py` (`< 1024`) — keep thresholds in this guide in sync |
| Make mpv use even less/more cache | `engine/mpv_engine.py` (`cache_mb`, `back_mb`, `readahead`, `audio_buffer`) |
| Resize the animated artwork | `ui/video_view.py` (`GifAnimation(..., max_size=160)` default) — it unloads when hidden |
| Add a sidebar section | `ui/sidebar.py` (`SECTIONS` and `_NAV_GROUPS`), `ui/main_window.py` (`_ensure_panel`), plus a new panel class and `README.md` |
| Change sidebar grouping or order | `ui/sidebar.py` (`SECTIONS` for order/labels/tooltips, `_NAV_GROUPS` for the visible headings); `Alt+1…7` follows `SECTIONS` automatically |
| Change when navigation/transport collapse | `ui/main_window.py` (`_sync_nav_width`, 1060 px threshold), `ui/sidebar.py` (`set_compact`), `ui/controls.py` (`_apply_compact_layout` for the transport bar) |
| Edit the video-stage placeholder | `ui/video_view.py` (`show_idle`); keep light-on-black fixed colours and refresh them in `App._apply_theme_mode` |
| Add a persisted setting | `storage/settings.py` (field + validation), `ui/dialogs.py` (control), `ui/main_window.py` (`_apply_settings_changes`) |
| Add or change a theme colour | `ui/theme.py` (both `DARK_PALETTE` and `LIGHT_PALETTE` plus the matching module-level token and `tests/test_theme.py`) and use `theme.TOKEN` in widgets; use `ACCENT_FG`/`ACCENT_ALT_FG` on solid accent fills |

---

## 8. Good to know / limits

- All of this is automatic. There is no “low memory mode” switch to
  remember: the app checks free RAM and adapts.
- **mpv cache is chosen at launch.** If RAM was tight at launch, it keeps the
  16 MB cache for that session even if you later close Firefox. Restart to
  re-measure.
- Prefetch and logo backoff are best-effort. If the OS cannot report free
  memory, they stay enabled (normal performance) rather than blocking work.
- YouTube quality changes made on the tab update the live setting at once,
  and are written to `settings.json` when settings are saved (normal exit or
  Settings → Save).
- The navigation card collapses to a 64 px icon rail below 1060 px window
  width; the normal transport bar folds the volume percentage below ~900 px
  and the Sleep label below ~860 px (the fullscreen overlay has its own
  thresholds). All controls remain usable and reachable via tooltips.
- The idle "Nothing playing" placeholder over the video stage keeps fixed
  light-on-black colours because the stage stays black in both themes.
- **`Best`** on YouTube can mean a high-resolution stream that is much harder
  to decode and much larger to download. On this class of machine, leave the
  selector at **360p/480p**, or **720p** when Firefox is closed.
- The redesign changed only presentation: playback, queue, storage and engine
  behaviour were left untouched.
- The standalone scripts used to validate the original optimisation work were
  not committed; `tests/` contains the permanent `pytest` suite (logic tests,
  mocked yt-dlp wiring, low-memory helpers, plus an optional real-libmpv engine
  test and full-app smoke test). `README.md`'s test commands match the files in
  this repository.


---

## 9. TV/radio now-playing metadata, EPG and header polish

### What changed

| Area | Before | After | Why it matters |
| --- | --- | --- | --- |
| TV/radio "now playing" | Often showed only the channel name, even while a song or film was on | Header, window title, fullscreen overlay and TV/Radio on-air strip show the current **song or programme/film/series title** while the channel name stays underneath | You can see what is playing without switching to the TV/Radio tab |
| Stream metadata | Only generic stream tags when a stream exposed them | mpv ICY metadata **plus** station providers for RTL 102.5, Radio Italia and Radio Bruno, **plus** XMLTV EPG schedules for TV channels | Works for music radio, music TV and ordinary TV listings |
| EPG guide links | M3U `x-tvg-url` guide links were dropped when importing | `guide_url` is kept per channel, saved in history schema v3 and written back when saving playlists | A channel keeps its programme guide after replaying or favouriting it |
| Channel matching | Playlist ids had to match the guide id almost exactly | Matching ignores punctuation, quality tags (`HD`, `SD`, `4K` etc.), alias words (`TV`, `Italy`) and epgshare country versions (`.us` ↔ `.us2`), while keeping `+` timeshift channels separate; title fallback covers remaining mismatches | Common channels such as Rete 4, Canale 5, La7, TV8, Cielo, Giallo, US and Canadian channels now show their current programme |
| Stale guide URLs | Several bundled epgshare filenames returned 404 | The bundled list uses current guide links, and the EPG service remaps known renamed files (`US1` → `US2`, `CA1` → `CA2`, ...) | Fewer failed downloads and more channels with listings |
| Radio Bruno TV | Stream had no usable song metadata | Uses XDevel's public current-song API (`NO DOUBT - IT'S MY LIFE` style), falling back to the current programme name (`Drive Time`) | A station that previously showed nothing now shows what is on |
| Header logo | 40 px artwork was placed in a 38 px label, cropping its right/bottom edge | Label and artwork both use 40 px; idle app icon matches | The top-left/now-playing logo sits cleanly in its square |
| Guide parsing performance | Building a full DOM for a 50–80 MB guide was slow | A small purpose-built XMLTV scanner with cached timestamp parsing; first US guide load takes a few seconds in the background | Playback is never blocked; the title appears as soon as the lookup finishes |

### How the pieces fit

1. **mpv metadata** — when a stream publishes an ICY title (`Artist - Song`),
   `MpvEngine` observes mpv's `metadata` property and caches the cleaned
   `stream_title`. Callbacks stay on mpv's thread; the UI only reads the cache.
2. **Station providers** — `NowPlayingService` recognises RTL 102.5, Radio
   Italia and Radio Bruno from the title/URL. RTL 102.5 reads song info
   embedded in its HLS segments (with its public API as fallback), Radio
   Italia reads its `onAir` JSON, and Radio Bruno reads XDevel's
   `meta1.xdevel.com` current-song endpoint with the programme endpoint as a
   fallback.
3. **XMLTV EPG** — `EpgService` downloads the linked guide in a background
   thread, caches it under `<AURORAX_HOME>/data/epg`, and parses only the
   current time window. `core/epg.py` turns each `<programme>` into a small
   `Programme` record and picks the one airing now. The controller discards
   stale results when you switch channels or stop (`_now_generation` +
   `SimpleQueue` drained in `pump()`), and resets on playback errors or
   track-end.
4. **Display** — `NowPlayingBar`, the header and the fullscreen overlay
   promote `controller.stream_title` above the channel name; when the song or
   programme clears, they fall back to the channel name. Live ICY metadata
   takes precedence over provider/EPG titles.

### Limits to know

- EPG only works for channels that have both a guide link and an id/title that
  appears in that guide. Many small local Italian channels are not in the
  epgshare national list, so they still show just their channel name.
- Station providers are broadcaster-specific. Other radio/TV streams show
  metadata when their own stream exposes ICY tags; otherwise they keep the
  channel name.
- The first lookup for a large country guide may take a few seconds while it
  downloads and parses in the background; cached guides and later channels
  use the in-memory schedule.

### New/changed files in this round

| File | What changed | Why (plain language) |
| --- | --- | --- |
| `aurorax/core/metadata.py` | Clean/extract ICY and embedded ID3 song metadata | Turns messy stream tags into a readable title |
| `aurorax/core/epg.py` | XMLTV scanner, time parser, canonical channel-id matching, title fallback helpers | Pure logic for "what is on this channel now?" without GUI or network code |
| `aurorax/services/epg.py` | Guide download/cache, stale URL remapping, full-window parse, title fallback | Supplies programme data off the UI thread and remembers downloaded guides |
| `aurorax/services/now_playing.py` | `NowPlayingService` with RTL 102.5, Radio Italia and Radio Bruno providers + EPG fallback | Fills in song/programme titles for streams that do not expose ICY metadata |
| `aurorax/services/controller.py` | Async now-playing lookup thread, generation guard, `stream_title` precedence, reset on start/stop/error/end | Keeps slow network lookups away from the UI thread and ignores stale results |
| `aurorax/engine/mpv_engine.py` | Metadata observer caches `stream_title` | Captures ICY titles from mpv without touching Tk from mpv's thread |
| `aurorax/storage/m3u.py` | Reads `x-tvg-url`/`url-tvg`, assigns `guide_url` per item, writes it back | Preserves EPG links through playlist import/export |
| `aurorax/storage/history.py` | Schema v3 adds `guide_url` with v1/v2 migrations | Replays and favourites keep their TV guide link |
| `aurorax/ui/main_window.py`, `controls.py`, `now_playing.py` | Promote stream title, fixed 40 px header logo, real app icon in header/idle states | The visible improvements in the header, overlay and TV/Radio strip |
| `aurorax/resources/playlists/freetv.m3u8` | Current guide links (`US2`, `CA2`, `SA2`, ...); dead guide links removed; Radio Bruno TV entry | More bundled channels get programme listings |
| `tests/test_epg.py`, `tests/test_now_playing.py`, `tests/test_metadata.py`, `tests/test_m3u.py`, `tests/test_history.py`, `tests/test_controller.py`, `tests/test_integration.py` | Coverage for EPG matching/caching, station providers, guide persistence, async controller flow, title display and icon sizing | Locks in the new behaviour and prevents regressions |

---

# What We Changed Later (2026-12-22 / 23)

This section covers the follow-up round in plain language. For the older
redesign, YouTube controls and low-memory work, see the sections above.

**Short version:** you can now select several rows at once, move rows around,
drop files onto the window, pick up a video where you stopped, see what is up
next in the queue, save links for later, and use a few extra playback controls.
Full screen also hides the mouse pointer together with the controls.

## 1. Working with more than one row at a time

Every list now understands **multi-selection**:

- Hold **Ctrl** and click to add or remove individual rows.
- Hold **Shift** and click (or use `Shift+↑/↓`) to select a range.
- Press **Ctrl+A** to select all visible rows.

Once rows are selected, the toolbar buttons, the keyboard shortcuts and the
**right-click menu** act on all of them at once:

- `Delete` removes the selected rows (Playlist, Recent, Favorites).
- `S` stars them (adds them to Favorites).
- `A` adds them to the Playlist (Radio, TV, YouTube, Watch Later).
- Right-click shows a rounded themed menu with *Add to Playlist*, *Star*,
  *Save for Later*, *Start from beginning* (Recent) and *Remove*.
  There is intentionally no *Play* item in that menu so a stray click cannot
  start a stream by accident; double-click or `Enter` still plays.

## 2. Reordering the Playlist and Favorites

Both the **Playlist** tab and the **Favorites** tab can be reordered:

- Use the **Move Up / Down** buttons, `Alt+↑/↓`, or `Ctrl+Shift+↑/↓` to move
  several selected rows as a block.
- Or simply **drag a row** up/down — a blue line shows where it will land.
- Favorite order is saved in SQLite, so your arrangement survives restarts.

## 3. Drag and drop from your desktop

You can drag media files, `.m3u`/`.m3u8` playlists, or stream/YouTube links
from your file manager or browser straight onto the AuroraX window. The right
card border lights up while you drag, and dropped items are added to the
Playlist. This uses the small `python-tkdnd` library included in the
requirements, so no extra setup is needed. The **Files**, **URL** and
**Import** buttons in the Playlist still work the same way.

When a playlist is imported, dropped or expanded, **Settings → Window &
behaviour → When adding a playlist** decides whether it is **appended to**
the current Playlist (the default) or **replaces** everything in it. Dropped
media files and stream links still append. The Watch Later toolbar is laid out
tightly against its search box, with status messages taking space only while
something is shown.

## 4. Resume playback (local files and YouTube)

If you stop a video at `4:55` and play it again later, AuroraX starts at
`4:55` and briefly shows *Resumed at 04:55* in the header.

- The **Recent** tab shows a small accent badge like `04:55 / 23:40` for items
  that have a saved position. Right-click → *Start from beginning* clears it.
- **Live TV/IPTV and radio are never resumed** — only on-demand media with a
  finite duration (local files, YouTube videos and similar VOD streams).
- YouTube links pointing at the same video (`youtu.be/...` and
  `youtube.com/watch?v=...`) share one saved position.
- When a video reaches the end, its saved position is cleared so it starts from
  the beginning next time. Switching to a different video never copies the
  previous video's position onto the new one.
- Settings → Playback → **Resume playback** turns the feature off if you prefer.
- Positions live in SQLite schema v4 (`playback_positions`); older history
  databases are upgraded automatically.

## 5. Up Next, Watch Later and the other new controls

| Feature | What it does |
| --- | --- |
| **Queue** button (or `Q`) | Opens the *Up Next* dialog showing the playback queue with Play, Up, Down and Remove |
| **Watch Later** tab | Shows links saved with right-click → *Save for Later*; click again to remove. Saved YouTube playlists open into their videos (with a back button/breadcrumb) so you can play a chosen video, while ordinary links play directly |
| **TV Now / Next strip** | Shows the current and upcoming programme from the cached XMLTV guide for the playing channel |
| **Radio Sort** button | Sort stations by Popular, Most votes, Bitrate or Name A–Z (remembered between runs) |
| **`1×` speed button** | Cycles playback speed through 0.75×, 1×, 1.25×, 1.5×, 2× |
| **Audio normalization** | Settings toggle applying mpv's `dynaudnorm` filter to level out quiet/loud passages |
| **Favorites Import / Export** | Save your starred channels/tracks as an M3U file or star everything from an M3U file |
| **Playlist restore** | The working playlist, last played item and local resume point are restored when AuroraX starts |
| **EPG cache pruning** | Cached guide files older than 60 days or over 150 MB are cleaned up at startup, like the logo cache |

## 6. Full-screen cursor

When full-screen controls fade away after inactivity, the **mouse cursor now
hides with them**. Moving the mouse wakes both the controls and the cursor;
leaving full screen always restores the normal cursor.

## 7. New/changed files in this round

| File | What changed |
| --- | --- |
| `aurorax/core/metadata.py`, `aurorax/core/models.py` | `resume_key()` canonical YouTube IDs, `is_resumable()` live-stream guard |
| `aurorax/storage/history.py` | Schema v4 `playback_positions`, `set_favorites_order()`, position helpers |
| `aurorax/storage/playlist_state.py` | Defensive JSON snapshot of the working playlist and resume point |
| `aurorax/services/controller.py` | Throttled position saving/restoring, loaded-item tracking, speed and normalization commands |
| `aurorax/services/epg.py`, `aurorax/core/epg.py` | `lookup_with_next()`, `next_programme()`, startup `prune_cache()` |
| `aurorax/services/radio_browser.py`, `aurorax/storage/settings.py` | Radio sort orders, `resume_playback`, `playback_speed`, `audio_normalize`, `radio_sort` |
| `aurorax/ui/media_list.py`, `aurorax/ui/popup_menu.py` | Multi-selection, drag reordering, batch keys/context menu, resume badges |
| `aurorax/ui/panels/watch_later_panel.py`, `aurorax/ui/queue_dialog.py` | New Watch Later tab and Up Next dialog |
| `aurorax/ui/panels/{playlist,favorites,recent,radio,tv,youtube,folder}_panel.py` | Batch/reorder/star/import-export/EPG/sort wiring |
| `aurorax/ui/main_window.py`, `aurorax/ui/video_view.py`, `aurorax/ui/controls.py`, `aurorax/ui/dialogs.py` | tkdnd drop target, resume notices, full-screen cursor hiding, scrollable shortcuts dialog, new Settings rows |

## 8. Mini player and the queue dialog

- **Mini** in the header (or `Ctrl+Shift+M`) turns AuroraX into a small
  340×230 window centered on the screen, on top of other apps, with just the
  video and a tiny play / previous / next / restore bar. Great for keeping an
  eye on a video while working. Click the expand button (or press `Ctrl+Shift+M`
  again) to get the full window back at its previous position and size.
- The **Up Next** dialog no longer has an extra `✕` button in its toolbar —
  use the window's normal `×` or `Esc` to close it, just like other pop-ups.

The mini transport is docked in the mini window as a normal bottom strip, so
it moves together with the window with no lag and no separate floating popup.
Its buttons are mute/unmute, previous, play/pause, next and restore.

Closing from mini mode uses the window's normal `×` button; any dialog too big
for the tiny mini window (such as "Something is playing. Quit anyway?") is
centred on the screen instead of spilling over it.

## 9. Downloading YouTube videos

Right-click any YouTube video in **any** tab and choose **Download video**:
AuroraX saves it into `~/Downloads/AuroraX` (changeable in Settings →
Downloads) and shows the percentage in the header as it downloads.

By default a small quality dialog asks which quality to use each time
(360p / 480p / 720p / 1080p / Best). In Settings → Downloads you can switch to
*Use YouTube quality* to skip that prompt and reuse the playback quality
setting. Downloads run in the background, so you can keep using the app while
they finish.

The new **Downloads** section (`Alt+6`) lists everything in the download
folder: double-click/Enter plays a file, search finds it, **Open Folder**
opens your file manager, and **Remove** / **Clear** ask for confirmation before
deleting files from disk. The usual right-click actions (Add to Playlist, Star,
Download for YouTube links) also work there.

### Playlist downloads get their own folder

Choosing **Download all** on a YouTube playlist now expands it and saves its
videos in a subfolder named after the playlist inside your downloads folder,
for example `~/Downloads/AuroraX/Morning Lo-Fi/`. Unsafe filename characters
are sanitized, long titles are shortened safely, duplicate playlist names in
one batch get ` (2)`, ` (3)` and so on, and downloading the same playlist
again reuses its existing folder. The **Downloads** tab also scans these
playlist subfolders and shows the folder name in the group column, so mixed
downloads stay neatly separated; startup cleanup covers these folders too
while keeping partial files for any download queue that will resume.

The **Playlist** tab has its own **Download all** button next to the row
controls. It looks through everything in the working Playlist and downloads
all YouTube videos (through the normal queue) and YouTube playlist links
(expanded into playlist-named folders). Local files, radio/TV streams and
other links are left alone; if the Playlist contains no YouTube items, the
status line says so instead of opening a download dialog.

### Download progress, thumbnails and full-name tooltips

- The **Downloads** tab now keeps a small progress row (with the video's
  thumbnail, title, bar and percentage) for every active download, so you can
  always see how far along it is without watching the header.
- The download popup shows a **thumbnail** of the video and lets you choose
  **Video + audio**, **Video only** or **Audio only** before downloading,
  alongside the quality.
- Hover over any row in any list to see a tooltip with its **full title**
  (and group), even when the row text is shortened to fit.

### Sequential downloads and full-size thumbnails

- Selecting several YouTube videos now queues them and downloads **one at a
  time** in order. The header and the Downloads tab progress row show
  `2 of 31 · 29 queued` so you always know which item is active and how many
  are waiting. Only the current download gets a progress row, so the
  Downloads list stays fully scrollable even for large batches.
- The thumbnail images in the download options dialog and progress rows are
  now sized to their full 160×90 / 64×36 resolution (CustomTkinter labels
  otherwise default to 28 px tall and clip them).

### Pause, resume and cancel downloads (and why 0% could sit still)

- While a download is active, its row in the **Downloads** tab now has two
  buttons: **Pause/Resume** (the icon flips between pause and play) and
  **Cancel** (the square stop button). Pausing suspends the yt-dlp/ffmpeg
  process immediately so it stops using bandwidth; resuming continues from the
  same spot. Cancelling stops it, deletes the partial files created by that
  attempt, and starts the next queued video if there is one.
- The percentage used to stay at **0%** for the whole download because the
  internal yt-dlp command was launched with `--no-progress`, which silenced
  every progress line the app was parsing. That flag is gone; yt-dlp now emits
  progress about once a second, and the row shows `Starting…` (with `…` instead
  of `0%`) while yt-dlp is still resolving the video links, so you can tell the
  difference between preparing and downloading.

### Thumbnails in the Downloads list

- Downloaded YouTube files previously appeared in the **Downloads** tab with
  only a letter avatar, because the list only had a path. Since yt-dlp names
  saved files as `Title [video_id].ext`, the Downloads tab now extracts that
  video ID and loads the YouTube thumbnail through the same cached logo service
  used everywhere else. Files without a YouTube ID fall back to the letter
  avatar as before.


## 10. YouTube Playlists, saved searches, mini position and TV placeholders

### 10.1 YouTube Playlists instead of Live

The YouTube category switch is now **Videos / Video music / Playlists**. The
old **Live** mode was removed; anyone whose settings file still says `live`
is migrated automatically to `playlists` when settings load.

In **Playlists** mode, `yt-dlp` searches YouTube’s playlist-filtered results.
Each row shows the playlist thumbnail, title, channel and number of videos.
YouTube does not always include the video count in its search response, so
AuroraX fills missing counts with a few lightweight parallel lookups — if one
fails, the row still works without a count.

Double-clicking (or pressing Enter on) a playlist opens its videos **in the
same list**. A `← Playlists` button and a breadcrumb (`Playlist · Channel`)
appear above the list, and going back returns to the exact search results or
saved-playlists view you came from.

While browsing playlists you can:

- **Play all** the videos in the selected/first playlist, or **Add all** of
  them to the working Playlist.
- **Save** / **Saved** toggle the playlist in SQLite (the same `saved_playlists`
  table Watch Later uses, filtered to YouTube playlist URLs).
- Open **Saved playlists** to see saved lists again after a restart, then
  double-click to reopen one.
- Right-click a playlist and choose **Download all** (the playlist is expanded
  in the background first, then its videos join the normal one-at-a-time
  download queue; each playlist is saved into its own playlist-named
  subfolder inside the downloads folder).

Saved YouTube playlists in the **Watch Later** tab also open into their videos
when activated, using the same back button + breadcrumb and background
expansion, so you can choose a video from a saved playlist and play it; normal
saved stream links still play directly.

Every list row’s right-click menu also has **Copy link** (or **Copy links**
for a multi-selection, one per line).

### 10.2 Remember last search setting

Settings → **YouTube & streaming** has a **Remember last search** switch. It
is on by default, matching the old behaviour. Turn it off and AuroraX:

- clears any stored YouTube search query immediately,
- ignores a previously stored query on the next start, and
- does not save new searches while the switch is off.

The setting is validated like the other booleans (`youtube_remember_query` in
`storage/settings.py`), and the search box stays empty until you type in it.

### 10.3 Mini player position

Entering mini mode now opens a 340×230 mini window centered on the visible
virtual screen (clamped inside it if the screen is smaller than the mini
window). Exiting preserves the full window’s saved geometry (position and size),
even if you moved the mini window around. The docked mini transport is
unchanged.

### 10.4 TV tab placeholders disappearing on first open

**Symptom:** the TV tab’s search placeholder (`Channel name or tag…`) and
`Country…` placeholder were blank when the tab first opened. They only appeared
after clicking into each field and clicking elsewhere.

**Cause:** CustomTkinter’s `CTkEntry` inserts its placeholder as the real entry
text and reports `get() == ""` while the placeholder is active. On first build
the TV panel immediately loads the playlist and calls `RemoteFilterBar.reset()`,
which unconditionally called `delete(0, "end")`. That erased the placeholder,
while CTkEntry still believed the placeholder was active.

**Fix:** empty-field clears now only call `delete()` when `get()` is non-empty.
This protects the TV filter bar as well as the list/YouTube search clears and
Settings URL/folder entries that had the same latent pattern. Regression tests
assert the placeholders are still visible right after building the TV panel and
after resetting its filters.


## 11. Current-track search, renaming downloads, resumable downloads and YouTube toolbar

### 11.1 Search what is playing on the YouTube tab

The YouTube tab now has a small **music-note button** between **Search** and
the clear `✕` button. Clicking it builds a search from the radio, TV or audio
track that is currently playing and runs a normal YouTube search with it.

Where does the song name come from?

- For live streams, `PlayerController.stream_title` already combines mpv's
  ICY metadata (the `Artist - Song` / `Song - Artist` tag many stations send),
  station song providers and programme metadata.
- Live metadata also works while watching TV. For a music channel such as
  **RTL 102.5** the station provider reads the current song even though the
  item is a TV/video stream, so its song can be searched directly.
- For local audio files, the file's title is used instead because there is no
  live stream tag.
- If a TV/video channel has no live metadata, the button does **not** search
  for its channel/programme name; it shows "No song information is
  available…" instead.
- If nothing is playing (or playback is stopped), it says so and leaves the
  current search box and results alone.

The query-building rule lives in the pure `core.metadata.track_search_query()`
helper, so it can be unit-tested without opening the app. The panel switches
back from a drilled-in playlist to normal results through the existing
`_search()` flow and respects the current Videos / Music / Playlists mode.

### 11.2 Rename files in the Downloads tab

Right-click a single file in **Downloads** and choose **Rename** (or select it
and press `F2`). A themed one-field dialog opens with the current file name
selected, and the file's extension is always kept.

- Type a new base name (for example `Summer Holiday`) — even if you type
  `Summer Holiday.mp4`, AuroraX stores `Summer Holiday.mp4` instead of
  doubling the extension.
- Empty names, `.` / `..`, slashes, control characters and an existing
  destination file are rejected with a clear themed dialog; a name that differs
  only by letter case is allowed.
- After a successful rename the Downloads list refreshes and selects the
  renamed row again.
- The file's records in SQLite move with it: Recently Played, Favorites and its
  saved resume position are updated so badges and stars do not disappear.
- Other tabs do not expose Rename yet; the action appears only where a panel
  provides a rename handler (currently Downloads).

### 11.3 Resume interrupted downloads after closing the app

Closing AuroraX while a download is running no longer throws the work away.
The app now treats an interrupted download like a paused one that can survive
a restart:

1. When the app closes, it **interrupts** the active yt-dlp/ffmpeg process
   (killing it so it cannot keep writing in the background) but **keeps** its
   partial files.
2. The active job and every queued job are saved to
   `<AURORAX_HOME>/data/download_queue.json` in running order, together with
   the URL, title, download folder, quality, content type (`video`,
   `video_only` or `audio_only`) and batch position.
3. On the next launch, AuroraX reloads that queue and starts the interrupted
   video again with yt-dlp's `--continue` support. Because the partial files
   are still there, it carries on from roughly where it stopped instead of
   starting at 0%, then continues the remaining queued videos in order.

Where the files live:

- **Partial media** stays in a hidden `.incomplete/` subfolder inside your
  downloads folder (`~/Downloads/AuroraX/.incomplete/` by default). This keeps
  the main Downloads view tidy while staying on the same filesystem, so moving
  the finished file into place is instant. yt-dlp is told about it with
  `--paths temp:<folder>/.incomplete` and its output template is relative so
  the final media still lands in the normal downloads folder.
- **Queue state** is small metadata stored in `data/download_queue.json` with
  the same atomic write helper used for settings and the working playlist. A
  corrupt or half-written state file is moved aside as
  `download_queue.json.corrupt` and the app simply starts with an empty queue.

What still cleans up, and what is safe?

- **Cancel** on a progress row is different from closing: cancelling deletes
  that job's partial files from `.incomplete/` and removes it from the queue,
  then starts the next item. A failed download also clears its partials.
- After a completed download, any leftover temporary files in `.incomplete/`
  are cleared and the finished file is moved into the downloads folder.
- At startup, AuroraX removes orphaned temporary files (`.part`, `.ytdl`,
  `.part-Frag…`, and ffmpeg `.temp`/`.orig` files next to a yt-dlp `[video_id]`
  marker) when no saved queue needs them. If a saved queue is present,
  `.incomplete/` is kept so the active download can resume.
- Completed media is never deleted, including files you renamed to something
  like `holiday.temp.mp4`. The Downloads list also hides temporary files while
  a download is active, so only finished files appear as playable rows.
- On Windows the `.incomplete` folder is also marked hidden on a best-effort
  basis.


### 11.4 Download, Watch Later and Select all buttons on the YouTube tab

The YouTube tab's playback row now has a **Download** icon button (after
Star), and its results row has a **Select all** button plus a **Watch Later**
bookmark button (before Copy and Refresh). All act on the selected row(s):

- **Download**: selected video rows go into the normal download queue
  (quality prompt or the reused YouTube quality setting); selected playlist
  rows are expanded in the background first, then their videos join the same
  queue. If you select a mix of videos and playlists, both actions run. With
  nothing selected, the status line asks you to select a video or playlist
  first.
- **Watch Later**: saves the selected result(s) to the Watch Later tab. If
  every selected item is already saved there, clicking the button removes
  them again, matching the right-click *Save for Later* action. Works for
  videos, playlists and rows in the Saved playlists view.
- Download and Watch Later are disabled while the results list is empty and
  reuse the existing download / Watch Later wiring instead of duplicating
  download or database code.
- **Select all** (the checkbox-with-tick icon that fills the remaining gap in
  the results row) selects every row in the current list and reports e.g.
  `Selected all 12 results.` in the status line, so you can select all search
  results and then press Download or Watch Later for a batch action. It is
  disabled when the list is empty.


### 11.5 Reliability fixes for downloads, logos, shortcuts and radio metadata

- **Disappearing logos**: Tk image objects must stay referenced by a live widget
  or canvas row. The header brand mark, header artwork, audio-stream logo and
  painted list rows now keep their own references, so they stay visible even
  when the logo cache rotates out an old entry.
- **Shortcuts in full screen**: the floating full-screen controls are their own
  window and can own keyboard focus. That window now gets the same playback
  shortcut bindings, and hiding/fading/exiting/closing it returns focus to the
  main window so `Space`, `F`, `Esc`, `M`, seek and other shortcuts keep
  working without an extra click.
- **Radio/TV song metadata**: Radio 105's rich `Title~Artist~~Year~ISRC~…` ICY
  tags are shown as a normal `Artist - Title` (or nothing when the fields are
  empty), and provider matching is exact so similarly named stations no longer
  show another station's song.
- **Download progress and completion**: fragmented streams report progress from
  completed fragments rather than a misleading early 100% estimate, a second
  format restarts the bar, and the UI holds at 99% until the final file is
  verified before showing 100%. Direct HTTPS DASH streams are preferred over
  slow/expiring HLS ones. Finally, a temporary `AURORAX_HOME` (tests or probes)
  now also isolates the default download folder, so it cannot remove partial
  fragments belonging to a running app in the real `~/Downloads/AuroraX`.

### 11.6 Watch Later playlist drill-down and playlist download folders

- **Watch Later playlists** now open like playlist rows in the YouTube tab:
  activating a saved YouTube playlist expands it through `expand_youtube()` on
  `TaskRunner` into a video list with a **Watch Later** back button and
  playlist breadcrumb. A selected video is played from that list; Remove/Clear
  are disabled while browsing the playlist, an active saved-list search is
  cleared and restored on return, and an empty/failed expansion returns to the
  saved list with a clear error dialog. Ordinary saved links are unchanged.
- **Organized playlist downloads**: **Download all** expands every selected
  playlist and routes each video into a sanitized playlist-named folder inside
  the downloads folder (`safe_folder_name()` handles invalid characters,
  reserved Windows names, trailing dots/spaces and length limits; duplicate
  titles in one batch get numbered suffixes, existing folders are reused).
  The **Downloads** tab scans those subfolders, displays the folder as the
  row group, and removes empty playlist folders after deletions; startup
  cleanup covers playlist subfolders while keeping `.incomplete/` partials for
  queued downloads that will resume.

### 11.7 Reliable M3U drops, playlist append/replace setting and Watch Later spacing

- **Dropping M3U/M3U8 files** now works end to end: the drop handler
  submits the background `parse_m3u_file()` on `App.tasks` (it previously used
  a non-existent `_tasks` attribute, so dropped playlists failed), decodes
  `file://` URIs and percent-encoded paths, parses the playlist and loads its
  entries into the Playlist tab with a status message.
- **When adding a playlist** in Settings → Window & behaviour chooses between
  **Append to playlist** (the default) and **Replace playlist**. The setting
  applies when a playlist is imported through the Playlist tab, dropped onto
  the app, or expanded from a YouTube/playlist link, so replacing swaps the
  current Playlist items for the incoming playlist while ordinary files and
  stream links still append.
- **Watch Later spacing**: the status label is now hidden (grid-removed) when
  empty and the panel's search row has no extra top padding, bringing the
  toolbar buttons and search box together without changing other panels.

### 11.8 Download all from the Playlist tab

- The **Playlist** tab now has a **Download all** button beside the reorder
  controls and favorite star. It finds every YouTube video and playlist link
  in the working Playlist and sends them through the existing download flow:
  videos join the sequential download queue, while YouTube playlist rows are
  expanded and saved into playlist-named folders. Local files, radio/TV
  streams and other links are ignored; if there is nothing downloadable, the
  status line explains that instead of opening a download prompt. The old
  “or drag rows” hint moved into the **Move** label’s hover tooltip to keep
  the row compact at the sidebar width.


### 11.9 Playlist edits saved immediately, clearer icons and reliable YouTube playback

- **Why an abrupt restart could bring back an older Playlist or search**:
  AuroraX used to write the working Playlist and some YouTube settings only
  when the window closed normally. If the app was forced to stop (or the
  machine shut down), the last saved copy could be older than what was on
  screen. The working Playlist is now saved right after every intended change
  — adding, importing, clearing, removing, reordering, dragging or adding from
  another panel — and the YouTube tab saves its query, mode, result count and
  quality as soon as they change. Turning off **Remember last search** clears
  any stale saved query straight away.
- **Safer restore**: applying the saved Playlist at startup no longer counts
  as a new edit, and a saved resume time is only attached to the exact item it
  belongs to. If the saved “currently playing” item is no longer in the
  Playlist, AuroraX restores the list without pretending the first row should
  resume from that old time.
- **Playlist toolbar icons and spacing**: **Download all** uses the
  tray-with-down-arrow download icon, Playlist **Import** uses a separate
  playlist-style icon, and the **Downloads** navigation button uses the
  download icon too. **Download all** now has a visible gap before the
  favourite star so the two controls are not crowded together. The separate
  **Move** caption was removed (the **Up**/**Down** buttons and their tooltips
  still explain reordering) so both reorder labels display in full instead of
  **Down** being clipped at narrow sidebar widths.
- **YouTube playback fixes**: recent YouTube failures in the log — *Sign in
  to confirm you're not a bot*, EDL “could not open source file”, unknown or
  unsupported file format, and no video/audio streams selected — came from
  yt-dlp mixing results from several YouTube player clients in one lookup.
  AuroraX now asks one client at a time in search/expand/resolve commands,
  tries the next client if the first is checked or returns an unusable format,
  and gives mpv the same single-client setting. Downloads may still offer both
  reliable clients together because yt-dlp merges download formats safely.
  Finally, if mpv's own lookup still fails on a YouTube item, AuroraX resolves
  one fresh direct stream in the background and retries playback once. If that
  also fails, you get the normal stopped state with **Retry / Next** instead of
  silently skipping through a list.


### 11.10 Making the right-side panel card rounded corners visible

The right-side content card already set `corner_radius=14`, but its
transparent content wrapper and panel frames filled the whole rectangle. In
CustomTkinter those transparent frames still paint a rectangular background,
which covered the rounded corners and outer border. Inset the wrapper by 5 px
inside `LibrarySidebar` (matching the left navigation card's inset approach),
so the rounded card and border show around the list panel. The Playlist toolbar
button gaps were tightened from 4 px to 2 px to keep the sixth button fully
visible inside the narrower content area; a screenshot check confirmed rounded
corners on all four sides and no clipped toolbar buttons.

### 11.11 Making the player card rounded corners visible

The player card (`VideoView`) already asked for `corner_radius=14` and a 1 px
border, but the embedded `surface` frame that mpv draws into filled the whole
rectangle. The surface is now placed 1 px inside the card and clipped to a
rounded rectangle (`radius - inset`) with the X11 Shape extension or
`SetWindowRgn` on Windows. Clipping the surface also clips mpv's descendant
video window, so video frames no longer paint over the rounded corners. The
shaping helper takes `include_parent=False` for embedded windows so it clips
only the surface, not the surrounding card. When shaping is unsupported or
fails (for example macOS), the surface falls back to a safe square inset
(`ceil(r * (1 - 1/sqrt(2)))`, 5 px for the 14 px radius) so square video corners
stay inside the rounded card. Fullscreen and mini mode use `corner_radius=0`,
`border_width=0` and reset the surface to the full rectangle; returning to the
normal layout restores the inset and rounded clip. Clipping is scheduled on
idle after configure/resize events with a cached signature so repeated X11 calls
are avoided.

### 11.12 Downloads star button fit and refreshed README screenshots

The Downloads toolbar had four controls — **Open Folder**, **Remove**,
**Clear** and the icon-only favourite star — packed into a panel that became
narrower once the right-side card was inset and rounded. Its toolbar requested
359 px inside a 346 px content area, so Tk compressed the star button from its
requested 46 px down to 33 px and clipped it at the right edge. The outer
toolbar padding was reduced from 8 px to 4 px, gaps between buttons from 4 px to
2 px, and the gap after the last button removed, leaving the toolbar fitting in
349 px. The four buttons are now stored as `btn_open`, `btn_remove`, `btn_clear`
and `btn_star` so an integration test can verify each renders at least its
requested width and stays inside the panel card.

The README screenshots were also regenerated at 1280×780 from isolated demo
data (`AURORAX_HOME` in a temporary folder) using the current rounded cards and
player: YouTube Playlists in the dark theme, the Recent tab with resume badges,
the centred Settings dialog scrolled to the **Appearance → Theme** control, and
the same workspace in the **Light** theme.

### 11.13 Episode order when opening a local folder

Local folders used to sort purely by natural filename order, so a downloaded
TV season played alphabetically by episode title (`A New Hope` before
`Episode 1`, or episode 30 before episode 6 when titles started with different
letters). `core/formatting.py` now has `episode_sort_key()`, which recognises
both compact `S02E03` names and the older `Title | FULL EPISODE 3 | Season 2`
style, and `services/library.py` sorts numbered files by season and episode
before falling back to the existing natural order for non-episode media. The
newly downloaded episodes use zero-padded `S02E30 - Title [id].mp4` names so
their order also matches the rest of the season in the Folder tab; existing
files keep their names, so no history, favourite or resume records move.

### 11.14 Reorder the Downloads tab by dragging

The **Downloads** tab now supports moving rows up and down with the mouse or
keyboard, just like the Playlist and Favorites lists:

- Drag any row to a new position, or select it and use **Move Up / Move Down**
  (`Alt+↑/↓`); the moved row stays selected. This works for files in the
  downloads root as well as files inside playlist subfolders.
- The custom order is saved per downloads folder in
  `data/download_order.json` as relative paths, so it survives refreshing,
  renaming and app restarts. Renaming a file updates its saved entry in place.
- Files downloaded later appear at the top in the normal newest-first order,
  while the already-arranged files keep their relative order below them.
  The refresh-icon button in the reorder bar forgets the custom order and
  restores the default newest-first listing.
- Files deleted outside or inside AuroraX are simply skipped when applying the
  saved order; the JSON is written atomically and corrupt state is moved aside
  like the other persisted stores.

### 11.15 Sort the Downloads tab by name, date or other criteria

The Downloads reorder bar now has a **Sort:** menu beside the reset button:

- Choose **Newest first** or **Oldest first** by file date, **Name A–Z** or
  **Name Z–A** using natural title ordering (`Track 2` before `Track 10`),
  **Folder A–Z** for playlist folders, or **Largest first / Smallest first** by
  file size. Equal values fall back to the relative path so the list stays
  stable between refreshes.
- The selected mode is stored as `download_sort` in `settings.json`, so it is
  remembered across restarts. **Custom order** remains the default and keeps
  using the saved drag-and-drop order from `data/download_order.json`.
- Dragging a row or using **Move Up / Move Down** while another sort is active
  switches the menu back to Custom order and saves the resulting list. Picking
  a different sort does not erase the saved custom order, and the reset button
  clears it and returns to newest-first.
- The sorting rules live in the pure `core/download_sort.py` module and are
  unit-tested separately from the panel.

### 11.16 YouTube Select all checkbox button no longer clipped

The YouTube results toolbar had its flexible spacer column attached to the
**Select all** checkbox button. When the row needed a few more pixels than the
372 px panel card offered, Tk shrank that weighted column, making the checkbox
button narrower than the matching Watch Later, Copy and Refresh buttons and
clipping its edges. The spacer is now an empty weighted column, keeping the
four icon buttons full-width, with slightly tighter row padding and a 42 px
limit entry so everything fits inside the panel. The integration test asserts
that each action button renders at least its requested width.

### 11.17 Resize the mini player and keep its size

The mini player is still centered at its standard 340×230 size by default, but
you can resize it without letting it take over the screen. Dragging any edge or
corner is clamped to **340×230 minimum** and a modest **800×560 maximum** (or
the screen, if smaller); the standard 340×230 is the minimum. **Settings →
Mini player** offers matching size choices — 340×230 (standard), 480×320,
640×420, 800×560 (maximum), a Custom… width×height entry and **Restore
340×230** — and preset/custom changes apply immediately while the mini player is
open and re-centre it. The size dropdown was widened to 176 px so the full
preset labels (including `800×560 (maximum)`) are readable. The chosen size
is saved in `settings.json` (`mini_width`/`mini_height`) shortly after
resizing (debounced) and again on closing, so the next launch opens the mini
player at the same size while the normal window keeps its own separate
geometry.

### 11.18 Cover artwork fits the stage; placeholders stay small

Real cover artwork (a radio/channel logo, local cover or YouTube thumbnail) is
now fitted inside the whole player stage with rounded corners in normal, mini
and full-screen modes, instead of sitting as a small square in the middle.
Aspect ratios are preserved like video playback: 16:9 thumbnails fill a 16:9
full screen and sit centred with black letterbox/pillarbox bars wherever the
normal or mini stage has a different shape, so the entire image stays visible
instead of being cropped. Images
fetched from the internet are cached at up to 1280 px (under the `v3` cache
version), and converted-audio frame thumbnails are captured at up to 1280 px as
well. YouTube thumbnails request the sharpest available size first
(`maxresdefault` → `hq720` → `sddefault` → `hqdefault` → `mqdefault`) and skip
low-resolution placeholder images (under 320×180), so scaled covers stay
clear. The source cache file stays untouched while covers are fitted to the
live stage size. The animated music GIF and no-cover placeholder keep their
small, fixed pre-11.18 sizing — 120 px in normal/full-screen mode and 90 px in
mini mode — so text and animation never become oversized.

### 11.19 Convert videos to audio

You can now turn videos into audio files without touching the source videos:

- **Where:** right-click a local video row in any list (Playlist, Folder,
  Recent, Favorites, Downloads, Watch Later, or YouTube results) → **Convert
  to audio…**. You can also right-click the video currently playing on the
  player stage to convert it. Multi-select batches show **Convert N videos to
  audio…** and queue one after another. The standalone *Choose video file to
  convert…* picker has been removed; conversion acts on the selected row(s) or
  the playing video.
- **Options:** the dialog defaults to **MP3 at 192 kbps** and also offers M4A
  (AAC), OGG (Vorbis), Opus, FLAC (lossless) and WAV (lossless), with bitrate
  choices appropriate to each format. Lossless choices disable the bitrate
  selector.
- **Output:** converted files go into `<Downloads>/Audio` (inside your
  configured download folder, e.g. `~/Downloads/AuroraX/Audio`). If a file with
  the same name already exists, AuroraX picks `Name (2).mp3`, `Name (3).mp3`,
  and so on — the original video and earlier audio files are left alone.
- **Thumbnails:** a small artwork thumbnail is cached per output filename from
  a source video frame (via ffmpeg, read-only), an existing local logo, or the
  fetched YouTube thumbnail. It appears in the conversion progress row and
  stays with the converted audio in Downloads, other lists and the player
  (cover fitted inside the stage); renaming/deleting the download moves/drops the
  cached artwork, and the source video is never modified.
- **Progress and errors:** conversion runs in the background, appears in the
  header and Downloads progress rows (with thumbnail and pause/resume/cancel
  controls, even if the Downloads tab is opened mid-conversion). YouTube
  results use `yt-dlp` with audio extraction. Clear messages explain when
  `ffmpeg` (or `yt-dlp` for YouTube) is missing or when a selected file is not
  a valid video.

### 11.20 YouTube Select all now toggles off

On the YouTube tab, clicking **Select all** selects every result. When all
results are already selected, the same button now deselects them all instead
of doing nothing. The button tooltip changes between *Select all results* and
*Deselect all results*, and the status line confirms how many results were
selected or deselected. Selecting a subset by hand switches the button back to
select-all for the next click.
