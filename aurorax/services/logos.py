"""Resolve, cache and draw channel logos.

Logos come from M3U ``tvg-logo`` attributes (or Radio Browser favicons). Remote
images are downloaded on a background task and written under ``AURORAX_HOME``'s
data/logos folder; Tk images are always created on the UI thread.
"""
from __future__ import annotations

import hashlib
import io
import logging
import time
import urllib.request
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageTk

from aurorax import config
from aurorax.core.models import MediaItem
from aurorax.services.audio_convert import local_path_from_uri
from aurorax.services.thumbnails import cached_thumbnail
from aurorax.services.ytdlp import thumbnail_url_candidates

log = logging.getLogger(__name__)

try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow 9.0
    _LANCZOS = Image.LANCZOS

_PALETTE = (
    (94, 234, 212),
    (165, 180, 252),
    (251, 191, 36),
    (244, 114, 182),
    (96, 165, 250),
    (163, 230, 53),
)


class LogoService:
    # Disk-cache policy for downloaded logos (data/logos). Without one the
    # folder would grow forever; stale files are dropped at startup and the
    # whole folder is capped, least-recently-used first.
    cache_max_age_days = 60
    cache_max_bytes = 150 * 1024 * 1024
    cache_image_size = 1280  # keep high-res sources for fullscreen/Mini artwork
    cache_download_bytes = 8 * 1024 * 1024
    cache_version = "v3"  # bust old low-res thumbnails from earlier versions
    _prune_grace_seconds = 300  # don't unlink a file a download may still write

    def __init__(self, tasks) -> None:
        self._tasks = tasks
        self._dir = config.data_dir() / "logos"
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            log.warning("Could not create the logo cache folder")
        self._photos: "OrderedDict[tuple, ImageTk.PhotoImage]" = OrderedDict()
        self._fonts: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
        self._pending: set[str] = set()
        self._max_pending = 4  # keep background logo downloads light on slow PCs
        self._max_photos = 256  # bound RAM if the user scrolls a huge IPTV list
        self._max_large_photos = 24  # big now-playing logos are ~50x heavier
        self._schedule_prune()

    # ------------------------------------------------------------------ public
    def app_icon(self, size: int = 36) -> ImageTk.PhotoImage:
        """The real AuroraX application icon, scaled for header use."""
        path = config.resource_dir() / "icons" / "app_posix.png"
        if path.is_file():
            return self._from_file(path, size)
        return self._placeholder("A", size)

    def photo_default(self, size: int = 40) -> ImageTk.PhotoImage:
        """Neutral artwork for the 'nothing playing' state."""
        return self._placeholder("♪", size)

    def photo(self, item: MediaItem, size: int = 28, on_ready=None) -> ImageTk.PhotoImage:
        """Return a Tk image immediately (placeholder if the logo isn't cached yet).

        ``on_ready`` is called on the UI thread once a downloaded logo lands.
        """
        path = self._artwork_path(item, on_ready)
        if path is None:
            return self._placeholder(item.title, size)
        return self._from_file(path, size)

    def has_artwork(self, item: MediaItem | None) -> bool:
        """True when an item has a logo/cover or cached converted-audio art."""
        if item is None:
            return False
        if (item.logo or "").strip():
            return True
        return self._cached_local_artwork(item) is not None

    def _cached_local_artwork(self, item: MediaItem) -> Path | None:
        """Thumbnail cached for a converted audio file by output filename."""
        if item is None:
            return None
        path = local_path_from_uri(str(item.uri or ""))
        if path is None:
            return None
        return cached_thumbnail(path.name)

    def cover_photo(
        self, item: MediaItem, width: int, height: int, radius: int = 0,
        on_ready=None, *, placeholder_size: int = 120,
    ) -> ImageTk.PhotoImage:
        """Fit ``item``'s artwork inside the stage rectangle.

        Unlike :meth:`photo` (transparent square tiles for list rows/headers),
        a real player cover shows the whole image, scaled to fit inside the
        stage and centred on a black backdrop (letterboxed/pillarboxed like
        video playback) with ``radius`` rounded corners. Until a remote image
        is cached a small square placeholder is returned.
        """
        try:
            width, height, radius = int(width), int(height), int(radius)
        except (TypeError, ValueError):
            return self._placeholder(item.title, placeholder_size)
        if width <= 1 or height <= 1:
            return self._placeholder(item.title, placeholder_size)
        path = self._artwork_path(item, on_ready)
        if path is None:
            return self._placeholder(item.title, placeholder_size)
        return self._cover_from_file(path, width, height, radius)

    def native_photo(
        self, item: MediaItem, width: int, height: int, radius: int = 0,
        on_ready=None, *, placeholder_size: int = 120,
    ) -> ImageTk.PhotoImage:
        """Render ``item``'s artwork at its native pixel size, never enlarged.

        Radio station favicons are small by design; blowing them up to the
        player stage makes them blurry. The image is centred on a stage-sized
        black backdrop and only shrunk if it would overflow the stage.
        """
        try:
            width, height, radius = int(width), int(height), int(radius)
        except (TypeError, ValueError):
            return self._placeholder(item.title, placeholder_size)
        if width <= 1 or height <= 1:
            return self._placeholder(item.title, placeholder_size)
        path = self._artwork_path(item, on_ready)
        if path is None:
            return self._placeholder(item.title, placeholder_size)
        return self._native_from_file(path, width, height, radius)

    # ---------------------------------------------------------------- internals
    def _artwork_path(self, item: MediaItem, on_ready=None) -> Path | None:
        """Resolve a local/cached artwork path, starting a remote download if needed."""
        source = (item.logo or "").strip()
        if source.startswith(("http://", "https://")):
            path = self._path_for(source)
            if path.is_file():
                return path
            if (
                source not in self._pending
                and len(self._pending) < self._max_pending
                and not config.low_memory(384)
            ):
                self._pending.add(source)
                self._tasks.submit(
                    lambda: self._download(source),
                    lambda result: self._downloaded(source, result, on_ready),
                    lambda exc: self._pending.discard(source),
                )
            return None
        if source:
            try:
                path = Path(source).expanduser()
            except OSError:
                path = None
            if path is not None and path.is_file():
                return path
        return self._cached_local_artwork(item)

    def prune_cache(
        self,
        max_age_days: int | None = None,
        max_bytes: int | None = None,
    ) -> tuple[int, int]:
        """Delete stale and excess logo files; safe from a worker thread.

        Files untouched for ``max_age_days`` go first, then the least recently
        used ones until the folder fits in ``max_bytes``. Returns
        ``(removed_files, freed_bytes)``.
        """
        age_days = self.cache_max_age_days if max_age_days is None else max_age_days
        limit = self.cache_max_bytes if max_bytes is None else max_bytes
        now = time.time()
        cutoff = now - max(0, age_days) * 86_400
        grace = now - self._prune_grace_seconds
        try:
            paths = list(self._dir.iterdir())
        except OSError:
            return (0, 0)

        entries: list[tuple[float, int, Path]] = []
        for path in paths:
            try:
                if not path.is_file():
                    continue
                info = path.stat()
            except OSError:
                continue
            # atime is the last read; relatime updates it once a day at worst
            entries.append((max(info.st_atime, info.st_mtime), info.st_size, path))
        entries.sort(key=lambda entry: entry[0])
        total = sum(size for _, size, _ in entries)

        removed = 0
        freed = 0
        for last_used, size, path in entries:
            if last_used > grace:  # freshly written, a download may still own it
                continue
            if last_used >= cutoff and total <= limit:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
            removed += 1
            freed += size
        if removed:
            log.info("Logo cache pruned: %d file(s), %.1f MB freed", removed, freed / 1_048_576)
        return (removed, freed)

    def _schedule_prune(self) -> None:
        tasks = self._tasks
        if tasks is None:
            return
        try:
            tasks.submit(self.prune_cache, lambda _result: None, lambda _exc: None)
        except Exception:  # noqa: BLE001 - cleanup must never block startup
            log.debug("Could not schedule logo cache pruning", exc_info=True)

    def _downloaded(self, source: str, path: Path | None, on_ready) -> None:
        self._pending.discard(source)
        if path is not None and on_ready is not None:
            on_ready(path)

    def _path_for(self, url: str) -> Path:
        key = f"{url}\n{self.cache_version}\n{self.cache_image_size}"
        name = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".png"
        return self._dir / name

    def _download(self, url: str) -> Path | None:
        path = self._path_for(url)
        if path.is_file():
            return path
        candidates = thumbnail_url_candidates(url)
        youtube_thumbnail = len(candidates) > 1
        cap = max(64, int(self.cache_image_size))
        for candidate in candidates:
            try:
                request = urllib.request.Request(
                    candidate, headers={"User-Agent": "AuroraX-Player/1.1"},
                )
                with urllib.request.urlopen(request, timeout=8) as response:
                    data = response.read(self.cache_download_bytes)
                with Image.open(io.BytesIO(data)) as raw:
                    if youtube_thumbnail and (
                        raw.width < 320 or raw.height < 180
                    ):
                        log.debug("ignoring low-resolution thumbnail %s", candidate)
                        continue
                    image = raw.convert("RGBA")
                    image.thumbnail((cap, cap), _LANCZOS)
                    image.save(path, format="PNG")
                return path
            except Exception as exc:  # noqa: BLE001 - a dead logo must never break playback
                log.debug("Could not fetch logo %s: %s", candidate, exc)
        return None

    def _from_file(self, path: Path, size: int) -> ImageTk.PhotoImage:
        key = (str(path), size)
        cached = self._photos.get(key)
        if cached is not None:
            self._photos.move_to_end(key)
            return cached
        try:
            with Image.open(path) as raw:
                image = raw.convert("RGBA")
        except OSError:
            return self._placeholder(path.stem, size)
        image.thumbnail((size, size), _LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.alpha_composite(image, ((size - image.width) // 2, (size - image.height) // 2))
        photo = ImageTk.PhotoImage(canvas)
        self._store_photo(key, photo)
        return photo

    def _cover_from_file(
        self, path: Path, width: int, height: int, radius: int = 0,
    ) -> ImageTk.PhotoImage:
        """Render artwork fitted inside ``width × height`` with black bars."""
        key = ("cover", str(path), width, height, radius)
        cached = self._photos.get(key)
        if cached is not None:
            self._photos.move_to_end(key)
            return cached
        try:
            with Image.open(path) as raw:
                image = raw.convert("RGBA")
        except OSError:
            return self._placeholder(path.stem, min(120, width, height))
        # Scale to fit completely inside the stage, then centre the whole
        # image on a black backdrop so nothing is cropped off.
        scale = min(width / max(1, image.width), height / max(1, image.height))
        resized_w = max(1, min(width, int(round(image.width * scale))))
        resized_h = max(1, min(height, int(round(image.height * scale))))
        resized = image.resize((resized_w, resized_h), _LANCZOS)
        stage = Image.new("RGBA", (width, height), (0, 0, 0, 255))
        left = (width - resized_w) // 2
        top = (height - resized_h) // 2
        stage.alpha_composite(resized, (left, top))
        if radius > 0:
            radius = min(radius, width // 2, height // 2)
            mask = Image.new("L", (width, height), 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                [0, 0, width - 1, height - 1], radius=radius, fill=255,
            )
            stage.putalpha(
                ImageChops.multiply(stage.getchannel("A"), mask)
            )
        photo = ImageTk.PhotoImage(stage)
        self._store_photo(key, photo)
        return photo

    def _native_from_file(
        self, path: Path, width: int, height: int, radius: int = 0,
    ) -> ImageTk.PhotoImage:
        """Centre artwork on ``width × height`` without ever enlarging it."""
        key = ("native", str(path), width, height, radius)
        cached = self._photos.get(key)
        if cached is not None:
            self._photos.move_to_end(key)
            return cached
        try:
            with Image.open(path) as raw:
                image = raw.convert("RGBA")
        except OSError:
            return self._placeholder(path.stem, min(120, width, height))
        # Shrink only to avoid overflowing the stage; small logos stay native.
        if image.width > width or image.height > height:
            image.thumbnail((width, height), _LANCZOS)
        stage = Image.new("RGBA", (width, height), (0, 0, 0, 255))
        left = (width - image.width) // 2
        top = (height - image.height) // 2
        stage.alpha_composite(image, (left, top))
        if radius > 0:
            radius = min(radius, width // 2, height // 2)
            mask = Image.new("L", (width, height), 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                [0, 0, width - 1, height - 1], radius=radius, fill=255,
            )
            stage.putalpha(
                ImageChops.multiply(stage.getchannel("A"), mask)
            )
        photo = ImageTk.PhotoImage(stage)
        self._store_photo(key, photo)
        return photo

    def _placeholder(self, title: str, size: int) -> ImageTk.PhotoImage:
        letter = (title or "?").strip()[:1].upper()
        key = ("placeholder", letter, size)
        cached = self._photos.get(key)
        if cached is not None:
            self._photos.move_to_end(key)
            return cached
        colour = _PALETTE[sum(ord(c) for c in title or "?") % len(_PALETTE)]
        scale = 4
        px = max(8, size * scale)
        image = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle([0, 0, px - 1, px - 1], radius=int(px * 0.22), fill=colour + (255,))
        face = self._fonts.get(px)
        if face is None:
            try:
                face = ImageFont.truetype("DejaVuSans-Bold.ttf", int(px * 0.56))
            except OSError:
                face = ImageFont.load_default()
            self._fonts[px] = face
        box = draw.textbbox((0, 0), letter, font=face)
        x = (px - (box[2] - box[0])) / 2 - box[0]
        y = (px - (box[3] - box[1])) / 2 - box[1]
        draw.text((x, y), letter, font=face, fill=(13, 16, 22, 255))
        image = image.resize((size, size), _LANCZOS)
        photo = ImageTk.PhotoImage(image)
        self._store_photo(key, photo)
        return photo

    @staticmethod
    def _photo_size(key: tuple) -> int:
        numbers = [part for part in key if isinstance(part, int)]
        return max(numbers) if numbers else 0

    def _store_photo(self, key: tuple, photo: ImageTk.PhotoImage) -> None:
        self._photos[key] = photo
        self._photos.move_to_end(key)
        while len(self._photos) > self._max_photos:
            self._photos.popitem(last=False)
        # Don't let a history of big 180px now-playing logos accumulate;
        # the small list/header thumbnails are what matter for browsing.
        large = [k for k in self._photos if self._photo_size(k) >= 128]
        while len(large) > self._max_large_photos:
            self._photos.pop(large.pop(0), None)
