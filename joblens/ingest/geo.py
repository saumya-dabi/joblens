"""Location parsing: free-text location -> (city, region, ISO country code, remote flag). Offline tables only.

`parse_location` handles the strings job sources actually emit ("San Francisco, CA", "Remote - US",
"Bengaluru, Karnataka, India", "US-NY-New York", "Chicago/Miami/New York City", "Remote (EMEA)", ...).

How it works: the string is split into alternative locations (segments: "/", ";", " or ", ...) and each segment
into parts (",", " - ", parentheses). Every part gets its possible readings from the GeoNames tables in
geo_data.py (country, first-level division, city, macro region). For each candidate country the best consistent
chain city -> division -> country is scored (city must lie in the division, parts in hierarchical order); the
highest score wins and ambiguous city names fall back to population. The first segment that resolves wins
("multi-location -> first location"). Region-only strings (EMEA, LATAM, APAC) return the macro region with no
country. Unresolved places keep their cleaned text as `city` so different unknown places stay distinct.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from joblens.ingest.geo_data import (
    CITY_ALIASES,
    CITY_STATES,
    LOWER_OK_CODES,
    MACRO_REGIONS,
    NOT_A_CITY,
    STRONG_ADMIN_COUNTRIES,
    fold,
    tables,
)


@dataclass
class Location:
    city: str | None
    region: str | None
    country_code: str | None
    remote: bool


_REMOTE = re.compile(
    r"\b(remote|anywhere|worldwide|work from home|wfh|distributed|global|remoto|remota|teletrabajo|t[ée]l[ée]travail)\b",
    re.I,
)
_N_LOCATIONS = re.compile(
    r"^\s*(\d+|multiple|various|several|many|all)\s+(locations?|offices?|cities|sites)\s*$|^\s*(tbd|tba|n/?a)\s*$",
    re.I,
)
_WORKDAY3 = re.compile(r"^([A-Z]{2,3})\s*-\s*([A-Z]{2,3})\s*-\s*(.+)$")
_WORKDAY2 = re.compile(r"^([A-Z]{2,3})\s*-\s*(.+)$")
_SLASH_TRIPLE = re.compile(
    r"^([^/]+?)\s*/\s*([A-Z]{1,4}|[A-Za-z]{1,4})\s*/\s*([^/]+)$"
)  # "Toluca / MEX / Mexico"
_SEGMENT = re.compile(r"\s*(?:;|\||/|•|·|\n|\s\+\s|\s{3,})\s*")
_WEAK_SEGMENT = re.compile(r"\s+(?:or|&|and|oder|ou|o)\s+")
_PART = re.compile(r"\s*(?:,|\(|\)|\[|\]|:|\s[-–—]+\s*|[-–—]+\s)\s*")
_NOISE = re.compile(
    r"\b(fully\s+remote|remote[- ]first|remote[- ]friendly|remote|hybrid|on[- ]?site|in[- ]office|in[- ]person|"
    r"offices?|hq|headquarters|based|wfh|work\s+from\s+home|home[- ]based|telecommute|flexible|preferred|"
    r"required|only|time\s?zones?|anywhere\s+in(\s+the)?|candidates?|opportunity|position|role|remoto|remota|"
    r"teletrabajo|t[ée]l[ée]travail|presencial|h[ií]brido|jobs?|home\s?office|headquat?ers?)\b",
    re.I,
)
_LEADING = re.compile(r"^(in|the|from|within|across|near|of|at|and|or|all|any|en)\s+", re.I)
_TRAILING = re.compile(r"\s+(in|the|and|or|of)$", re.I)
_DIGITS = re.compile(r"\b[A-Z]{0,2}\d[\d-]{2,}[A-Z]?\b|\b\d{1,4}[a-z]?\b")
_AREA = re.compile(
    r"^(greater|metro|downtown|central)\s+|\s+(metropolitan|metro|area|region|city center|centre|township|twp)+$"
)
_CODE = re.compile(r"^[A-Z]{2,3}$")

# Real town names that are also everyday words ("Commerce, CA" is a city; "Commerce" alone is not a location).
BARE_BLOCK = {
    "union", "independence", "liberty", "victory", "progress", "industry", "commerce", "enterprise", "harmony",
    "unity", "central", "north", "south", "east", "west", "pacific", "atlantic", "mountain", "eastern", "western",
    "northern", "southern", "coast", "midwest", "mainland", "field", "home", "main", "metro", "centre", "center",
    "downtown", "midtown", "travel", "sales", "marketing", "engineering", "corporate", "media", "energy", "security",
    "finance", "operations", "research", "design", "support", "service", "services", "retail", "manufacturing",
    "health", "education", "legal", "people", "product", "data", "technology", "store", "warehouse", "plant",
    "hospital", "clinic", "school", "university", "campus", "lab", "studio", "remote", "national", "regional",
}  # fmt: skip


def country_name(cc: str | None) -> str | None:
    """'DE' -> 'Germany'."""
    return tables().country_names.get((cc or "").upper()) if cc else None


def country_code(text: str | None) -> str | None:
    """Resolve a country field (name, local name, ISO2/ISO3 in any case) to ISO2."""
    if not text:
        return None
    t = tables()
    s = text.strip()
    up = s.upper()
    if len(up) == 2 and up in t.country_names:
        return up
    if up == "UK":
        return "GB"
    if len(up) == 3 and up in t.iso3:
        return t.iso3[up]
    return t.country_keys.get(fold(s))


# --- part readings ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Node:
    kind: str  # country | admin | city | macro
    cc: str
    code: str  # admin1 code (admin / city) or ''
    city: int  # city index or -1
    w: float
    pos: int
    pop: int = 0


def _clean(part: str) -> str:
    s = _DIGITS.sub(" ", part)
    s = _NOISE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip(" .-–—*#'\"")
    for _ in range(2):
        s = _LEADING.sub("", s)
        s = _TRAILING.sub("", s).strip()
    return s


def _readings(text: str, pos: int, n: int) -> list[_Node]:
    t = tables()
    k = fold(text)
    if not k:
        return []
    out: list[_Node] = []
    for key in (k, _AREA.sub("", k).strip()):
        if key in MACRO_REGIONS:
            return [_Node("macro", MACRO_REGIONS[key], "", -1, 1.0, pos)]
    stripped = text.strip()
    up = stripped.upper()
    is_code = bool(_CODE.match(stripped)) or (
        pos > 0 and len(stripped) == 2 and stripped.istitle() and up in t.admin_abbr
    )
    # Countries.
    cc = t.country_keys.get(k)
    if cc and (len(k) > 3 or is_code or k in LOWER_OK_CODES):
        out.append(_Node("country", cc, "", -1, 3.0, pos))
    elif is_code and len(up) == 3 and up in t.iso3:
        out.append(_Node("country", t.iso3[up], "", -1, 2.5, pos))
    elif is_code and len(up) == 2 and up in t.country_names:
        out.append(_Node("country", up, "", -1, 2.5 if n == 1 else 1.5, pos))
    # First-level divisions.
    if is_code:
        for acc, code in t.admin_abbr.get(up, ()):
            out.append(_Node("admin", acc, code, -1, 2.0, pos))
    if len(k) > 3 or not is_code:
        for key in (k, _AREA.sub("", k).strip()):
            hits = t.admin_keys.get(key)
            if hits:
                for acc, code in hits:
                    out.append(
                        _Node("admin", acc, code, -1, 2.5 if acc in STRONG_ADMIN_COUNTRIES else 0.8, pos)
                    )
                break
    # Cities.
    if not is_code or k in CITY_ALIASES:
        ids: list[int] = []
        for key in (k, _AREA.sub("", k).strip(), re.sub(r"\s+city$", "", k)):
            if not key or key in NOT_A_CITY:
                continue
            prim = t.city_primary.get(key, [])
            top = max((t.cities[i].pop for i in prim), default=0)
            alt = [i for i in t.city_alt.get(key, []) if t.cities[i].pop > 5 * top]
            ids = prim + alt
            if ids:
                break
        best: dict[tuple[str, str], int] = {}
        for i in ids:
            c = t.cities[i]
            if (c.cc, c.admin1) not in best or c.pop > t.cities[best[(c.cc, c.admin1)]].pop:
                best[(c.cc, c.admin1)] = i
        admins = {(nd.cc, nd.code) for nd in out if nd.kind == "admin"}
        for (ccc, adm), i in sorted(best.items(), key=lambda kv: -t.cities[kv[1]].pop)[:12]:
            pop = t.cities[i].pop
            w = 1.5 + min(1.0, math.log10(pop + 1) / 7)
            if (ccc, adm) in admins and ccc in STRONG_ADMIN_COUNTRIES:
                w += 1.0  # city that is also its own division: Hamburg, Delhi, New York City in NY
            if k in BARE_BLOCK:
                w = (
                    -w
                )  # real town names that are also common words: only with a division or country next to them
            out.append(_Node("city", ccc, adm, i, w, pos, pop))
    return out


def _split_trailing(text: str) -> list[str]:
    """'Austin TX' -> ['Austin', 'TX']; 'Berlin Germany' -> ['Berlin', 'Germany'] when the whole doesn't resolve."""
    words = text.split()
    if len(words) < 2 or _readings(text, 0, 2):
        return [text]
    t = tables()

    def is_anchor(s: str, code_ok: bool) -> bool:
        k = fold(s)
        return bool(
            (
                code_ok
                and _CODE.match(s)
                and (s in t.admin_abbr or s in t.country_names or s in t.iso3 or s == "UK")
            )
            or (k in t.country_keys and (len(k) > 3 or k in LOWER_OK_CODES or _CODE.match(s)))
            or (k in t.admin_keys and any(cc in STRONG_ADMIN_COUNTRIES for cc, _ in t.admin_keys[k]))
            or k in MACRO_REGIONS
        )

    for n in (3, 2, 1):
        if len(words) > n and is_anchor(" ".join(words[-n:]), n == 1):
            return [" ".join(words[:-n]), " ".join(words[-n:])]

    def is_big_city(s: str) -> bool:
        return any(t.cities[i].pop >= 500_000 for i in t.city_primary.get(fold(s), ()))

    for n in (
        3,
        2,
        1,
    ):  # "Moorgate London", "Stuttgart Schockenriedstr": a big city plus a street or district
        if len(words) > n and is_big_city(" ".join(words[-n:])):
            return [" ".join(words[:-n]), " ".join(words[-n:])]
        if len(words) > n and is_big_city(" ".join(words[:n])):
            return [" ".join(words[:n]), " ".join(words[n:])]
    for n in (3, 2, 1):  # "UAE Abu Dhabi", "US East Coast": a country first, then something else
        head = " ".join(words[:n])
        if len(words) > n and is_anchor(head, n == 1) and country_code(head):
            return [" ".join(words[n:]), " ".join(words[:n])]
    return [text]


@dataclass
class _Seg:
    city: str | None = None
    region: str | None = None
    cc: str | None = None
    macro: str | None = None
    resolved: bool = False
    strong: bool = True
    alt_ccs: frozenset[str] = frozenset()  # other countries this segment could plausibly mean


_Choice = tuple[_Node | None, _Node | None, _Node | None, str]


def _best_chain(
    readings: list[list[_Node]], forced_cc: str | None
) -> tuple[tuple[float, int], _Choice] | None:
    """Best consistent (city, division, country) for one candidate country each; returns the top scorer."""
    n = len(readings)
    geo = [
        nd for r in readings for nd in r if nd.kind != "macro" and (forced_cc is None or nd.cc == forced_cc)
    ]
    ccs = list(dict.fromkeys(nd.cc for nd in geo))
    if forced_cc and forced_cc not in ccs:
        ccs.append(forced_cc)
    maxw = [max((abs(nd.w) for nd in r if nd.kind != "macro"), default=0.0) for r in readings]
    # An unused division/country of the chosen country contradicts the chain ("US-OR-Jefferson" is not Louisiana).
    same_cc_anchor = {
        c: [any(nd.cc == c and nd.kind in ("admin", "country") for nd in r) for r in readings] for c in ccs
    }
    best: tuple[tuple[float, int], _Choice] | None = None
    for cc in ccs:
        nodes = [nd for nd in geo if nd.cc == cc]
        countries = [None, *(nd for nd in nodes if nd.kind == "country")]
        admins = [None, *(nd for nd in nodes if nd.kind == "admin")]
        cities = [None, *(nd for nd in nodes if nd.kind == "city")]
        for co in countries:
            for ad in admins:
                if ad and co and ad.pos == co.pos:
                    continue
                for ci in cities:
                    chosen = [nd for nd in (ci, ad, co) if nd]
                    if not chosen and forced_cc is None:
                        continue
                    used = {nd.pos for nd in chosen}
                    if len(used) < len(chosen):
                        continue
                    if ci is not None:
                        if ad and ci.code != ad.code:
                            continue
                        if ad is None and co is None and ci.w < 0:  # noise word, needs a division or country
                            continue
                    if ad and ad.w < 1 and ci is None and co is None:  # weak division needs support
                        continue
                    score = sum(abs(nd.w) for nd in chosen) + (3.0 if forced_cc else 0.0)
                    # Hierarchy is written small -> large ("City, State, Country"); inversions cost a little.
                    order = [nd.pos for nd in (ci, ad, co) if nd]
                    score -= 0.75 * sum(
                        1 for a in range(len(order)) for b in range(a + 1, len(order)) if order[a] > order[b]
                    )
                    # Parts that could be a place but aren't used cost half their weight; the last part (the most
                    # general one) costs extra.
                    score -= sum(
                        (
                            maxw[i]
                            if same_cc_anchor[cc][i] and ci is not None and i > ci.pos
                            else 0.5 * maxw[i]
                        )
                        + (1.0 if i == n - 1 else 0.0)
                        for i in range(n)
                        if maxw[i] and i not in used
                    )
                    key = (round(score, 6), ci.pop if ci else 0)
                    if best is None or key > best[0]:
                        best = (key, (ci, ad, co, cc))
    return best


def _resolve_parts(parts: list[str], forced_cc: str | None = None) -> _Seg:
    t = tables()
    n = len(parts)
    readings = [_readings(p, i, n) for i, p in enumerate(parts)]
    macro = next((nd.cc for r in readings for nd in r if nd.kind == "macro"), None)
    found = _best_chain(readings, forced_cc)
    seg = _Seg(macro=macro)
    if found is None:
        return seg
    ci, ad, co, cc = found[1]
    used = {nd.pos for nd in (ci, ad, co) if nd}
    unused = [i for i in range(n) if i not in used and any(nd.kind != "macro" for nd in readings[i])]
    big = any(
        (nd.kind == "country" and nd.w >= 2.5)
        or (ci is not None and nd.kind == "city" and nd.pop >= 100_000 and nd.w > 0)
        for i in unused
        for nd in readings[i]
    )
    if len(unused) >= 2 or big:
        # A comma list of places ("Paris, Amsterdam, Munich", "Dallas, TX, Bellevue, WA"): keep the longest prefix
        # that resolves completely, i.e. the first location.
        for j in range(n - 1, 0, -1):
            sub = _best_chain(readings[:j], forced_cc)
            if sub is None:
                continue
            sci, sad, sco, scc = sub[1]
            sused = {nd.pos for nd in (sci, sad, sco) if nd}
            if all(i in sused or not any(nd.kind != "macro" for nd in readings[i]) for i in range(j)):
                ci, ad, co, cc = sub[1]
                n = j
                break
    seg.cc, seg.resolved = cc, True
    if forced_cc is None:
        top = found[0][0]
        seg.alt_ccs = frozenset(
            c
            for c in {nd.cc for r in readings for nd in r if nd.kind != "macro"} - {cc}
            if (alt := _best_chain(readings, c)) is not None and alt[0][0] - 3.0 >= top - 1.0
        )
    seg.strong = not (ci is not None and ad is None and co is None and ci.pop < 100_000)
    if ci is not None:
        city = t.cities[ci.city]
        seg.city = city.name
        seg.region = _admin_name(cc, ad.code if ad else city.admin1)
    else:
        if ad is not None:
            seg.region = _admin_name(cc, ad.code)
        anchors = [nd.pos for nd in (co, ad) if nd]
        first = min(anchors) if anchors else n
        # Unknown town right before a resolved division/country: "Annapolis Junction, MD".
        if 0 < first < n:
            prev = readings[first - 1]
            consistent = any(
                nd.cc == cc and nd.kind == "city" and (ad is None or nd.code == ad.code) for nd in prev
            )
            if not consistent and not any(nd.kind in ("country", "macro") for nd in prev):
                text = parts[first - 1]
                if re.search(r"[A-Za-z]", text) and len(text.split()) <= 4 and fold(text) not in NOT_A_CITY:
                    seg.city = text
        if seg.city is None and cc in CITY_STATES and any(fold(p) == fold(CITY_STATES[cc]) for p in parts):
            seg.city = CITY_STATES[cc]
    return seg


def _admin_name(cc: str, code: str) -> str | None:
    name = tables().admin_names.get((cc, code))
    return name.removeprefix("State of ") if name else None


def _parts(segment: str) -> list[str]:
    out: list[str] = []
    pieces = _PART.split(segment)
    if ">" in segment:  # breadcrumb style, most general first: "US > Arizona > Phoenix"
        pieces = [p for x in reversed(segment.split(">")) for p in _PART.split(x)]
    for raw_part in pieces:
        p = _clean(raw_part or "")
        if p:
            out.extend(x for x in _split_trailing(p) if x)
    return out


def _segments(raw: str) -> list[str]:
    t = tables()
    k = fold(raw)
    if k in t.country_keys or k in t.admin_keys or k in MACRO_REGIONS:
        return [raw]
    m = _WORKDAY3.match(raw)
    if m and (m.group(1) in t.country_names or m.group(1) in t.iso3):
        raw = f"{m.group(3)}, {m.group(2)}, {m.group(1)}"
    else:
        m = _WORKDAY2.match(raw)
        if m and (
            m.group(1) in t.country_names
            or m.group(1) in t.iso3
            or m.group(1) in t.admin_abbr
            or m.group(1) == "UK"
        ):
            raw = f"{m.group(2)}, {m.group(1)}"
    out: list[str] = []
    for big in re.split(r"\s*;\s*", raw):
        m = _SLASH_TRIPLE.match(big.strip())
        if m and fold(m.group(3)) in t.country_keys:
            big = f"{m.group(1)}, {m.group(3)}"
        out.extend(_SEGMENT.split(big))
    raw_segments, out = out, []
    for seg in raw_segments:
        if not seg or not seg.strip():
            continue
        k = fold(seg)
        if k in t.country_keys or k in t.admin_keys or k in MACRO_REGIONS:
            out.append(seg)
        else:
            out.extend(s for s in _WEAK_SEGMENT.split(seg) if s and s.strip())
    return out


@lru_cache(maxsize=200_000)
def _parse(raw: str, city: str | None, region: str | None, country: str | None) -> Location:
    raw = unicodedata.normalize("NFKC", raw or "").strip()
    remote = bool(_REMOTE.search(raw))
    forced = country_code(country) if country else None
    if forced is None and country:
        raw = f"{raw}, {country}" if raw else country
    if _N_LOCATIONS.match(raw):
        raw = ""
    first_text: str | None = None
    found: _Seg | None = None
    macro: str | None = None
    segments = [p for p in (_parts(x) for x in (_segments(raw) if raw else [])) if p]
    found_parts: list[str] = []
    for i, parts in enumerate(segments):
        if first_text is None:
            first_text = parts[0]
        seg = _resolve_parts(parts, forced)
        macro = macro or seg.macro
        if seg.resolved:
            # Multi-location: the first location wins, unless it is only a small bare town name ("Atwell; Portland,
            # Oregon") and a later location resolves properly.
            if found is None or not found.strong and seg.strong:
                found, found_parts = seg, parts
            if found.strong:
                # "Georgia; Illinois; Texas": the other locations say which Georgia is meant.
                if found.alt_ccs:
                    others = [_resolve_parts(p, forced).cc for p in segments[i + 1 : i + 6]]
                    votes = [c for c in others if c in found.alt_ccs]
                    if votes:
                        found = _resolve_parts(found_parts, max(set(votes), key=votes.count))
                break
    if forced and (found is None or found.cc != forced):
        found = _Seg(cc=forced, resolved=True)
    # Structured fields from the source override what the free text says.
    if city or region:
        extra = [p for p in (_clean(city or ""), _clean(region or "")) if p]
        cc_hint = forced or (found.cc if found else None)
        if extra:
            s = _resolve_parts(extra + ([cc_hint] if cc_hint else []), cc_hint)
            if s.resolved:
                found = _Seg(
                    city=s.city or (city.strip() if city else None) or (found.city if found else None),
                    region=s.region or (region.strip() if region else None),
                    cc=s.cc,
                    resolved=True,
                )
            elif found is None:
                found = _Seg(city=city.strip() if city else None, region=region.strip() if region else None)
    if found is not None and (found.resolved or found.city):
        return Location(city=found.city, region=found.region, country_code=found.cc, remote=remote)
    if macro is None and remote and re.search(r"worldwide|world wide|anywhere|global", raw, re.I):
        macro = "Worldwide"
    if macro:
        return Location(city=None, region=macro, country_code=None, remote=remote)
    # Unknown place: keep its text as the city so different unknown places stay distinct.
    txt = first_text if first_text and fold(first_text) not in NOT_A_CITY else None
    return Location(city=txt, region=region, country_code=None, remote=remote)


def parse_location(
    raw: str | None, city: str | None = None, region: str | None = None, country: str | None = None
) -> Location:
    loc = _parse(raw or "", city or None, region or None, country or None)
    return Location(loc.city, loc.region, loc.country_code, loc.remote)  # callers may mutate their copy
