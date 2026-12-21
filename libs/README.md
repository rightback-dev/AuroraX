# `libs/` — optional local libmpv for Windows

On Windows, AuroraX Player looks for `libmpv-2.dll` in this folder (or via
`PATH`). Download a libmpv build for Windows from
<https://sourceforge.net/projects/mpv-player-windows/files/libmpv/> and place
`libmpv-2.dll` next to this README before running `run.bat`.

The DLL is intentionally ignored by git (`libs/*.dll`); keep it out of commits.
On Linux install `libmpv2` (older systems: `libmpv1`) and on macOS run
`brew install mpv` instead.
