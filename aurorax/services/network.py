"""Tiny helper for fetching a remote playlist. No GUI here."""
from __future__ import annotations

import urllib.error
import urllib.request

from aurorax.storage.fileio import decode_lenient

_TIMEOUT_S = 10
# A generic browser UA: some IPTV/EPG servers reject Python's default user-agent.
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AuroraXPlayer/1.1)"}
MAX_BYTES = 20_000_000  # a channel list this big is almost certainly not what was meant


class FetchError(RuntimeError):
    """Raised with a message that's safe to show directly to the user."""


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers=_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise FetchError(f"The server replied with an error (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise FetchError(f"Could not reach that address ({exc.reason}).") from exc
    except (TimeoutError, OSError) as exc:
        raise FetchError(f"The request timed out or failed ({exc}).") from exc
    if len(data) > MAX_BYTES:
        raise FetchError("That file is too large to be a playlist.")
    return decode_lenient(data)
