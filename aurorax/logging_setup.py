"""Log to a rotating file (and the console), so crashes leave a trail."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from aurorax.config import log_dir


def setup_logging() -> None:
    level = logging.DEBUG if os.environ.get("AURORAX_DEBUG") else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    logging.getLogger("PIL").setLevel(logging.INFO)  # Pillow's per-chunk decode spam
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    root.addHandler(console)

    try:
        log_dir().mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir() / "aurorax.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError:
        root.warning("Could not create the log file; logging to the console only")

    def _log_uncaught(exc_type, exc, tb):
        logging.getLogger("aurorax").critical("Uncaught exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _log_uncaught
