"""Re-split of merges made before the store vetoes existed (joblens/ingest/resplit.py). Fictional data only."""

import json

import httpx
import pytest

from joblens.config import get_settings
from joblens.db import connect, migrate
from joblens.ingest import resplit as rs
from joblens.ingest import store
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs

BOILER = " ".join(f"fictionalcorp{i}" for i in range(150))
TEAM_A = " " + " ".join(f"defenceteam{i}" for i in range(25))
TEAM_B = " " + " ".join(f"energyteam{i}" for i in range(25))


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "resplit.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(path))
    get_settings.cache_clear()
    conn = connect(path)
    migrate(conn)
    for sid, kind in (("greenhouse", "ats"), ("smartrecruiters", "ats"), ("himalayas", "aggregator")):
        ensure_source(conn, sid, kind)
    yield conn
    conn.close()
    get_settings.cache_clear()


def _raw(ext, title, loc, desc, source_id="greenhouse", **kw) -> RawJob:
    return RawJob(
        source_id=source_id,
        external_id=ext,
        title=title,
        company_name="Fictional Corp",
        location_raw=loc,
        description_html=desc,
        source_url=f"https://boards.example.test/{ext}",
        **kw,
    )


def _merge_like_before_vetoes(conn, monkeypatch, *raws):
    """Upsert as the store did before merge_veto existed: every is_duplicate match merges."""
    with monkeypatch.context() as m:
        m.setattr(store, "merge_veto", lambda *a, **k: None)
        m.setattr(store, "_joins_badges", lambda *a, **k: True)  # nor the badge-view check (S4)
        for r in raws:
            upsert_jobs(conn, [normalize(r)])


def _count(conn, table="jobs") -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _job_of(conn, ext) -> int:
    return conn.execute("SELECT job_id FROM job_sources WHERE external_id = ?", (ext,)).fetchone()[0]


def _fts(conn, word) -> list[int]:
    return [r[0] for r in conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ?", (word,))]


def _gh_board(postings: dict[str, list[dict]]):
    """Mock boards-api.greenhouse.io: {board: [posting, ...]}."""

    def handler(request: httpx.Request):
        board = request.url.path.split("/")[3]
        if board not in postings:
            return httpx.Response(404)
        return httpx.Response(200, json={"jobs": postings[board]})

    return lambda opts: PoliteClient(**opts, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def _gh_posting(pid, title, loc, content, req=None):
    return {
        "id": pid,
        "title": title,
        "location": {"name": loc},
        "content": content,
        "absolute_url": f"https://boards.example.test/fict:{pid}",
        "first_published": "2026-10-01T00:00:00Z",
        **({"requisition_id": req} if req else {}),
    }


def test_same_board_team_text_split_via_refetch(db, monkeypatch, tmp_path):
    a = _raw("fict:1", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A)
    b = _raw("fict:2", "Fictional ML Engineer", "London, UK", BOILER + TEAM_B)
    _merge_like_before_vetoes(db, monkeypatch, a, b)
    assert _count(db) == 1 and _count(db, "job_sources") == 2
    job_id = _job_of(db, "fict:1")
    db.execute("INSERT INTO users(id, email) VALUES (1, 'fictional@example.test')")
    db.execute("INSERT INTO saved_jobs(user_id, job_id) VALUES (1, ?)", (job_id,))

    cache = tmp_path / "cache"
    client = _gh_board(
        {
            "fict": [
                _gh_posting(1, "Fictional ML Engineer", "London, UK", BOILER + TEAM_A),
                _gh_posting(2, "Fictional ML Engineer", "London, UK", BOILER + TEAM_B),
            ]
        }
    )
    got = rs.refetch_boards(db, cache_dir=cache, sources=("greenhouse",), client_factory=client)
    assert got["by_source"]["greenhouse"]["postings"] == 2

    dry = rs.resplit(db, dry_run=True, cache_dir=cache)
    assert dry["jobs_split"] == 1 and dry["badges_moved"] == 1 and dry["views"] == {"refetch": 2}
    assert _count(db) == 1  # dry run wrote nothing

    out = rs.resplit(db, cache_dir=cache)
    assert out["jobs_split"] == 1 and out["new_jobs"] == 1
    assert any(r.startswith("same board, text not identical") for r in out["reasons"])
    assert _count(db) == 2
    assert _job_of(db, "fict:1") == job_id  # the primary badge keeps the id ...
    assert (
        db.execute("SELECT job_id FROM saved_jobs").fetchone()[0] == job_id
    )  # ... and the saved job with it
    new_id = _job_of(db, "fict:2")
    assert new_id != job_id
    new = db.execute("SELECT * FROM jobs WHERE id = ?", (new_id,)).fetchone()
    assert new["title"] == "Fictional ML Engineer" and new["closed_at"] is None
    assert "energyteam3" in new["description_text"]
    assert _fts(db, "energyteam3") == [new_id]  # FTS follows through the triggers
    assert _fts(db, "defenceteam3") == [job_id]

    again = rs.resplit(db, cache_dir=cache)  # idempotent
    assert again["jobs_split"] == 0 and again["jobs_checked"] == 0


def test_identical_listings_stay_merged(db, monkeypatch, tmp_path):
    a = _raw("fict:1", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A)
    b = _raw("fict:2", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A)
    _merge_like_before_vetoes(db, monkeypatch, a, b)
    cache = tmp_path / "cache"
    client = _gh_board(
        {"fict": [_gh_posting(i, "Fictional ML Engineer", "London, UK", BOILER + TEAM_A) for i in (1, 2)]}
    )
    rs.refetch_boards(db, cache_dir=cache, sources=("greenhouse",), client_factory=client)
    assert rs.resplit(db, cache_dir=cache)["jobs_split"] == 0
    assert _count(db) == 1


def test_region_and_non_latin_words_from_snapshots(db, monkeypatch):
    _merge_like_before_vetoes(
        db,
        monkeypatch,
        _raw("fict:1", "Fictional Driver", "Norfolk, MA", BOILER),
        _raw("fict:2", "Fictional Driver", "Norfolk, VA", BOILER),
        _raw("fict:3", "梅田|Fictional Brand Rep", "Osaka, Japan", BOILER),
        _raw("fict:4", "心斎橋|Fictional Brand Rep", "Osaka, Japan", BOILER),
    )
    assert _count(db) == 2
    out = rs.resplit(db, cache_dir=None)  # offline: the store's `_badge` snapshots only
    assert out["views"] == {"snapshot": 4}
    assert out["jobs_split"] == 2
    assert set(out["reasons"]) == {"different region", "different non-Latin title words"}
    assert len({_job_of(db, f"fict:{i}") for i in range(1, 5)}) == 4
    assert rs.resplit(db, cache_dir=None)["jobs_split"] == 0


def test_requisition_ids_without_text_or_snapshot(db, monkeypatch):
    def sr(ext, ref):
        return _raw(
            ext,
            "Fictional Principal Engineer",
            "Chicago, IL",
            "",
            "smartrecruiters",
            extra={"ref_number": ref},
        )

    _merge_like_before_vetoes(
        db, monkeypatch, sr("Fict:1", "R001"), sr("Fict:2", "R002"), sr("Fict:3", "R001")
    )
    assert _count(db) == 1
    # Badges written before the `_badge` snapshot existed carried only the connector extras.
    for ext, ref in (("Fict:1", "R001"), ("Fict:2", "R002"), ("Fict:3", "R001")):
        db.execute(
            "UPDATE job_sources SET raw_json = ? WHERE external_id = ?",
            (json.dumps({"ref_number": ref}), ext),
        )
    out = rs.resplit(db, cache_dir=None)
    assert out["views"] == {"inherited": 3}
    assert out["jobs_split"] == 1 and out["badges_moved"] == 1
    assert _job_of(db, "Fict:1") == _job_of(db, "Fict:3") != _job_of(db, "Fict:2")
    new = db.execute("SELECT * FROM jobs WHERE id = ?", (_job_of(db, "Fict:2"),)).fetchone()
    assert new["canonical_url"] is None and new["fingerprint"].endswith(":smartrecruiters:Fict:2")


def test_missing_evidence_keeps_merges(db, monkeypatch):
    """No snapshot, no text, no requisition ids: nothing proves two openings, so nothing moves. A cross-source copy
    with a vaguer place stays merged too even though its text is unknown here."""
    _merge_like_before_vetoes(
        db,
        monkeypatch,
        _raw("fict:1", "Fictional ML Engineer", "London, UK", BOILER + TEAM_A),
        _raw("fict:2", "Fictional ML Engineer", "London, UK", BOILER + TEAM_B),
        _raw("h1", "Fictional ML Engineer", "United Kingdom", BOILER + TEAM_A, "himalayas"),
    )
    assert _count(db) == 1
    db.execute("UPDATE job_sources SET raw_json = NULL WHERE source_id = 'greenhouse'")
    out = rs.resplit(db, cache_dir=None)
    assert out["jobs_split"] == 0 and out["jobs_checked"] == 1


def test_cli_dry_run_and_limit(db, monkeypatch, capsys):
    from joblens.cli import main

    _merge_like_before_vetoes(
        db,
        monkeypatch,
        _raw("fict:1", "Fictional Driver", "Norfolk, MA", BOILER),
        _raw("fict:2", "Fictional Driver", "Norfolk, VA", BOILER),
    )
    assert main(["resplit", "--dry-run", "--limit", "5"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["dry_run"] is True and out["jobs_split"] == 1
    assert _count(db) == 1
    assert main(["resplit"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["jobs_split"] == 1
    assert _count(db) == 2


def test_badge_set_changed_between_plan_and_write(db, monkeypatch):
    _merge_like_before_vetoes(
        db,
        monkeypatch,
        _raw("fict:1", "Fictional Driver", "Norfolk, MA", BOILER),
        _raw("fict:2", "Fictional Driver", "Norfolk, VA", BOILER),
    )
    real = rs._badges

    def racing(conn, ids):  # an ingest run adds a badge right after the plan was read
        out = real(conn, ids)
        conn.execute(
            "INSERT INTO job_sources(job_id, source_id, external_id) VALUES (?, 'greenhouse', 'fict:9')",
            (ids[0],),
        )
        return out

    monkeypatch.setattr(rs, "_badges", racing)
    out = rs.resplit(db, cache_dir=None)
    assert out["skipped_changed"] == 1 and out["jobs_split"] == 0 and _count(db) == 1


def _force_merge(conn, monkeypatch, *raws):
    """Upsert as if every same-title candidate matched (how the S4 false merges got in)."""
    with monkeypatch.context() as m:
        m.setattr(store, "merge_veto", lambda *a, **k: None)
        m.setattr(store, "_joins_badges", lambda *a, **k: True)  # nor the badge-view check (S4)
        m.setattr(store, "is_duplicate", lambda *a, **k: (True, "forced"))
        for r in raws:
            upsert_jobs(conn, [normalize(r)])


def test_requisition_conflict_splits_even_with_identical_text(db, monkeypatch):
    def gh(ext, req, loc="New York, New York"):
        return _raw(ext, "Fictional Wholesale Director", loc, BOILER + TEAM_A, extra={"requisition_id": req})

    _force_merge(db, monkeypatch, gh("fict:1", "1499"), gh("fict:2", "1500", "Remote"), gh("fict:3", "1499"))
    assert _count(db) == 1
    out = rs.resplit(db, cache_dir=None)
    assert out["jobs_split"] == 1 and out["badges_moved"] == 1
    assert "different requisition id" in out["reasons"]
    assert _job_of(db, "fict:1") == _job_of(db, "fict:3") != _job_of(db, "fict:2")
    assert rs.resplit(db, cache_dir=None, dry_run=True)["jobs_split"] == 0


def test_cross_source_requisition_conflict_splits(db, monkeypatch):
    _force_merge(
        db,
        monkeypatch,
        _raw("fict:1", "Fictional Therapist", "Remote, Missouri", BOILER, extra={"requisition_id": "569"}),
        _raw(
            "Fict:2",
            "Fictional Therapist",
            "Remote, Missouri",
            BOILER,
            "smartrecruiters",
            extra={"ref_number": "21"},
        ),
    )
    out = rs.resplit(db, cache_dir=None)
    assert out["jobs_split"] == 1 and _job_of(db, "fict:1") != _job_of(db, "Fict:2")


def test_country_conflict_splits(db, monkeypatch):
    ensure_source(db, "arbeitnow", "aggregator")
    ensure_source(db, "ashby", "ats")
    _force_merge(
        db,
        monkeypatch,
        _raw("fict-1", "Fictional Deployment Strategist", "London, UK", BOILER, "arbeitnow"),
        _raw("fict:2", "Fictional Deployment Strategist", "NYC, US or London, UK", BOILER, "ashby"),
    )
    assert _count(db) == 1
    out = rs.resplit(db, cache_dir=None)
    assert out["jobs_split"] == 1 and out["reasons"] == {"different location": 1}
    assert rs.resplit(db, cache_dir=None, dry_run=True)["jobs_split"] == 0


def test_same_or_missing_requisition_ids_stay_merged(db, monkeypatch):
    def gh(ext, extra):
        return _raw(ext, "Fictional Wholesale Director", "Chicago, IL", BOILER + TEAM_A, extra=extra)

    _merge_like_before_vetoes(
        db,
        monkeypatch,
        gh("fict:1", {"requisition_id": "R-7"}),
        gh("fict:2", {"requisition_id": "R-7"}),
        gh("fict:3", {}),
        gh("fict:4", {"requisition_id": "R-8"}),  # identical listing, own requisition (labelling rule 5)
    )
    assert _count(db) == 1
    assert rs.resplit(db, cache_dir=None)["jobs_split"] == 0
