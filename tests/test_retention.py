"""Retention (joblens/ingest/retention.py): long-closed jobs go, saved and private ones stay. Fictional data only."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from joblens.config import get_settings
from joblens.db import connect, migrate
from joblens.ingest import retention
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "retention.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(path))
    get_settings.cache_clear()
    conn = connect(path)
    migrate(conn)
    ensure_source(conn, "greenhouse", "ats")
    yield conn
    conn.close()
    get_settings.cache_clear()


def _job(conn, ext: str, word: str, closed_days: float | None = None, **extra) -> int:
    raw = RawJob(
        source_id="greenhouse",
        external_id=f"fict:{ext}",
        title=f"Fictional {word} Engineer",
        company_name="Fictional Corp",
        location_raw="London, UK",
        description_html=f"Fictional posting about {word} " * 20,
        source_url=f"https://boards.example.test/{ext}",
        extra=extra,
    )
    upsert_jobs(conn, [normalize(raw)], seen_at=iso(60))
    job_id = conn.execute(
        "SELECT job_id FROM job_sources WHERE external_id = ?", (f"fict:{ext}",)
    ).fetchone()[0]
    if closed_days is not None:
        conn.execute("UPDATE jobs SET closed_at = ? WHERE id = ?", (iso(closed_days), job_id))
        conn.execute("UPDATE job_sources SET gone_at = ? WHERE job_id = ?", (iso(closed_days), job_id))
    return job_id


def _fts(conn, word: str) -> list[int]:
    return [r[0] for r in conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ?", (word,))]


def _ids(conn) -> set[int]:
    return {r[0] for r in conn.execute("SELECT id FROM jobs")}


def test_deletes_long_closed_jobs_but_keeps_saved_private_and_recent(db):
    old = _job(db, "1", "zephyr", closed_days=40)
    recent = _job(db, "2", "quasar", closed_days=10)
    open_ = _job(db, "3", "nebula")
    saved = _job(db, "4", "pulsar", closed_days=90)
    private = _job(db, "5", "comet", closed_days=90)
    db.execute("INSERT INTO users(id, email) VALUES (1, 'fictional@example.test')")
    db.execute("UPDATE jobs SET owner_user_id = 1 WHERE id = ?", (private,))
    db.execute("INSERT INTO saved_jobs(user_id, job_id, status) VALUES (1, ?, 'applied')", (saved,))
    db.execute(
        "INSERT INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES ('x', ?, 'score', '{}')",
        (old,),
    )
    assert _fts(db, "zephyr") == [old]

    dry = retention.retain(db, dry_run=True, now=NOW)
    assert dry["jobs_deleted"] == 1 and dry["kept_saved"] == 1 and dry["job_text_bytes"] > 0
    assert old in _ids(db)

    out = retention.retain(db, now=NOW)
    assert out["jobs_deleted"] == 1
    assert _ids(db) == {recent, open_, saved, private}
    assert _fts(db, "zephyr") == []  # FTS row removed by the jobs_ad trigger
    assert db.execute("SELECT COUNT(*) FROM job_sources WHERE job_id = ?", (old,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM match_cache").fetchone()[0] == 0
    row = db.execute("SELECT job_id, status FROM saved_jobs").fetchone()
    assert tuple(row) == (saved, "applied")  # the saved job still resolves
    assert _fts(db, "pulsar") == [saved]
    assert retention.retain(db, now=NOW)["jobs_deleted"] == 0  # idempotent


def test_gone_badges_keep_only_requisition_ids_and_snapshot(db):
    job = _job(db, "1", "zephyr", requisition_id="REQ-1", noise="x" * 500)
    db.execute("UPDATE job_sources SET gone_at = ? WHERE job_id = ?", (iso(8), job))
    fresh = _job(db, "2", "quasar", requisition_id="REQ-2", noise="y" * 500)
    db.execute("UPDATE job_sources SET gone_at = ? WHERE job_id = ?", (iso(2), fresh))

    out = retention.retain(db, now=NOW)
    assert out["badges_trimmed"] == 1 and out["raw_bytes_saved"] > 500
    raw = json.loads(
        db.execute("SELECT raw_json FROM job_sources WHERE external_id = 'fict:1'").fetchone()[0]
    )
    assert set(raw) == {"requisition_id", "_badge"} and raw["requisition_id"] == "REQ-1"
    raw2 = json.loads(
        db.execute("SELECT raw_json FROM job_sources WHERE external_id = 'fict:2'").fetchone()[0]
    )
    assert "noise" in raw2  # gone only 2 days: untouched
    assert retention.retain(db, now=NOW)["badges_trimmed"] == 0


def test_trim_raw():
    assert retention.trim_raw(None) is None
    assert retention.trim_raw("not json") is None
    assert retention.trim_raw(json.dumps({"tags": ["a"]})) is None
    assert json.loads(retention.trim_raw(json.dumps({"ref_number": "R1", "tags": ["a"]}))) == {
        "ref_number": "R1"
    }


def test_prunes_health_and_cache_tables(db):
    for days, status in ((40, "ok"), (40, "running"), (5, "ok")):
        db.execute(
            "INSERT INTO source_runs(source_id, started_at, status) VALUES ('greenhouse', ?, ?)",
            (iso(days), status),
        )
    db.execute("INSERT INTO fanout_cache VALUES ('himalayas', 'old', ?, '[1]')", (iso(8),))
    db.execute("INSERT INTO fanout_cache VALUES ('himalayas', 'new', ?, '[1]')", (iso(0.1),))
    db.execute("INSERT INTO request_budget VALUES ('jobicy', ?, 3)", (iso(40)[:10],))
    db.execute("INSERT INTO request_budget VALUES ('jobicy', ?, 3)", (iso(1)[:10],))
    dry = retention.retain(db, dry_run=True, now=NOW)
    assert (dry["source_runs_deleted"], dry["fanout_cache_deleted"], dry["request_budget_deleted"]) == (
        1,
        1,
        1,
    )
    out = retention.retain(db, now=NOW, batch=1)  # several small transactions
    assert (out["source_runs_deleted"], out["fanout_cache_deleted"], out["request_budget_deleted"]) == (
        1,
        1,
        1,
    )
    assert db.execute("SELECT COUNT(*) FROM source_runs").fetchone()[0] == 2  # the running row stays
    assert [r[0] for r in db.execute("SELECT query_key FROM fanout_cache")] == ["new"]
    assert out["vacuum_would_reclaim_bytes"] == out["after"]["freelist_bytes"]


def test_cli_retain_dry_run(db, capsys):
    from joblens.cli import main

    _job(db, "1", "zephyr", closed_days=400)
    assert main(["retain", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["dry_run"] is True and out["jobs_deleted"] == 1
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    assert main(["retain", "--checkpoint"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["jobs_deleted"] == 1 and out["checkpoint"]["busy"] == 0


def test_feeds_group_run_ends_with_retention(db, monkeypatch, capsys):
    from joblens.cli import main
    from joblens.ingest import run

    _job(db, "1", "zephyr", closed_days=400)
    monkeypatch.setattr(run, "run_source", lambda conn, sid, **kw: {"source": sid, "stub": True})
    assert main(["ingest-group", "feeds"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.strip().splitlines()]
    assert "expire" in lines[-2] and lines[-1]["retain"]["jobs_deleted"] == 1
    assert main(["ingest-group", "ats"]) == 0  # other groups don't run it
    assert not any("retain" in json.loads(x) for x in capsys.readouterr().out.strip().splitlines())
