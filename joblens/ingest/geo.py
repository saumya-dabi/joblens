"""Location parsing: free-text location -> (city, region, ISO country code, remote flag). Offline tables only.

The tables in geo_data.py are intentionally compact (countries, US states, Canadian provinces, Indian states and
major world cities); unknown places keep city text and a None country rather than guessing.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from joblens.ingest.geo_data import CITY_COUNTRY, COUNTRY_ALIASES, COUNTRY_NAMES, SUBDIVISIONS


@dataclass
class Location:
    city: str | None
    region: str | None
    country_code: str | None
    remote: bool


_REMOTE = re.compile(r"\b(remote|anywhere|worldwide|work from home|wfh|distributed|global)\b", re.I)
_SPLIT = re.compile(r"\s*(?:,|/|\||;|\s-\s|\(|\)|•)\s*")


def _key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip(" .")
    return re.sub(r"\s+", " ", s)


def country_code(text: str | None) -> str | None:
    if not text:
        return None
    k = _key(text)
    if len(k) == 2 and k.upper() in COUNTRY_NAMES:
        return k.upper()
    if len(k) == 3 and k.upper() in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[k.upper()]
    return COUNTRY_ALIASES.get(k) or COUNTRY_ALIASES.get(k.upper())


def parse_location(
    raw: str | None, city: str | None = None, region: str | None = None, country: str | None = None
) -> Location:
    remote = bool(raw and _REMOTE.search(raw))
    cc = country_code(country) if country else None
    parts = [p for p in _SPLIT.split(raw or "") if p and not _REMOTE.fullmatch(p.strip())]
    found_city, found_region = city, region
    for part in reversed(parts):
        k = _key(part)
        if not k:
            continue
        if cc is None and (c := country_code(part)):
            cc = c
            continue
        if k in SUBDIVISIONS or part.strip().upper() in SUBDIVISIONS:
            sub_cc, sub_name = SUBDIVISIONS.get(k) or SUBDIVISIONS[part.strip().upper()]
            # Two-letter codes like "IN" or "CA" are ambiguous; only trust them next to a known city.
            if cc is None or cc == sub_cc:
                cc = cc or sub_cc
                found_region = found_region or sub_name
                continue
        if k in CITY_COUNTRY and found_city is None:
            found_city = part.strip()
            if cc is None:
                cc = CITY_COUNTRY[k]
            continue
    if found_city is None and parts:
        first = parts[0].strip()
        if country_code(first) is None and _key(first) not in SUBDIVISIONS:
            found_city = first
    if found_city and cc is None and _key(found_city) in CITY_COUNTRY:
        cc = CITY_COUNTRY[_key(found_city)]
    return Location(city=found_city, region=found_region, country_code=cc, remote=remote)
