"""Ingest-time dedupe applies resplit's rules (scorecard S4): a new posting is judged against every badge's own view
of the merged job, not only against the merged row, whose place can be stale. Fictional data only."""

import pytest

from joblens.config import get_settings
from joblens.db import connect, migrate
from joblens.ingest import resplit as rs
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs

TEXT = " ".join(f"fictionalasic{i}" for i in range(120))


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "s4.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(path))
    get_settings.cache_clear()
    conn = connect(path)
    migrate(conn)
    for sid, kind in (("greenhouse", "ats"), ("workable", "ats"), ("himalayas", "aggregator")):
        ensure_source(conn, sid, kind)
    yield conn
    conn.close()
    get_settings.cache_clear()


def _raw(ext, loc, source_id="greenhouse", title="Fictional ASIC Design Engineer", **kw) -> RawJob:
    return RawJob(
        source_id=source_id,
        external_id=ext,
        title=title,
        company_name="Fictional Silicon",
        location_raw=loc,
        description_html=TEXT,
        source_url=f"https://boards.example.test/{ext}",
        **kw,
    )


def _ingest(conn, *raws):
    for r in raws:
        upsert_jobs(conn, [normalize(r)])


def _job_of(conn, ext) -> int:
    return conn.execute("SELECT job_id FROM job_sources WHERE external_id = ?", (ext,)).fetchone()[0]


def test_same_board_same_title_different_city_stays_apart_when_row_place_is_stale(db):
    """The row was created while the first posting only said 'Israel'; that posting now says Tel Aviv. A Haifa
    posting of the same template (same requisition, identical text) must not merge through the stale row."""
    req = {"requisition_id": "2204"}
    _ingest(db, _raw("fict:1", "Israel", extra=req), _raw("fict:1", "Tel Aviv, Israel", extra=req))
    _ingest(db, _raw("fict:2", "Haifa, Israel", extra=req))
    assert _job_of(db, "fict:1") != _job_of(db, "fict:2")
    assert rs.resplit(db, cache_dir=None, dry_run=True)["jobs_split"] == 0


def test_cross_source_copy_judged_against_each_badge_place(db):
    """The row says Germany (the Workable posting's first place); the Workable posting now says Italy. A Himalayas
    copy restricted to Germany would merge with the row but not with the Workable posting it is attached to."""
    _ingest(
        db,
        _raw("fict:A1", "Germany", "workable", workplace_raw="remote"),
        _raw("fict:A1", "Italy", "workable", workplace_raw="remote"),
    )
    _ingest(db, _raw("companies/fict/jobs/asic", "Germany", "himalayas", workplace_raw="remote"))
    assert _job_of(db, "fict:A1") != _job_of(db, "companies/fict/jobs/asic")
    assert rs.resplit(db, cache_dir=None, dry_run=True)["jobs_split"] == 0


def test_true_cross_source_copy_still_merges(db):
    _ingest(
        db,
        _raw("fict:A1", "Italy", "workable", workplace_raw="remote"),
        _raw("companies/fict/jobs/asic", "Italy", "himalayas", workplace_raw="remote"),
    )
    assert _job_of(db, "fict:A1") == _job_of(db, "companies/fict/jobs/asic")


def test_resplit_keeps_an_ingest_merge_whose_place_parses_differently_with_a_city_hint(db):
    """Two remote postings in Virginia merge at ingest. resplit used to re-derive each badge's region from its
    snapshot with the city as a hint, which places 'Arlington, VA' in Texas, and then split them again."""
    _ingest(
        db,
        _raw("fict:1", "Tysons Corner, VA", workplace_raw="remote"),
        _raw("fict:2", "Arlington, VA", workplace_raw="remote"),
    )
    assert _job_of(db, "fict:1") == _job_of(db, "fict:2")
    assert rs.resplit(db, cache_dir=None, dry_run=True)["jobs_split"] == 0
