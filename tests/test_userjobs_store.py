"""P6 shared store: private jobs, links to public jobs, ownership and purge cascade (synthetic data only)."""

from __future__ import annotations

from joblens.db import connect, migrate
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.profile.store import new_guest_session
from joblens.userjobs.store import Owner, add_user_job, can_view_job, list_user_jobs


def _db(tmp_path):
    conn = connect(tmp_path / "t.db")
    migrate(conn)
    return conn


def _raw(**kw) -> RawJob:
    base = dict(
        source_id="x",
        external_id="",
        title="Product Manager",
        company_name="Fictional Widgets Ltd",
        location_raw="Bengaluru, India",
        apply_url="https://example.org/jobs/123?utm_source=alert",
        description_html="<p>Own the roadmap.</p>",
    )
    base.update(kw)
    return RawJob(**base)


def test_guest_private_job_is_hidden_from_public_and_purged(tmp_path):
    conn = _db(tmp_path)
    _, sid = new_guest_session(conn)
    owner = Owner(session_id=sid)
    r = add_user_job(conn, owner, _raw(), via="paste", platform="web")
    assert r.created and not r.public and r.new_link
    row = conn.execute(
        "SELECT owner_user_id, owner_session_id FROM jobs WHERE id = ?", (r.job_id,)
    ).fetchone()
    assert tuple(row) == (0, sid)
    # public filters exclude it
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE owner_user_id IS NULL").fetchone()[0] == 0
    # idempotent
    r2 = add_user_job(conn, owner, _raw(), via="paste", platform="web")
    assert r2.job_id == r.job_id and not r2.created and not r2.new_link
    assert [j["job_id"] for j in list_user_jobs(conn, owner)] == [r.job_id]
    # visibility
    assert can_view_job(conn, r.job_id, sid, None)
    assert not can_view_job(conn, r.job_id, "other", None)
    assert not can_view_job(conn, r.job_id, None, 5)
    # purge cascade
    conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (r.job_id,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM user_jobs").fetchone()[0] == 0


def test_links_to_open_public_job_by_canonical_url(tmp_path):
    conn = _db(tmp_path)
    ensure_source(conn, "greenhouse", "ats")
    pub = normalize(_raw(source_id="greenhouse", external_id="gh1", apply_url="https://example.org/jobs/123"))
    upsert_jobs(conn, [pub])
    pub_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
    _, sid = new_guest_session(conn)
    r = add_user_job(conn, Owner(session_id=sid), _raw(), via="gmail", platform="linkedin")
    assert r.public and not r.created and r.job_id == pub_id
    assert can_view_job(conn, pub_id, None, None)


def test_user_owner_private_row(tmp_path):
    conn = _db(tmp_path)
    uid = conn.execute("INSERT INTO users(email) VALUES ('fictional@example.org')").lastrowid
    r = add_user_job(conn, Owner(user_id=uid), _raw(apply_url=None), via="extension", platform="naukri")
    row = conn.execute(
        "SELECT owner_user_id, owner_session_id FROM jobs WHERE id = ?", (r.job_id,)
    ).fetchone()
    assert tuple(row) == (uid, None)
    assert can_view_job(conn, r.job_id, None, uid) and not can_view_job(conn, r.job_id, None, uid + 1)
    conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (r.job_id,)).fetchone()[0] == 0


def test_guest_can_save_own_private_job_only(tmp_path):
    import pytest

    from joblens.tracker import store as tracker

    conn = _db(tmp_path)
    _, sid = new_guest_session(conn)
    _, other = new_guest_session(conn)
    r = add_user_job(conn, Owner(session_id=sid), _raw(), via="paste", platform="web")
    tracker.save_job(conn, tracker.Owner(session_id=sid, user_id=None), r.job_id)
    with pytest.raises(LookupError):
        tracker.save_job(conn, tracker.Owner(session_id=other, user_id=None), r.job_id)
