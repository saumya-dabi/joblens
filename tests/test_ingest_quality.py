"""P2 quality pass: company names for slug-only boards, posting-date sanity, the visible_jobs view, feed expiry.

All data is fictional.
"""

import importlib.util
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from joblens.db import connect, migrate
from joblens.ingest import seeds
from joblens.ingest.expire import expire_stale
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.run import run_source
from joblens.ingest.store import ensure_source, sane_posted_at, upsert_jobs


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime.now(UTC)


@pytest.fixture
def names_dir(tmp_path, monkeypatch):
    (tmp_path / "company_names.tsv").write_text(
        "# ats\tslug\tname\nlever\tfictionalabs\tFictional Labs\nashby\tfictco\tFictCo AI\nashby\tblank\t\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(seeds, "SEED_DIR", tmp_path)
    seeds.clear_company_names_cache()
    yield tmp_path
    seeds.clear_company_names_cache()


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "q.db")
    migrate(c)
    return c


# --- company names -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "slug,name",
    [
        ("fictional-co", "Fictional Co"),
        ("acme_ai", "Acme AI"),
        ("backflip.ai", "Backflip AI"),
        ("FictionalWidgets", "Fictional Widgets"),
        ("fictionalhq", "Fictionalhq"),
        ("3d-fict", "3D Fict"),
        ("", ""),
    ],
)
def test_prettify_slug(slug, name):
    assert seeds.prettify_slug(slug) == name


def test_company_name_lookup(names_dir):
    assert seeds.company_name("lever", "FictionalAbs".lower()) == "Fictional Labs"
    assert seeds.company_name("LEVER", "FICTIONALABS") == "Fictional Labs"  # case-insensitive
    assert seeds.company_name("ashby", "fictco") == "FictCo AI"
    assert seeds.company_name("ashby", "blank") == "Blank"  # empty name falls through to the prettifier
    assert seeds.company_name("lever", "other-co", default="Given Name") == "Given Name"
    assert seeds.company_name("lever", "other-co") == "Other Co"


def _mock(routes: dict) -> PoliteClient:
    def handler(request: httpx.Request):
        payload = routes.get(request.url.path)
        return httpx.Response(200, json=payload) if payload is not None else httpx.Response(404, json={})

    return PoliteClient(min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_lever_and_ashby_use_names_file(names_dir):
    from joblens.ingest.sources.ashby import Ashby
    from joblens.ingest.sources.lever import Lever

    client = _mock(
        {
            "/v0/postings/fictionalabs": [{"id": "x1", "text": "Fictional Engineer", "categories": {}}],
            "/posting-api/job-board/fictco": {"jobs": [{"id": "y1", "title": "Fictional Analyst"}]},
            "/posting-api/job-board/unknown-board": {"jobs": [{"id": "z1", "title": "Fictional Role"}]},
        }
    )
    assert Lever().fetch(client, "fictionalabs").jobs[0].company_name == "Fictional Labs"
    assert Ashby().fetch(client, "fictco").jobs[0].company_name == "FictCo AI"
    assert Ashby().fetch(client, "unknown-board").jobs[0].company_name == "Unknown Board"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "build_company_names", seeds.PROJECT_ROOT / "scripts" / "build_company_names.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_company_names_parsers():
    mod = _load_script()
    assert (
        mod.name_from_lever_html("<html><title>Fictional Labs &amp; Co</title></html>")
        == "Fictional Labs & Co"
    )
    assert mod.name_from_lever_html("<title>Not found – 404 error</title>") is None
    page = '<title>FictCo Jobs</title><script>{"organization":{"organizationId":"u-1","name":"FictCo \\u0026 Sons"'
    assert mod.name_from_ashby_html(page) == "FictCo & Sons"
    assert mod.name_from_ashby_html("<title>Fict Robotics Jobs</title>") == "Fict Robotics"
    assert mod.name_from_ashby_html('<title>Jobs</title>"organization":null') is None
    page = "<title>Fictional Systems - Associate Manager - Field Marketing</title>"
    assert mod.name_from_lever_posting(page, "Associate Manager - Field Marketing") == "Fictional Systems"
    assert mod.name_from_lever_posting(page, "Other Role") is None
    assert mod.clean_name("Fict Health Careers") == "Fict Health"
    assert mod.clean_name("Fict - Analytics [old]") == "Fict - Analytics"


def _raw(ext: str, company: str = "Fictional Labs", **kw) -> RawJob:
    base = dict(
        source_id="lever",
        external_id=ext,
        title="Fictional Data Engineer",
        company_name=company,
        location_raw="Berlin, Germany",
        description_html="<p>Fictional text about pipelines and data for a fictional company.</p>",
        source_url=f"https://jobs.example.test/{ext}",
        company_ats="lever",
        company_ats_slug="fictionalabs",
    )
    base.update(kw)
    return RawJob(**base)


def test_single_source_job_follows_corrected_company_name(conn):
    ensure_source(conn, "lever", "ats")
    upsert_jobs(conn, [normalize(_raw("fictionalabs:1", company="Fictionalabs"))])
    upsert_jobs(conn, [normalize(_raw("fictionalabs:1", company="Fictional Labs"))])
    job = conn.execute("SELECT company_name, company_id FROM jobs").fetchone()
    comp = conn.execute(
        "SELECT name, ats, ats_slug FROM companies WHERE id = ?", (job["company_id"],)
    ).fetchone()
    assert job["company_name"] == "Fictional Labs"
    assert (comp["name"], comp["ats"], comp["ats_slug"]) == ("Fictional Labs", "lever", "fictionalabs")
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 1
    badge = conn.execute("SELECT raw_json FROM job_sources").fetchone()[0]
    assert '"_badge"' in badge and "Fictional Data Engineer" in badge


# --- posting dates and visibility ------------------------------------------------------------------------------


def test_sane_posted_at():
    seen = "2026-10-29T12:00:00Z"
    assert sane_posted_at(None, seen) is None
    assert sane_posted_at("2027-01-01T00:00:00Z", seen) == seen
    assert sane_posted_at("1970-01-01T00:00:00Z", seen) is None
    assert sane_posted_at("2026-10-01T00:00:00Z", seen) == "2026-10-01T00:00:00Z"


def test_future_posted_at_becomes_first_seen(conn):
    ensure_source(conn, "lever", "ats")
    seen = iso(NOW)
    upsert_jobs(
        conn, [normalize(_raw("fictionalabs:9", posted_at=iso(NOW + timedelta(days=40))))], seen_at=seen
    )
    assert conn.execute("SELECT posted_at FROM jobs").fetchone()[0] == seen


def test_greenhouse_ignores_updated_at():
    from joblens.ingest.sources.greenhouse import Greenhouse

    client = _mock(
        {
            "/v1/boards/fict/jobs": {
                "jobs": [
                    {"id": 1, "title": "A", "company_name": "Fict", "updated_at": "2026-10-28T00:00:00Z"},
                    {
                        "id": 2,
                        "title": "B",
                        "company_name": "Fict",
                        "first_published": "2026-09-01T00:00:00Z",
                    },
                ]
            }
        }
    )
    jobs = Greenhouse().fetch(client, "fict").jobs
    assert [j.posted_at for j in jobs] == [None, "2026-09-01T00:00:00Z"]


def test_visible_jobs_view(conn):
    ensure_source(conn, "lever", "ats")
    old, recent = iso(NOW - timedelta(days=60)), iso(NOW - timedelta(days=5))
    upsert_jobs(conn, [normalize(_raw("fictionalabs:old", title="Old Role", posted_at=old))])
    upsert_jobs(conn, [normalize(_raw("fictionalabs:new", title="New Role", posted_at=recent))])
    # No posting date: freshness falls back to first_seen_at (recent here, old for the second one).
    upsert_jobs(conn, [normalize(_raw("fictionalabs:nod", title="Undated Role"))])
    upsert_jobs(conn, [normalize(_raw("fictionalabs:nod2", title="Undated Old Role"))], seen_at=old)
    upsert_jobs(conn, [normalize(_raw("fictionalabs:shut", title="Closed Role", posted_at=recent))])
    conn.execute("UPDATE jobs SET closed_at = ? WHERE title = 'Closed Role'", (iso(NOW),))
    titles = {r[0] for r in conn.execute("SELECT title FROM visible_jobs")}
    assert titles == {"New Role", "Undated Role"}
    row = conn.execute("SELECT fresh_at FROM visible_jobs WHERE title = 'New Role'").fetchone()
    assert row[0] == recent


# --- expiry ---------------------------------------------------------------------------------------------------


def _feed(ext: str, title: str, source: str = "himalayas") -> RawJob:
    return RawJob(
        source_id=source,
        external_id=ext,
        title=title,
        company_name="Fict Feed Co",
        location_raw="Remote",
        description_html="Fictional remote role " * 20,
        source_url=f"https://feed.example.test/{ext}",
    )


def test_expire_closes_stale_feed_only_jobs(conn):
    ensure_source(conn, "himalayas", "aggregator")
    ensure_source(conn, "linkedin_guest", "search")
    ensure_source(conn, "lever", "ats")
    stale, fresh = iso(NOW - timedelta(days=30)), iso(NOW - timedelta(days=2))
    upsert_jobs(conn, [normalize(_feed("f1", "Stale Feed Role"))], seen_at=stale)
    upsert_jobs(conn, [normalize(_feed("li1", "Stale Search Role", source="linkedin_guest"))], seen_at=stale)
    upsert_jobs(conn, [normalize(_feed("f2", "Fresh Feed Role"))], seen_at=fresh)
    # A job a feed stopped showing but an ATS board still lists stays open.
    upsert_jobs(
        conn, [normalize(_raw("fictionalabs:7", title="Shared Role", posted_at=stale))], seen_at=fresh
    )
    shared = conn.execute("SELECT id FROM jobs WHERE title = 'Shared Role'").fetchone()[0]
    conn.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, first_seen_at, last_seen_at) VALUES (?,?,?,?,?)",
        (shared, "himalayas", "f3", stale, stale),
    )
    # ATS postings are never expired by age (board snapshots close them).
    upsert_jobs(conn, [normalize(_raw("fictionalabs:8", title="Old ATS Role"))], seen_at=stale)

    dry = expire_stale(conn, dry_run=True)
    assert dry["stale_badges"] == 3 and dry["would_close"] == 2
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL").fetchone()[0] == 0

    out = expire_stale(conn)
    assert out["closed"] == 2
    closed = {r[0] for r in conn.execute("SELECT title FROM jobs WHERE closed_at IS NOT NULL")}
    assert closed == {"Stale Feed Role", "Stale Search Role"}
    gone = conn.execute("SELECT gone_at FROM job_sources WHERE external_id = 'f3'").fetchone()[0]
    assert gone is not None
    assert expire_stale(conn)["stale_badges"] == 0  # idempotent

    # Seen again later: reopened by the store.
    upsert_jobs(conn, [normalize(_feed("f1", "Stale Feed Role"))])
    assert conn.execute("SELECT closed_at FROM jobs WHERE title = 'Stale Feed Role'").fetchone()[0] is None


def test_run_source_still_closes_dropped_board_postings(conn):
    """Regression guard for the store changes: the ATS snapshot closure path is unchanged."""
    payload = [
        {"id": "a", "text": "Fict A", "categories": {}},
        {"id": "b", "text": "Fict B", "categories": {}},
    ]
    run_source(conn, "lever", targets=["fict"], client=_mock({"/v0/postings/fict": payload}))
    out = run_source(conn, "lever", targets=["fict"], client=_mock({"/v0/postings/fict": payload[:1]}))
    assert out["closed"] == 1


def test_feed_runs_skip_postings_older_than_visibility(conn):
    def muse(i: int, days: int) -> dict:
        return {
            "id": i,
            "name": f"Fictional Muse Role {i}",
            "publication_date": iso(NOW - timedelta(days=days)),
            "company": {"name": "Fictional Muse Co"},
            "refs": {"landing_page": f"https://muse.example.test/{i}"},
        }

    def handler(request: httpx.Request):
        page = int(request.url.params["page"])
        results = [muse(1, 3), muse(2, 400), muse(3, 44)] if page == 0 else []
        return httpx.Response(200, json={"page": page, "page_count": 1, "results": results})

    client = PoliteClient(min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None)
    out = run_source(conn, "themuse", client=client)
    assert out["seen"] == 2
    titles = {r[0] for r in conn.execute("SELECT title FROM jobs")}
    assert titles == {"Fictional Muse Role 1", "Fictional Muse Role 3"}


# --- production merge vetoes (evals/dedupe/PROD_CHECK.md) -----------------------------------------------------

# Unique words so 5-word shingles don't collapse: a shared company boilerplate plus a team paragraph.
BOILER = " ".join(f"fictionalcorp{i}" for i in range(150))
TEAM_A = " " + " ".join(f"defenceteam{i}" for i in range(25))
TEAM_B = " " + " ".join(f"energyteam{i}" for i in range(25))


def _gh(ext: str, title: str, loc: str, desc: str, **kw) -> RawJob:
    return RawJob(
        source_id=kw.pop("source_id", "greenhouse"),
        external_id=ext,
        title=title,
        company_name="Fictional Corp",
        location_raw=loc,
        description_html=desc,
        source_url=f"https://boards.example.test/{ext}",
        **kw,
    )


def _jobs(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def test_veto_same_board_different_team_text(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_gh("c:1", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A))])
    upsert_jobs(conn, [normalize(_gh("c:2", "Fictional ML Engineer", "London, UK", BOILER + TEAM_B))])
    assert _jobs(conn) == 2
    # An identical second listing on the board is still one job (rule 5: listings, not headcount).
    upsert_jobs(conn, [normalize(_gh("c:3", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A))])
    assert _jobs(conn) == 2


def test_veto_different_region_same_city_name(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_gh("c:1", "Fictional Driver", "Norfolk, MA", BOILER + TEAM_A))])
    upsert_jobs(conn, [normalize(_gh("c:2", "Fictional Driver", "Norfolk, VA", BOILER + TEAM_A))])
    assert _jobs(conn) == 2


def test_veto_non_latin_title_words(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_gh("c:1", "梅田|Fictional Brand Rep", "Osaka, Japan", BOILER + TEAM_A))])
    upsert_jobs(conn, [normalize(_gh("c:2", "心斎橋|Fictional Brand Rep", "Osaka, Japan", BOILER + TEAM_A))])
    assert _jobs(conn) == 2


def test_veto_requisition_ids_when_no_text(conn):
    ensure_source(conn, "smartrecruiters", "ats")

    def sr(ext, ref):
        return _gh(
            ext,
            "Fictional Principal Engineer",
            "Chicago, IL",
            "",
            source_id="smartrecruiters",
            extra={"ref_number": ref},
        )

    upsert_jobs(conn, [normalize(sr("Fict:1", "R001"))])
    upsert_jobs(conn, [normalize(sr("Fict:2", "R002"))])
    assert _jobs(conn) == 2
    upsert_jobs(conn, [normalize(sr("Fict:3", "R001"))])  # same requisition posted twice -> one job
    assert _jobs(conn) == 2


def test_cross_source_merge_not_vetoed(conn):
    ensure_source(conn, "greenhouse", "ats")
    ensure_source(conn, "himalayas", "aggregator")
    upsert_jobs(conn, [normalize(_gh("c:1", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A))])
    upsert_jobs(
        conn,
        [normalize(_gh("h1", "Fictional ML Engineer", "London", BOILER + TEAM_A, source_id="himalayas"))],
    )
    assert _jobs(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM job_sources").fetchone()[0] == 2


def test_workday_company_leading_dash():
    from joblens.ingest.sources.workday import clean_company

    assert clean_company("- Fictional Bankers Association", "aba") == "Fictional Bankers Association"


def test_board_with_two_company_names_keeps_one_company(conn):
    ensure_source(conn, "greenhouse", "ats")

    def gh(ext, company):
        return _raw(
            ext, company=company, source_id="greenhouse", company_ats="greenhouse", company_ats_slug="fictco"
        )

    upsert_jobs(conn, [normalize(gh("fictco:1", "Fict Co Holdings"))])
    upsert_jobs(conn, [normalize(gh("fictco:2", "Fict Co Health"))])
    rows = conn.execute("SELECT name FROM companies").fetchall()
    assert [r[0] for r in rows] == ["Fict Co Holdings"]  # not renamed: the old name was not just the slug
    assert conn.execute("SELECT COUNT(DISTINCT company_id) FROM jobs").fetchone()[0] == 1


# --- S4: requisition-id and country conflicts are hard blockers ------------------------------------------------


def _req_job(ext, req, loc="Chicago, IL", desc=BOILER + TEAM_A, source_id="greenhouse"):
    return _gh(ext, "Fictional Wholesale Director", loc, desc, source_id=source_id, extra=req)


PAY_NOTE = " fictionalpay band three applies here"  # near-identical text: J >= DESC_NEAR_DUP, not equal


def test_different_requisition_ids_never_merge_even_with_near_identical_text(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_req_job("c:1", {"requisition_id": "1499"}))])
    upsert_jobs(
        conn, [normalize(_req_job("c:2", {"requisition_id": "1500"}, desc=BOILER + TEAM_A + PAY_NOTE))]
    )
    assert _jobs(conn) == 2
    # Another place on the board with the same text and its own requisition: apart too.
    upsert_jobs(conn, [normalize(_req_job("c:3", {"requisition_id": "1501"}, loc="Remote"))])
    assert _jobs(conn) == 3


def test_identical_listing_with_other_requisition_id_is_one_job(conn):
    """Labelling rule 5 (evals/dedupe/README.md): the identical posting (title, location string and text) listed
    twice on one board is one job even when each copy carries its own requisition (headcount, not openings)."""
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_req_job("c:1", {"requisition_id": "1499"}))])
    upsert_jobs(conn, [normalize(_req_job("c:2", {"requisition_id": "1500"}))])
    assert _jobs(conn) == 1


def test_different_requisition_ids_across_sources_never_merge(conn):
    ensure_source(conn, "greenhouse", "ats")
    ensure_source(conn, "smartrecruiters", "ats")
    upsert_jobs(conn, [normalize(_req_job("c:1", {"requisition_id": "569"}))])
    upsert_jobs(conn, [normalize(_req_job("S:2", {"ref_number": "21"}, source_id="smartrecruiters"))])
    assert _jobs(conn) == 2


def test_same_requisition_id_still_merges(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_req_job("c:1", {"requisition_id": "R-7"}))])
    upsert_jobs(conn, [normalize(_req_job("c:2", {"requisition_id": "R-7"}))])
    assert _jobs(conn) == 1


def test_missing_requisition_id_on_one_side_keeps_old_behaviour(conn):
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(conn, [normalize(_req_job("c:1", {"requisition_id": "R-7"}))])
    upsert_jobs(conn, [normalize(_req_job("c:2", {}))])  # identical listing, no req id: merges as before
    assert _jobs(conn) == 1
    upsert_jobs(
        conn, [normalize(_req_job("c:3", {}, desc=BOILER + TEAM_B))]
    )  # other team text: apart as before
    assert _jobs(conn) == 2


def test_country_conflict_blocks_merge(conn):
    ensure_source(conn, "arbeitnow", "aggregator")
    ensure_source(conn, "ashby", "ats")
    upsert_jobs(conn, [normalize(_req_job("fict-1", {}, loc="London, UK", source_id="arbeitnow"))])
    upsert_jobs(conn, [normalize(_req_job("fict:2", {}, loc="NYC, US or London, UK", source_id="ashby"))])
    rows = conn.execute("SELECT country_code FROM jobs ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["GB", "US"]
