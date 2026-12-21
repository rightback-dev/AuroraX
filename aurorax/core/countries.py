"""Country-name resolution helpers shared by Radio Browser and IPTV-org.

Pure logic (no I/O): given a user-typed country name or 2-letter code and a
directory's ``(name, code)`` list, work out the ISO 3166-1 alpha-2 code used by
both repositories.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable


class UnknownCountry(ValueError):
    """The typed country name could not be matched to a code."""

    def __init__(self, text: str) -> None:
        super().__init__(f'No country matching "{text.strip()}".')
        self.text = text.strip()


# Common names that differ from the ISO/registry spelling.
_ALIASES: dict[str, str] = {
    "uk": "GB",
    "britain": "GB",
    "great britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "usa": "US",
    "us": "US",
    "america": "US",
    "united states of america": "US",
    "uae": "AE",
    "emirates": "AE",
    "russia": "RU",
    "south korea": "KR",
    "korea": "KR",
    "north korea": "KP",
    "czech republic": "CZ",
    "czechia": "CZ",
    "ivory coast": "CI",
    "cote d ivoire": "CI",
    "holland": "NL",
    "the netherlands": "NL",
    "vatican": "VA",
    "vatican city": "VA",
    "hong kong": "HK",
    "taiwan": "TW",
    "palestine": "PS",
    "bolivia": "BO",
    "venezuela": "VE",
    "tanzania": "TZ",
    "iran": "IR",
    "syria": "SY",
    "vietnam": "VN",
    "laos": "LA",
    "moldova": "MD",
    "brunei": "BN",
    "cape verde": "CV",
    "swaziland": "SZ",
    "burma": "MM",
    "macedonia": "MK",
    "turkey": "TR",
    "turkiye": "TR",
}


def normalize_country(text: str) -> str:
    """Lowercase, strip accents/punctuation and a leading article."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
    if value.startswith("the "):
        value = value[4:].strip()
    return value


def direct_country_code(text: str) -> str | None:
    """Return an ISO code for a 2-letter code or well-known alias, else None."""
    raw = normalize_country(text)
    if not raw:
        return None
    alias = _ALIASES.get(raw) or _ALIASES.get(raw.replace(" ", ""))
    if alias:
        return alias
    compact = raw.replace(" ", "")
    if len(compact) == 2 and compact.isalpha():
        return compact.upper()
    return None


def resolve_country(text: str, entries: Iterable[tuple[str, str]]) -> str | None:
    """Resolve a country name/code against ``(name, code)`` repository entries."""
    raw = normalize_country(text)
    if not raw:
        return None
    compact = raw.replace(" ", "")

    normalized: list[tuple[str, str]] = []
    for name, code in entries:
        norm_name = normalize_country(name)
        code = str(code or "").strip().upper()
        if norm_name and code:
            normalized.append((norm_name, code))

    # The repository's own codes/names win (IPTV-org uses e.g. "UK" rather
    # than the ISO "GB"), then common aliases and plain 2-letter codes.
    if len(compact) == 2 and compact.isalpha():
        for _norm_name, code in normalized:
            if code.casefold() == compact:
                return code
    for norm_name, code in normalized:
        if norm_name == raw:
            return code
    alias = _ALIASES.get(raw) or _ALIASES.get(compact)
    if alias:
        return alias
    if len(compact) == 2 and compact.isalpha():
        return compact.upper()

    prefix = [code for norm_name, code in normalized if norm_name.startswith(raw)]
    if len(prefix) == 1:
        return prefix[0]
    contains = [code for norm_name, code in normalized if raw in norm_name]
    if len(contains) == 1:
        return contains[0]
    return None
