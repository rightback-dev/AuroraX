"""Persisted manual display order for the Downloads tab.

Orders are stored as relative paths per downloads folder in a small JSON file
under the per-user data directory. Missing or renamed files are ignored by
callers; corrupt state is quarantined instead of breaking the Downloads tab.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from aurorax.storage.fileio import atomic_write_text

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_MAX_ROOTS = 32
_MAX_ORDER = 5000
_MAX_REL_LEN = 1000


def _folder_key(folder: str | Path) -> str:
    path = Path(folder).expanduser()
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def _clean_rel(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > _MAX_REL_LEN:
        return None
    if value.startswith("\\") or (len(value) > 1 and value[1] == ":"):
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return value


class DownloadOrderStore:
    """Load, edit and atomically save per-folder download row orders."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._orders: dict[str, list[str]] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("Could not read download order (%s); using newest-first", exc)
            return
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("download order root must be an object")
        except ValueError as exc:
            backup = self.path.with_suffix(self.path.suffix + ".corrupt")
            log.warning("Download order is corrupt (%s); moved to %s", exc, backup)
            try:
                os.replace(self.path, backup)
            except OSError:
                pass
            return
        raw_orders = data.get("orders")
        if not isinstance(raw_orders, dict):
            return
        for folder, entries in list(raw_orders.items())[-_MAX_ROOTS:]:
            if not isinstance(folder, str) or not folder.strip() or not isinstance(entries, list):
                continue
            clean: list[str] = []
            seen: set[str] = set()
            for entry in entries[:_MAX_ORDER]:
                rel = _clean_rel(entry)
                if rel is not None and rel not in seen:
                    seen.add(rel)
                    clean.append(rel)
            if clean:
                self._orders[folder] = clean

    def order_for(self, folder: str | Path) -> tuple[str, ...]:
        self._load()
        return tuple(self._orders.get(_folder_key(folder), ()))

    def set_order(self, folder: str | Path, relative_paths) -> bool:
        self._load()
        key = _folder_key(folder)
        clean: list[str] = []
        seen: set[str] = set()
        for entry in list(relative_paths)[:_MAX_ORDER]:
            rel = _clean_rel(entry)
            if rel is not None and rel not in seen:
                seen.add(rel)
                clean.append(rel)
        if clean:
            self._orders.pop(key, None)  # refresh insertion order for pruning
            self._orders[key] = clean
            while len(self._orders) > _MAX_ROOTS:
                self._orders.pop(next(iter(self._orders)))
        else:
            self._orders.pop(key, None)
        return self._write()

    def rename(self, folder: str | Path, old_rel: str, new_rel: str) -> bool:
        """Keep a renamed file at its position in the saved order."""
        self._load()
        old_clean = _clean_rel(old_rel)
        new_clean = _clean_rel(new_rel)
        if old_clean is None or new_clean is None or old_clean == new_clean:
            return True
        key = _folder_key(folder)
        entries = self._orders.get(key)
        if not entries or old_clean not in entries:
            return True
        entries = [
            new_clean if entry == old_clean else entry
            for entry in entries
            if entry == old_clean or entry != new_clean
        ]
        self._orders[key] = entries
        return self._write()

    def clear(self, folder: str | Path) -> bool:
        """Forget a saved order so the folder returns to newest-first."""
        self._load()
        if self._orders.pop(_folder_key(folder), None) is None:
            return True
        return self._write()

    def _write(self) -> bool:
        payload = {
            "schema": SCHEMA_VERSION,
            "orders": self._orders,
        }
        try:
            atomic_write_text(self.path, json.dumps(payload, indent=1) + "\n")
            return True
        except (OSError, TypeError, ValueError) as exc:
            log.warning("Could not save download order: %s", exc)
            return False
