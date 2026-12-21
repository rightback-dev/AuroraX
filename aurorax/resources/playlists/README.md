# Bundled channel lists

`freetv.m3u8` ships with AuroraX Player so a fresh checkout has channels in the
**TV** tab without any setup.

| | |
|---|---|
| File | `aurorax/resources/playlists/freetv.m3u8` |
| Format | M3U8, UTF-8, extended `#EXTINF` (`tvg-id`, `tvg-logo`, `group-title`) |
| Contents | 1,857 channels across 93 groups; 1,814 carry a logo URL |
| Loaded by | `aurorax/ui/panels/tv_panel.py` via `config.resource_dir()` |
| Packaged via | `[tool.setuptools.package-data] aurorax = ["resources/**/*"]` |

`config.resource_dir()` resolves this folder both from source checkouts and from
a PyInstaller bundle (`sys._MEIPASS`), so the playlist is available after
installation too.

## Updating the list

Replace the file in place and restart the app (or press **Reload** in the TV
tab). A user-selected list always wins: **Open List…** stores its path in
`settings.iptv_playlist` and takes precedence over this bundled default.

The `#EXTM3U` header also carries the current epgshare01 `x-tvg-url` XMLTV
guide links. AuroraX downloads only the guide needed for a channel, caches it
under the app data folder, and shows the current programme/film title when the
channel id or title appears in that guide. Channels without a guide id or a
matching programme simply keep showing their channel name.

## Attribution and disclaimer

The stream URLs and channel logos in this file are maintained by third parties.
They are not owned or endorsed by AuroraX Player, may be geo-restricted or
expire without notice, and are included as-is for convenience and without
warranty. The player skips channels it cannot open. Check the terms of the
original providers before redistributing the list.
