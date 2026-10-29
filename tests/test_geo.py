"""Location parsing on real-world strings seen in Greenhouse, Lever, Ashby, Workday, SmartRecruiters and feeds."""

import time

import pytest

from joblens.ingest.geo import country_code, country_name, parse_location

# raw -> (city, region, country_code, remote); None in the expectation means "must be None".
CASES = [
    ("San Francisco, CA", ("San Francisco", "California", "US", False)),
    ("Remote - US", (None, None, "US", True)),
    ("Remote (EMEA)", (None, "EMEA", None, True)),
    ("Bengaluru, Karnataka, India", ("Bengaluru", "Karnataka", "IN", False)),
    ("London, England, United Kingdom", ("London", "England", "GB", False)),
    ("Draper, UT (Hybrid)", ("Draper", "Utah", "US", False)),
    ("Chicago/Miami/New York City", ("Chicago", "Illinois", "US", False)),
    ("Berlin or Remote", ("Berlin", "Berlin", "DE", True)),
    ("US-NY-New York", ("New York City", "New York", "US", False)),
    ("Tel Aviv, Israel", ("Tel Aviv", "Tel Aviv", "IL", False)),
    ("Tel Aviv-Yafo, Tel Aviv District, Israel", ("Tel Aviv", "Tel Aviv", "IL", False)),
    ("Prague, Czech Republic", ("Prague", "Prague", "CZ", False)),
    ("Seoul, South Korea", ("Seoul", "Seoul", "KR", False)),
    ("Hybrid - Amsterdam", ("Amsterdam", "North Holland", "NL", False)),
    ("2 Locations", (None, None, None, False)),
    ("Crystal City", ("Crystal City", "Texas", "US", False)),  # ambiguous: most populous
    ("Remote, Americas", (None, "Americas", None, True)),
    ("LATAM", (None, "LATAM", None, False)),
    ("APAC", (None, "APAC", None, False)),
    ("World Wide - Remote", (None, "Worldwide", None, True)),
    ("DEU", (None, None, "DE", False)),
    ("GB", (None, None, "GB", False)),
    ("Austin, TX", ("Austin", "Texas", "US", False)),
    ("Toronto, ON", ("Toronto", "Ontario", "CA", False)),
    ("Sydney NSW", ("Sydney", "New South Wales", "AU", False)),
    ("Munich, Bayern", ("Munich", "Bavaria", "DE", False)),
    ("Deutschland", (None, None, "DE", False)),
    ("España", (None, None, "ES", False)),
    ("Österreich", (None, None, "AT", False)),
    ("Schweiz", (None, None, "CH", False)),
    ("Brasil", (None, None, "BR", False)),
    ("México", (None, None, "MX", False)),
    ("Polska", (None, None, "PL", False)),
    ("Nederland", (None, None, "NL", False)),
    ("Sverige", (None, None, "SE", False)),
    ("Washington, DC", ("Washington", "District of Columbia", "US", False)),
    ("Remote US", (None, None, "US", True)),
    ("Remote Canada", (None, None, "CA", True)),
    ("Campinas, São Paulo, Brasil", ("Campinas", "São Paulo", "BR", False)),
    ("Paris Office", ("Paris", "Île-de-France", "FR", False)),
    ("AirTrunk HQ - North Sydney", ("North Sydney", "New South Wales", "AU", False)),
    ("Hybrid- Fremont, CA", ("Fremont", "California", "US", False)),
    ("Annapolis Junction, MD", ("Annapolis Junction", "Maryland", "US", False)),  # town not in tables
    ("St. Louis, MO", ("St. Louis", "Missouri", "US", False)),
    ("Edinburgh, UK", ("Edinburgh", "Scotland", "GB", False)),
    ("Singapore", ("Singapore", None, "SG", False)),
    ("Atlanta, Georgia", ("Atlanta", "Georgia", "US", False)),
    ("Georgia", (None, None, "GE", False)),
    ("London, Ontario", ("London", "Ontario", "CA", False)),
    ("Lebanon, PA", ("Lebanon", "Pennsylvania", "US", False)),
    ("Berlin, DE", ("Berlin", "Berlin", "DE", False)),
    ("Indianapolis, IN", ("Indianapolis", "Indiana", "US", False)),
    ("Bengaluru, IN", ("Bengaluru", "Karnataka", "IN", False)),
    ("New York", ("New York City", "New York", "US", False)),
    ("California", (None, "California", "US", False)),
    ("Gurgaon", ("Gurugram", "Haryana", "IN", False)),
    ("Bangalore", ("Bengaluru", "Karnataka", "IN", False)),
    ("Remote - Anywhere in the US", (None, None, "US", True)),
    ("San Jose, CA 95134", ("San Jose", "California", "US", False)),
    ("Remote (US Only)", (None, None, "US", True)),
    ("Bay Area", (None, "California", "US", False)),
    ("US > Arizona > Phoenix", ("Phoenix", "Arizona", "US", False)),
    ("Toluca / MEX / Mexico", ("Toluca", "México", "MX", False)),
    ("Georgia; Illinois; Texas", (None, "Georgia", "US", False)),  # other locations disambiguate
    ("Budapest, Skopje", ("Budapest", "Budapest", "HU", False)),  # comma list -> first
    ("Dallas, TX, Bellevue, WA, Sunnyvale, CA", ("Dallas", "Texas", "US", False)),
    ("France, Italy", (None, None, "FR", False)),
    ("Hamilton, NJ", ("Hamilton", "New Jersey", "US", False)),
    ("US-OR-Jefferson", ("Jefferson", "Oregon", "US", False)),
    ("Moorgate London", ("London", "England", "GB", False)),
    ("Lucerne", ("Luzern", "Lucerne", "CH", False)),
    ("Playa Vista, Ca", ("Playa Vista", "California", "US", False)),
    ("Commerce, CA", ("Commerce", "California", "US", False)),
    ("Remote - US (North Central)", (None, None, "US", True)),
    ("Remote", (None, None, None, True)),
    ("Hybrid", (None, None, None, False)),
]


@pytest.mark.parametrize(("raw", "expected"), CASES, ids=[c[0] for c in CASES])
def test_parse_location(raw, expected):
    loc = parse_location(raw)
    assert (loc.city, loc.region, loc.country_code, loc.remote) == expected


def test_structured_fields_win():
    assert parse_location("Remote", country="DE").country_code == "DE"
    loc = parse_location(None, city="Toronto", region="ON", country="CA")
    assert (loc.city, loc.region, loc.country_code) == ("Toronto", "Ontario", "CA")
    loc = parse_location("London", country="CA")
    assert (loc.city, loc.region, loc.country_code) == ("London", "Ontario", "CA")
    assert parse_location("Springfield", region="Illinois").country_code == "US"


def test_unknown_place_keeps_text():
    loc = parse_location("Stationsplein Zuid")
    assert loc.city == "Stationsplein Zuid" and loc.country_code is None


def test_country_helpers():
    assert country_name("DE") == "Germany" and country_name("XX") is None
    assert country_code("Deutschland") == "DE"
    assert country_code("gbr") == "GB" and country_code("uk") == "GB" and country_code("usa") == "US"
    assert country_code("Atlantis") is None


def test_returns_independent_copies():
    a = parse_location("Austin, TX")
    a.city = "changed"
    assert parse_location("Austin, TX").city == "Austin"


def test_fast_enough():
    parse_location("warm up")
    raws = [f"Town{i}, {st}" for i, st in enumerate(["CA", "TX", "NY", "Germany", "India"] * 200)]
    t = time.perf_counter()
    for r in raws:
        parse_location(r)
    assert (time.perf_counter() - t) / len(raws) < 0.002  # cold; memoized calls are ~1 µs
