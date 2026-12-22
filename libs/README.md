# `libs/` — local Windows binaries (`libmpv` & `yt-dlp`)

On Windows, AuroraX Player looks for `libmpv-2.dll` and `yt-dlp.exe` in this
folder (or via `PATH`). Before running `run.bat`, place both files next to
this README:

1. **`libmpv-2.dll`** — Download the latest `mpv-dev-x86_64-*.7z` archive (for
   64-bit Windows) from
   <https://github.com> (avoid `i686`,
   `aarch64`, or `x86_64-v3` builds unless your CPU supports AVX2), extract it,
   and copy `libmpv-2.dll` here.
2. **`yt-dlp.exe`** — Download from
   <https://github.com> and place it here (required by
   `libmpv` for YouTube playback).

Both binaries are intentionally ignored by git (`libs/*.dll` and `libs/*.exe`
in `.gitignore`); keep them out of commits.

On Linux install `libmpv2` (older systems: `libmpv1`) and on macOS run
`brew install mpv` instead.
