"""Catalog mode: public jobs copied into the user database on first touch (DR-033). Offline: a fake backend."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from joblens import db
from joblens.catalog import local


class _Cur:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _Pg:
    def __init__(self, jobs: dict[int, dict[str, Any]]) -> None:
        self.jobs = jobs

    def execute(self, sql: str, params: tuple[Any, ...]) -> _Cur:
        if "canonical_url = %s" in sql:
            hits = [(j["id"],) for j in self.jobs.values() if j["canonical_url"] == params[0]]
            return _Cur(hits)
        ids = params[0]
        return _Cur(
            [(i, [{"id": "greenhouse"}], self.jobs[i]["canonical_url"]) for i in ids if i in self.jobs]
        )


class _Backend:
    def __init__(self, jobs: dict[int, dict[str, Any]]) -> None:
        self.pg = _Pg(jobs)
        self.jobs = jobs
        self.fetched: list[list[int]] = []

    def fetch_jobs(self, ids: list[int]) -> dict[int, dict[str, Any]]:
        self.fetched.append(list(ids))
        return {
            i: dict(self.jobs[i], description_text="Build data pipelines.") for i in ids if i in self.jobs
        }


JOB = {
    "id": 4242,
    "title": "Data Engineer",
    "company_name": "Fernbrook Labs",
    "location_raw": "Bengaluru, IN",
    "city": "Bengaluru",
    "country_code": "IN",
    "workplace": "hybrid",
    "apply_url": "https://careers.fernbrook.example/jobs/4242",
    "canonical_url": "https://careers.fernbrook.example/jobs/4242",
    "posted_at": datetime(2026, 12, 1, tzinfo=UTC),
    "first_seen_at": datetime(2026, 12, 1, tzinfo=UTC),
}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "users.db")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def backend(monkeypatch):
    b = _Backend({JOB["id"]: dict(JOB)})
    monkeypatch.setattr(local, "catalog_enabled", lambda: True)
    monkeypatch.setattr(local, "get_backend", lambda: b)
    return b


def test_missing_public_job_is_copied_once(conn, backend):
    assert local.ensure_jobs(conn, [4242, 9999]) == {4242}
    row = conn.execute(
        "SELECT title, fingerprint, description_text, owner_user_id, posted_at FROM jobs"
    ).fetchone()
    assert row["title"] == "Data Engineer" and row["fingerprint"] == "catalog:4242"
    assert row["description_text"] == "Build data pipelines." and row["owner_user_id"] is None
    assert row["posted_at"] == "2026-12-01T00:00:00Z"
    src = conn.execute("SELECT source_id, source_url FROM job_sources WHERE job_id = 4242").fetchone()
    assert src["source_id"] == "greenhouse" and src["source_url"] == JOB["canonical_url"]
    assert local.ensure_job(conn, 4242)
    assert backend.fetched == [[4242, 9999]]  # the second call found the local copy


def test_saved_job_references_the_copy(conn, backend):
    from joblens.tracker.store import Owner, save_job

    sid = "s_test"
    conn.execute("INSERT INTO sessions (id, expires_at) VALUES (?, '2099-01-01T00:00:00Z')", (sid,))
    save_job(conn, Owner(session_id=sid, user_id=None), 4242)
    assert conn.execute("SELECT job_id FROM saved_jobs").fetchone()[0] == 4242


def test_public_twin_by_url_and_private_ids(conn, backend):
    assert local.public_id_for_url(conn, JOB["canonical_url"]) == 4242
    assert local.public_id_for_url(conn, "https://nowhere.example/x") is None
    assert local.next_private_id(conn) == local.PRIVATE_ID_BASE
    conn.execute(
        "INSERT INTO jobs (id, fingerprint, title, company_name) VALUES (?, 'p1', 't', 'c')",
        (local.PRIVATE_ID_BASE,),
    )
    assert local.next_private_id(conn) == local.PRIVATE_ID_BASE + 1


def test_noop_without_catalog(conn, monkeypatch):
    monkeypatch.setattr(local, "catalog_enabled", lambda: False)
    assert local.ensure_jobs(conn, [1, 2]) == set()
    assert local.next_private_id(conn) is None
    assert local.public_id_for_url(conn, "https://x.example") is None
