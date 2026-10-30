"""Near-duplicate detection: title normalization, MinHash, and the pairwise is_duplicate rule (fictional postings)."""

from joblens.ingest.dedupe import (
    DescSig,
    candidate_pairs,
    countries_mentioned,
    desc_signature,
    fingerprint_rule,
    is_duplicate,
    jaccard,
    normalize_title,
    seniority_markers,
    shingles,
    sig_similarity,
    site_qualifier,
    title_location,
)
from joblens.ingest.geo import parse_location

TEXT = (
    "Fictional Labs builds imaginary rockets for pretend customers. You will design ingestion pipelines in Python, "
    "own our data warehouse, mentor two engineers, and work with product on roadmap planning. We value kindness, "
    "written communication, and shipping small changes often. Requirements: five years of backend experience, SQL, "
    "cloud infrastructure, and a passion for reliable systems. Benefits include remote stipends and learning budget. "
)
OTHER = (
    "Pretend Corp is hiring a store associate to greet customers, restock shelves, run the till and keep the shop "
    "floor tidy. Weekend shifts required. No experience needed; we train you on the job and offer staff discounts. "
    "Apply with a short note about why you like retail and when you can start working with our friendly team. "
)


def job(**kw):
    base = {
        "source_id": "greenhouse",
        "external_id": "fictional:1",
        "title": "Senior Data Engineer",
        "company_name": "Fictional Labs",
        "location_raw": "Berlin, Germany",
        "workplace": "onsite",
        "canonical_url": None,
        "description_text": TEXT * 3,
    }
    base.update(kw)
    loc = parse_location(base["location_raw"])
    base.setdefault("city", loc.city)
    base.setdefault("country_code", loc.country_code)
    return base


def test_normalize_title():
    assert normalize_title("Sr. Data Engineer (m/w/d) - Remote, Berlin") == "senior data engineer"
    assert normalize_title("Data Engineer, Senior (R12345)") == "data engineer senior"
    assert normalize_title("Werkstudent*in Marketing (all genders)") == "werkstudent marketing"
    assert (
        normalize_title("Software Engineer - Mobile") == "software engineer mobile"
    )  # Mobile is not Alabama here
    assert normalize_title("C++ Developer") == "cpp developer"
    assert seniority_markers("Senior Engineer") != seniority_markers("Engineer")
    assert seniority_markers("Engineer II") != seniority_markers("Engineer III")
    assert title_location("Data Collector - Vienna, Austria") == ("vienna", "AT")
    assert title_location("Data Engineer, Backend") == (None, None)


def test_minhash_tracks_jaccard():
    a, b = (
        shingles(TEXT * 3),
        shingles(TEXT * 3 + "One extra closing sentence about the fictional office dog."),
    )
    est, cont = sig_similarity(desc_signature(TEXT * 3), desc_signature(TEXT * 3 + " extra words here"))
    assert jaccard(a, b) > 0.8 and est > 0.8 and cont > 0.9
    assert sig_similarity(desc_signature(TEXT), desc_signature(OTHER))[0] < 0.1
    sig = desc_signature(TEXT)
    assert DescSig.from_hex(sig.to_hex()) == sig
    assert desc_signature("").n == 0


def test_lsh_candidates():
    recs = [
        {"description_text": TEXT * 3},
        {"description_text": TEXT * 3 + " tiny edit"},
        {"description_text": OTHER * 3},
    ]
    assert (0, 1) in candidate_pairs(recs)
    assert (0, 2) not in candidate_pairs(recs)


def test_cross_source_copy_is_duplicate():
    a = job()
    b = job(
        source_id="arbeitnow", external_id="x-1", title="Senior Data Engineer (m/w/d)", location_raw="Berlin"
    )
    assert is_duplicate(a, b)[0]
    # Aggregator copy without a location, same text: duplicate.
    c = job(source_id="arbeitnow", external_id="x-2", location_raw=None, workplace="unknown")
    assert is_duplicate(a, c)[0]


def test_url_and_ats_id():
    a = job(canonical_url="https://boards.example/fictional/jobs/1")
    b = job(source_id="lever", external_id="zz", title="Totally different", canonical_url=a["canonical_url"])
    assert is_duplicate(a, b) == (True, "same canonical url")
    c = job(external_id="fictional:12345678")
    d = job(external_id="fictional-eu:12345678", title="Other title", location_raw="Paris")
    assert is_duplicate(c, d) == (True, "same ATS job id on two boards")


def test_not_duplicates():
    a = job()
    assert not is_duplicate(a, job(external_id="fictional:2", location_raw="Munich, Germany"))[
        0
    ]  # other city
    assert not is_duplicate(a, job(external_id="fictional:3", title="Data Engineer"))[0]  # other level
    assert not is_duplicate(a, job(external_id="fictional:4", company_name="Pretend Corp"))[0]
    assert not is_duplicate(a, job(external_id="fictional:5", description_text=OTHER * 3))[
        0
    ]  # other team text
    r1 = job(external_id="r:1", location_raw="Remote - Ireland", workplace="remote")
    r2 = job(external_id="r:2", location_raw="Remote - UK", workplace="remote")
    assert not is_duplicate(r1, r2)[0]  # remote per country
    s1 = job(external_id="s:1", location_raw="Mesa, AZ: Alma School")
    s2 = job(external_id="s:2", location_raw="Mesa, AZ: N Lindsay Rd")
    assert not is_duplicate(s1, s2)[0]  # two sites in one city on one board
    t1 = job(external_id="t:1", title="Data Collector - Vienna, Austria", location_raw="Network")
    t2 = job(external_id="t:2", title="Data Collector - Innsbruck, Austria", location_raw="Network")
    assert not is_duplicate(t1, t2)[0]
    # Boilerplate-identical text but another programme.
    g1 = job(external_id="g:1", title="Graduate Program, Product")
    g2 = job(external_id="g:2", title="Graduate Program, Management")
    assert not is_duplicate(g1, g2)[0]


def test_multi_country_listing_is_compatible():
    a = job(location_raw="Sweden (Remote)", workplace="remote")
    b = job(
        source_id="jobicy",
        external_id="9",
        location_raw="Germany, Ireland, Spain, Sweden, UK",
        workplace="remote",
    )
    assert countries_mentioned(b["location_raw"]) >= {"DE", "IE", "ES", "SE", "GB"}
    assert is_duplicate(a, b)[0]


def test_same_board_identical_repost():
    a = job(external_id="fictional:10", location_raw="Hyderabad")
    b = job(external_id="fictional:11", location_raw="Hyderabad")
    assert is_duplicate(a, b)[0]
    assert site_qualifier("Dallas, TX") == "" and site_qualifier("Dallas, TX (NE)") == "ne"


def test_fingerprint_baseline():
    a = job(location_raw="Remote - Ireland", workplace="remote")
    b = job(external_id="2", location_raw="Remote - UK", workplace="remote")
    assert fingerprint_rule(a, b)[0]  # the store merges remote jobs across countries today
    assert not is_duplicate(a, b)[0]


def test_onsite_multi_office_listing_is_a_country_conflict():
    """S4: an on-site 'NYC, US or London, UK' listing and a 'London, UK' copy are different countries (the merged
    row would show only one office); a remote list of countries still includes the other's (test above)."""
    a = job(source_id="arbeitnow", external_id="fict-1", location_raw="London, UK")
    b = job(source_id="ashby", external_id="fict:2", location_raw="NYC, US or London, UK", country_code="US")
    assert a["country_code"] == "GB" and "GB" in countries_mentioned(b["location_raw"])
    assert is_duplicate(a, b) == (False, "different location")
    # Same city name, different countries: never one opening.
    c = job(external_id="fict:3", location_raw="Cambridge, UK")
    d = job(external_id="fict:4", location_raw="Cambridge, MA, United States")
    assert c["country_code"] != d["country_code"]
    assert not is_duplicate(c, d)[0]
