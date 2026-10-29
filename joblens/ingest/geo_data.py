"""Offline geo tables: GeoNames-derived data (data/geonames.tsv.gz, CC BY 4.0) plus small curated alias tables.

`tables()` loads and indexes everything once (a few hundred ms) and is cached. Lookup keys come from `fold()`:
ASCII-folded, lower case, punctuation removed. Rebuild the data file with `scripts/build_geo.py`.
"""

from __future__ import annotations

import gzip
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

DATA_FILE = Path(__file__).with_name("data") / "geonames.tsv.gz"

_TRANSLIT = str.maketrans(
    {"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "đ": "d", "Đ": "D", "ı": "i",
     "œ": "oe", "Œ": "OE", "þ": "th", "ð": "d", "’": "", "'": "", "`": "", ".": "", "&": " and "}
)  # fmt: skip
_NONALNUM = re.compile(r"[^a-z0-9]+")


def fold(s: str | None) -> str:
    """'São Paulo' -> 'sao paulo', 'St. Louis' -> 'st louis', 'Tel Aviv-Yafo' -> 'tel aviv yafo'."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s.translate(_TRANSLIT)).encode("ascii", "ignore").decode().lower()
    return _NONALNUM.sub(" ", s).strip()


def is_latin(s: str) -> bool:
    return all(not ch.isalpha() or ord(ch) < 0x250 or 0x1E00 <= ord(ch) <= 0x1EFF for ch in s)


# --- curated tables -------------------------------------------------------------------------------------------

# Extra country names: common English variants and local names of big job markets. Keys are fold()ed.
COUNTRY_ALIASES: dict[str, str] = {
    "usa": "US", "us": "US", "u s": "US", "u s a": "US", "united states of america": "US", "america": "US",
    "the united states": "US", "unitedstates": "US", "estados unidos": "US", "etats unis": "US", "eeuu": "US",
    "uk": "GB", "u k": "GB", "great britain": "GB", "britain": "GB", "the united kingdom": "GB",
    "united kingdom of great britain and northern ireland": "GB",
    "deutschland": "DE", "allemagne": "DE", "alemania": "DE", "germania": "DE",
    "espana": "ES", "espagne": "ES", "spanien": "ES", "spagna": "ES",
    "osterreich": "AT", "oesterreich": "AT", "autriche": "AT",
    "schweiz": "CH", "suisse": "CH", "svizzera": "CH",
    "brasil": "BR", "italia": "IT", "italie": "IT", "polska": "PL", "pologne": "PL",
    "nederland": "NL", "the netherlands": "NL", "holland": "NL", "pays bas": "NL", "niederlande": "NL",
    "sverige": "SE", "norge": "NO", "danmark": "DK", "suomi": "FI",
    "nippon": "JP", "nihon": "JP", "turkiye": "TR", "turkey": "TR", "hellas": "GR", "ellada": "GR",
    "magyarorszag": "HU", "cesko": "CZ", "ceska republika": "CZ", "czech republic": "CZ",
    "belgique": "BE", "belgie": "BE", "belgien": "BE", "eire": "IE", "republic of ireland": "IE",
    "frankreich": "FR", "lietuva": "LT", "latvija": "LV", "eesti": "EE",
    "hrvatska": "HR", "srbija": "RS", "slovensko": "SK", "slovak republic": "SK", "slovenija": "SI",
    "ukraina": "UA", "rossiya": "RU", "russian federation": "RU",
    "korea": "KR", "republic of korea": "KR", "korea republic of": "KR", "korea south": "KR",
    "viet nam": "VN", "uae": "AE", "u a e": "AE", "emirates": "AE", "the uae": "AE",
    "ksa": "SA", "kingdom of saudi arabia": "SA", "saudi": "SA",
    "prc": "CN", "mainland china": "CN", "china mainland": "CN", "peoples republic of china": "CN",
    "hong kong sar": "HK", "hongkong": "HK", "macao": "MO", "macau": "MO", "taiwan roc": "TW",
    "chinese taipei": "TW", "bharat": "IN", "the philippines": "PH", "phillipines": "PH",
    "ivory coast": "CI", "cote divoire": "CI", "macedonia": "MK", "bosnia": "BA",
    "bosnia herzegovina": "BA", "burma": "MM", "lao": "LA", "laos": "LA", "vatican": "VA",
    "palestine": "PS", "trinidad": "TT", "dr congo": "CD", "drc": "CD",
    "democratic republic of the congo": "CD", "republic of the congo": "CG", "cabo verde": "CV",
    "east timor": "TL", "swaziland": "SZ", "the bahamas": "BS", "the gambia": "GM",
    "aotearoa": "NZ", "singapura": "SG", "us virgin islands": "VI", "turks and caicos": "TC",
    "netherlands": "NL", "palestinian territories": "PS", "timor leste": "TL", "czech": "CZ",
    "republic of korea south": "KR", "s korea": "KR", "the czech republic": "CZ", "ksa saudi arabia": "SA",
}  # fmt: skip
# Short aliases that count even in lower case ("remote, us").
LOWER_OK_CODES = {"us", "uk", "usa", "uae"}

# Macro regions (no country): key -> label stored in Location.region.
MACRO_REGIONS: dict[str, str] = {
    "emea": "EMEA", "europe middle east and africa": "EMEA", "apac": "APAC", "apj": "APAC", "asia pacific": "APAC",
    "asia pac": "APAC", "asiapac": "APAC", "asia and pacific": "APAC", "latam": "LATAM", "latin america": "LATAM",
    "lat am": "LATAM", "south america": "South America", "central america": "Central America",
    "americas": "Americas", "the americas": "Americas", "amer": "Americas", "amers": "Americas",
    "north america": "North America", "noram": "North America", "nam": "North America",
    "europe": "Europe", "eu": "Europe", "european union": "Europe", "eea": "Europe", "western europe": "Europe",
    "eastern europe": "Europe", "central europe": "Europe", "northern europe": "Europe", "southern europe": "Europe",
    "cee": "Europe", "central and eastern europe": "Europe", "nordics": "Nordics", "nordic": "Nordics",
    "nordic countries": "Nordics", "scandinavia": "Nordics", "dach": "DACH", "benelux": "Benelux",
    "uk and ireland": "UK & Ireland", "uki": "UK & Ireland", "uk i": "UK & Ireland", "mena": "MENA",
    "middle east": "Middle East", "gcc": "Middle East", "africa": "Africa", "sub saharan africa": "Africa",
    "asia": "Asia", "southeast asia": "Southeast Asia", "south east asia": "Southeast Asia",
    "south asia": "South Asia", "east asia": "East Asia", "oceania": "Oceania", "anz": "ANZ",
    "australia and new zealand": "ANZ", "worldwide": "Worldwide", "world wide": "Worldwide",
    "global": "Worldwide", "anywhere": "Worldwide", "international": "Worldwide",
    "anywhere in the world": "Worldwide", "earth": "Worldwide", "planet earth": "Worldwide",
}  # fmt: skip

# Abbreviations of first-level divisions -> GeoNames admin1 name. US postal codes are the GeoNames codes.
ADMIN_ABBR: dict[str, dict[str, str]] = {
    "CA": {"AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
           "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories", "NU": "Nunavut",
           "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec", "SK": "Saskatchewan", "YT": "Yukon",
           "PQ": "Quebec"},
    "AU": {"NSW": "New South Wales", "VIC": "Victoria", "QLD": "Queensland", "WA": "Western Australia",
           "SA": "South Australia", "TAS": "Tasmania", "ACT": "Australian Capital Territory",
           "NT": "Northern Territory"},
    "IN": {"NCR": "Delhi"},
    "DE": {"NRW": "North Rhine-Westphalia"},
}  # fmt: skip
# Extra admin1 names (local language / common variants) -> (cc, GeoNames admin1 name).
ADMIN_ALIASES: dict[str, tuple[str, str]] = {
    "bayern": ("DE", "Bavaria"), "nordrhein westfalen": ("DE", "North Rhine-Westphalia"),
    "niedersachsen": ("DE", "Lower Saxony"), "hessen": ("DE", "Hesse"), "sachsen": ("DE", "Saxony"),
    "thuringen": ("DE", "Thuringia"), "sachsen anhalt": ("DE", "Saxony-Anhalt"),
    "rhineland palatinate": ("DE", "Rheinland-Pfalz"), "baden wuerttemberg": ("DE", "Baden-Wurttemberg"),
    "baden wurttemberg": ("DE", "Baden-Wurttemberg"),
    "washington dc": ("US", "District of Columbia"), "washington d c": ("US", "District of Columbia"),
    "d c": ("US", "District of Columbia"), "dc": ("US", "District of Columbia"), "bay area": ("US", "California"), "sf bay area": ("US", "California"),
    "san francisco bay area": ("US", "California"), "silicon valley": ("US", "California"),
    "orissa": ("IN", "Odisha"), "pondicherry": ("IN", "Puducherry"), "ncr": ("IN", "Delhi"),
    "delhi ncr": ("IN", "Delhi"), "national capital region": ("IN", "Delhi"), "nct": ("IN", "Delhi"),
    "catalunya": ("ES", "Catalonia"), "cataluna": ("ES", "Catalonia"),
    "comunidad de madrid": ("ES", "Madrid"), "lombardia": ("IT", "Lombardy"), "ile de france": ("FR", "Île-de-France"),
    "estado de mexico": ("MX", "México"), "cdmx": ("MX", "Mexico City"), "distrito federal": ("MX", "Mexico City"),
}  # fmt: skip
# Countries whose division names are trusted on their own ("Texas", "Karnataka", "Bavaria"). Other countries'
# division names only count next to a matching city or country (so "Central" doesn't resolve to somewhere).
STRONG_ADMIN_COUNTRIES = {"US", "CA", "AU", "IN", "DE", "GB", "BR", "MX", "CN", "ES", "IT", "JP"}
# City aliases missing from GeoNames' name fields: key -> (cc, GeoNames city name).
CITY_ALIASES: dict[str, tuple[str, str]] = {
    "nyc": ("US", "New York City"), "new york city": ("US", "New York City"), "sf": ("US", "San Francisco"),
    "washington dc": ("US", "Washington"), "washington d c": ("US", "Washington"), "dc metro": ("US", "Washington"),
    "bangalore": ("IN", "Bengaluru"), "gurgaon": ("IN", "Gurugram"),
    "bombay": ("IN", "Mumbai"), "tel aviv yafo": ("IL", "Tel Aviv"), "tel aviv jaffa": ("IL", "Tel Aviv"),
    "cdmx": ("MX", "Mexico City"), "ciudad de mexico": ("MX", "Mexico City"), "mexico df": ("MX", "Mexico City"),
    "frankfurt": ("DE", "Frankfurt am Main"), "munchen": ("DE", "Munich"), "koln": ("DE", "Köln"),
    "cologne": ("DE", "Köln"), "wien": ("AT", "Vienna"), "zurich": ("CH", "Zürich"), "geneve": ("CH", "Geneva"),
    "praha": ("CZ", "Prague"), "warszawa": ("PL", "Warsaw"), "krakow": ("PL", "Kraków"), "lisboa": ("PT", "Lisbon"),
    "milano": ("IT", "Milan"), "roma": ("IT", "Rome"), "kiev": ("UA", "Kyiv"),
    "ho chi minh": ("VN", "Ho Chi Minh City"), "saigon": ("VN", "Ho Chi Minh City"),
    "hcmc": ("VN", "Ho Chi Minh City"), "bogota dc": ("CO", "Bogotá"), "bengaluru urban": ("IN", "Bengaluru"),
}  # fmt: skip
OBSOLETE_COUNTRIES = {"CS", "AN"}
# Places that are both a country and its main city.
CITY_STATES = {"SG": "Singapore", "HK": "Hong Kong", "MO": "Macau", "MC": "Monaco", "GI": "Gibraltar"}

# Strings that appear in location fields as noise; never resolved as a city.
NOT_A_CITY = {
    "remote", "hybrid", "onsite", "office", "virtual", "multiple", "various", "flexible", "any", "tbd", "n a", "na",
    "none", "other", "nationwide", "headquarters", "hq", "city", "contract", "permanent", "full time", "part time",
    "flex", "distributed", "telecommute", "us remote", "remote us", "in office", "on site", "client site", "remoto",
    "remota", "teletrabajo", "teletravail", "all", "usa only", "north central", "south central", "home office",
    "mid atlantic", "west coast", "east coast", "midwest", "pacific northwest", "new england", "southeast",
    "northeast", "southwest", "northwest", "gulf coast", "sun belt", "tri state", "tri state area", "blank",
}  # fmt: skip


@dataclass(slots=True)
class City:
    name: str
    cc: str
    admin1: str
    pop: int


@dataclass
class Tables:
    country_names: dict[str, str] = field(default_factory=dict)  # ISO2 -> name
    iso3: dict[str, str] = field(default_factory=dict)  # ISO3 -> ISO2
    country_keys: dict[str, str] = field(default_factory=dict)  # folded name/alias -> ISO2
    admin_names: dict[tuple[str, str], str] = field(default_factory=dict)  # (cc, code) -> display name
    admin_keys: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # folded name -> [(cc, code)]
    admin_abbr: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # 'TX' -> [('US', 'TX')]
    cities: list[City] = field(default_factory=list)
    city_primary: dict[str, list[int]] = field(default_factory=dict)  # folded name -> city ids
    city_alt: dict[str, list[int]] = field(default_factory=dict)  # folded alternate name -> city ids


_ADMIN_AFFIX = re.compile(
    r"^(state of|province of|region of|county of|city of)\s+|\s+(district|province|region|prefecture|governorate|"
    r"oblast|voivodeship|county|state|department|territory|municipality|autonomous community)$"
)


def _variants(key: str) -> list[str]:
    out = [key]
    for a, b in (
        ("saint ", "st "),
        ("sankt ", "st "),
        ("sainte ", "ste "),
        ("fort ", "ft "),
        ("mount ", "mt "),
    ):
        if key.startswith(a):
            out.append(b + key[len(a) :])
        elif key.startswith(b):
            out.append(a + key[len(b) :])
    return out


def _add(index: dict, key: str, value) -> None:
    lst = index.setdefault(key, [])
    if value not in lst:
        lst.append(value)


@cache
def tables() -> Tables:
    t = Tables()
    with gzip.open(DATA_FILE, "rt", encoding="utf-8") as fh:
        rows = [ln.rstrip("\n").split("\t") for ln in fh if not ln.startswith("#")]
    for f in rows:
        if f[0] == "C":
            if f[1] in OBSOLETE_COUNTRIES:
                continue
            iso2, iso3, name = f[1], f[2], f[3]
            t.country_names[iso2] = name
            t.iso3[iso3] = iso2
            t.country_keys[fold(name)] = iso2
        elif f[0] == "A":
            cc, code, name, ascii_name = f[1], f[2], f[3], f[4]
            t.admin_names[(cc, code)] = name
            keys = {fold(name), fold(ascii_name)}
            keys |= {_ADMIN_AFFIX.sub("", k).strip() for k in keys}
            for k in keys:
                if k:
                    _add(t.admin_keys, k, (cc, code))
            if cc == "US":
                _add(t.admin_abbr, code, (cc, code))
        else:
            name, ascii_name, cc, admin1, pop, alts = f[1], f[2], f[3], f[4], int(f[5]), f[6]
            idx = len(t.cities)
            t.cities.append(City(name, cc, admin1, pop))
            for k in {fold(name), fold(ascii_name)}:
                for v in _variants(k):
                    _add(t.city_primary, v, idx)
            for k in alts.split("|") if alts else ():
                for v in _variants(k):
                    _add(t.city_alt, v, idx)
    t.country_keys.update(COUNTRY_ALIASES)
    by_name = {(cc, fold(n)): code for (cc, code), n in t.admin_names.items()}
    for cc, abbrs in ADMIN_ABBR.items():
        for ab, name in abbrs.items():
            if code := by_name.get((cc, fold(name))):
                _add(t.admin_abbr, ab, (cc, code))
    for k, (cc, name) in ADMIN_ALIASES.items():
        if code := by_name.get((cc, fold(name))):
            _add(t.admin_keys, k, (cc, code))
    # Alternate names never shadow a country, macro region or noise word ("Mexico" is an alt name of Mexico City).
    for k in set(t.country_keys) | set(MACRO_REGIONS) | NOT_A_CITY:
        t.city_alt.pop(k, None)
    for k in NOT_A_CITY:
        t.city_primary.pop(k, None)
    for k, (cc, name) in CITY_ALIASES.items():
        ids = [i for i in t.city_primary.get(fold(name), []) if t.cities[i].cc == cc]
        if ids:
            best = max(ids, key=lambda i: t.cities[i].pop)
            lst = t.city_primary.setdefault(k, [])
            if best not in lst:
                lst.insert(0, best)
    return t
