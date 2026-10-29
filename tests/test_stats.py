"""`joblens stats` metrics, the `joblens sources` health table and the stats/expire/sources CLI. Fictional data."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from joblens import cli
from joblens.db import connect, migrate
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.stats import compute_stats, connect_ro, format_health, format_stats, source_health
from joblens.ingest.store import ensure_source, upsert_jobs

NOW = datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def raw(source: str, ext: str, title: str, loc: str, posted: datetime | None, **kw) -> RawJob:
    return RawJob(
        source_id=source,
        external_id=ext,
        title=title,
        company_name=kw.pop("company", "Fictional Stats Co"),
        location_raw=loc,
        description_html=kw.pop("desc", "Fictional description of a fictional job " * 10),
        source_url=kw.pop("url", f"https://example.test/{source}/{ext}"),
        posted_at=iso(posted) if posted else None,
        **kw,
    )


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "s.db"
    conn = connect(path)
    migrate(conn)
    ensure_source(conn, "greenhouse", "ats")
    ensure_source(conn, "himalayas", "aggregator", daily_cap=48)
    ensure_source(conn, "usajobs", "aggregator", daily_cap=200)
    jobs = [
        raw(
            "greenhouse",
            "b:1",
            "Fictional Engineer",
            "Berlin, Germany",
            NOW - timedelta(days=3),
            salary_raw="€50k-60k",
        ),
        raw("greenhouse", "b:2", "Fictional Designer", "London, UK", NOW - timedelta(days=40), desc=""),
        raw("greenhouse", "b:3", "Fictional Analyst", "Paris, France", NOW - timedelta(days=90)),
        raw("greenhouse", "b:4", "Fictional Writer", "Toronto, Canada", None),
    ]
    upsert_jobs(conn, [normalize(j) for j in jobs])
    # Same opening on a feed: same canonical URL -> merged, two badges.
    upsert_jobs(
        conn,
        [
            normalize(
                raw(
                    "himalayas",
                    "h1",
                    "Fictional Engineer",
                    "Berlin, Germany",
                    NOW - timedelta(days=3),
                    url="https://example.test/greenhouse/b:1",
                )
            )
        ],
    )
    conn.execute(
        "UPDATE sources SET last_success_at = ? WHERE id IN ('greenhouse', 'himalayas')", (iso(NOW),)
    )
    conn.execute(
        "INSERT INTO source_runs(source_id, target, started_at, finished_at, status) VALUES"
        " ('greenhouse', 'b', ?, ?, 'ok'), ('greenhouse', 'c', ?, ?, 'error'), ('himalayas', '', ?, ?, 'ok')",
        (iso(NOW),) * 6,
    )
    conn.execute(
        "INSERT INTO request_budget(source_id, day, used) VALUES ('himalayas', ?, 7)",
        (NOW.strftime("%Y-%m-%d"),),
    )
    conn.execute("UPDATE sources SET paused_until = '2099-01-01T00:00:00Z' WHERE id = 'usajobs'")
    conn.close()
    return path


def test_compute_stats(db):
    s = compute_stats(connect_ro(db))
    assert s["unique_open_jobs"] == 4
    assert s["visible_jobs_45d"] == 3  # the 90-day-old one is hidden; the undated one uses first_seen_at
    assert s["countries"] == 4 and s["top_countries"][0]["jobs"] == 1
    assert s["share_posted_30d_strict"] == 0.25  # only the 3-day-old one has a recent posted_at
    assert s["share_posted_30d_fallback"] == 0.5  # + the undated one (first seen now)
    assert s["share_with_posted_at"] == 0.75
    assert s["multi_source_jobs"] == 1
    assert s["salary_coverage"] == 0.25
    assert s["description_coverage"] == 0.75
    assert s["live_sources"] == 2 and set(s["live_source_ids"]) == {"greenhouse", "himalayas"}
    assert s["jobs_per_source"]["greenhouse"]["open_jobs"] == 4
    assert s["jobs_per_source"]["himalayas"] == {
        "open_jobs": 1,
        "share_posted_30d_strict": 1.0,
        "share_posted_30d_fallback": 1.0,
    }
    assert s["acceptance"]["live_sources>=8"] is False and s["acceptance"]["countries>=25"] is False
    text = format_stats(s)
    assert "[FAIL] unique_open_jobs>=20000" in text and "greenhouse" in text


def test_source_health(db):
    rows = {r["id"]: r for r in source_health(connect_ro(db))}
    gh, hi, us = rows["greenhouse"], rows["himalayas"], rows["usajobs"]
    assert (gh["open_jobs"], gh["runs_ok_24h"], gh["runs_err_24h"], gh["live"]) == (4, 1, 1, True)
    assert (hi["budget_used"], hi["daily_cap"], hi["live"]) == (7, 48, True)
    assert us["paused_until"].startswith("2099") and us["live"] is False and us["open_jobs"] == 0
    table = format_health(list(rows.values()))
    assert "7/48" in table and "2099-01-01" in table


@pytest.fixture
def db_env(db, monkeypatch):
    from joblens.config import get_settings

    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    get_settings.cache_clear()
    assert get_settings().db_path == db
    yield db
    get_settings.cache_clear()


def test_cli_stats_sources_expire(db_env, capsys):
    assert cli.main(["stats", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["unique_open_jobs"] == 4
    assert cli.main(["sources"]) == 0
    out = capsys.readouterr().out
    assert (
        "greenhouse" in out and "lever" in out and "never run" in out
    )  # every registered connector is listed
    assert cli.main(["expire", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
