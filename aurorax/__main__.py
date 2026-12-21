"""Entry point: ``python -m aurorax`` (also installed as the ``aurorax`` command)."""
from __future__ import annotations

import logging
import sys

from aurorax.logging_setup import setup_logging


def main() -> int:
    setup_logging()
    log = logging.getLogger("aurorax")
    try:
        import customtkinter as ctk

        from aurorax.ui.main_window import App
    except ImportError as exc:
        print(f"Missing dependency: {exc}\nRun: pip install -r requirements.txt", file=sys.stderr)
        return 1

    # App loads the saved theme and applies it before building widgets.
    ctk.set_default_color_theme("dark-blue")

    try:
        app = App()
    except Exception:  # noqa: BLE001 - MpvEngineError already showed a dialog; anything else is logged
        log.exception("AuroraX failed to start")
        return 1

    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
