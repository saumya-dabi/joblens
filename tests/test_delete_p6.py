"""Delete-my-data covers the P6 data (run 5 follow-up): jobs a user brought in (user_jobs links and private job rows),
paired browsers (pairing tokens and pending codes) and sync runs, for guests and for signed-in users; the confirm
page counts them and the result page reports what went. Fictional data only."""

from __future__ import annotations

from joblens.pairing.store import issue_code, redeem_code, revoke
from joblens.profile.store import p6_counts, session_data_counts
from joblens.userjobs.store import Owner, add_user_job
from tests.test_auth import (  # noqa: F401 - `fake` is a pytest fixture
    _guest_with_data,
    _raw,
    db,
    fake,
    make_client,
    make_env,
    sign_in,
)


def _pair(conn, owner: Owner, label: str) -> None:
    code, _ = issue_code(conn, owner)
    assert redeem_code(conn, code, label) is not None


def _owner_rows(conn, sid: str | None, uid: int | None) -> dict[str, int]:
    if uid is not None:
        q = {
            "user_jobs": ("SELECT COUNT(*) FROM user_jobs WHERE user_id = ?", uid),
            "jobs": ("SELECT COUNT(*) FROM jobs WHERE owner_user_id = ?", uid),
            "pairing": ("SELECT COUNT(*) FROM pairing_tokens WHERE user_id = ?", uid),
            "sync_runs": ("SELECT COUNT(*) FROM sync_runs WHERE user_id = ?", uid),
        }
    else:
        q = {
            "user_jobs": ("SELECT COUNT(*) FROM user_jobs WHERE session_id = ?", sid),
            "jobs": ("SELECT COUNT(*) FROM jobs WHERE owner_session_id = ?", sid),
            "pairing": ("SELECT COUNT(*) FROM pairing_tokens WHERE session_id = ?", sid),
            "sync_runs": ("SELECT COUNT(*) FROM sync_runs WHERE session_id = ?", sid),
        }
    return {k: conn.execute(sql, (arg,)).fetchone()[0] for k, (sql, arg) in q.items()}


def _bring_in(conn, owner: Owner) -> None:
    """On top of _guest_with_data's private pasted job: a public job linked by URL, two paired browsers (one
    revoked later), and a pending pairing code."""
    res = add_user_job(
        conn,
        owner,
        _raw(apply_url="https://example.org/pub/1", external_id="fictional-public-link"),
        via="extension",
        platform="linkedin",
    )
    assert res.public
    _pair(conn, owner, "Fictional laptop")
    _pair(conn, owner, "Fictional desktop")
    devices = conn.execute("SELECT rowid FROM pairing_tokens WHERE label = 'Fictional desktop'").fetchall()
    assert revoke(conn, owner, device_id=devices[0][0]) == 1
    issue_code(conn, owner)  # a pending code: not a paired browser, but deleted too


def test_guest_delete_counts_and_removes_p6_data(tmp_path, monkeypatch):
    make_env(monkeypatch, providers=(), secret=False)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, sid, ids = _guest_with_data(conn)
        owner = Owner(session_id=sid)
        _bring_in(conn, owner)
        assert p6_counts(conn, sid) == {
            "user_jobs": 2,
            "private_jobs": 1,
            "paired_browsers": 1,
            "sync_runs": 1,
        }
        counts = session_data_counts(conn, sid)
        assert counts["signed_in"] is False and counts["profiles"] == 1 and counts["saved"] == 1

        c.cookies.set("jl_sid", token, domain="testserver.local")
        confirm = c.get("/delete").text
        assert "Jobs you brought in (2)" in confirm and "1 private job only you can see" in confirm
        assert "Paired browsers (1)" in confirm and "guest session" in confirm

        done = c.post("/delete")
        assert done.status_code == 200 and "Your data is deleted" in done.text
        assert "Jobs you brought in (alerts, extension, pasted links)</dt><dd>2</dd>" in done.text
        assert "Paired browsers (extension access)</dt><dd>1</dd>" in done.text

        assert _owner_rows(conn, sid, None) == {"user_jobs": 0, "jobs": 0, "pairing": 0, "sync_runs": 0}
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["private"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["public"],)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = ?", (sid,)).fetchone()[0] == 0
        assert (
            conn.execute("SELECT COUNT(*) FROM jobs_fts WHERE jobs_fts MATCH 'Fictional'").fetchone()[0] >= 1
        )


def test_guest_delete_api_reports_p6_keys(tmp_path, monkeypatch):
    make_env(monkeypatch, providers=(), secret=False)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, sid, _ = _guest_with_data(conn)
        _bring_in(conn, Owner(session_id=sid))
        c.cookies.set("jl_sid", token, domain="testserver.local")
        deleted = c.delete("/api/me").json()["deleted"]
        assert deleted["user_jobs"] == 2 and deleted["private_jobs"] == 1
        assert deleted["paired_browsers"] == 1 and deleted["sync_runs"] == 1 and deleted["sessions"] == 1
        assert conn.execute("SELECT COUNT(*) FROM pairing_tokens").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM user_jobs").fetchone()[0] == 0
        # no session at all: zeros for every key, including the P6 ones
        c.cookies.clear()
        empty = c.delete("/api/me").json()["deleted"]
        assert empty["user_jobs"] == 0 and empty["paired_browsers"] == 0 and empty["private_jobs"] == 0


def test_signed_in_delete_counts_and_removes_p6_data(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, guest_sid, ids = _guest_with_data(conn)
        _bring_in(conn, Owner(session_id=guest_sid))  # moved to the user on sign-in
        c.cookies.set("jl_sid", token, domain="testserver.local")
        assert sign_in(c, "google").status_code == 303
        uid = conn.execute("SELECT user_id FROM identities WHERE provider = 'google'").fetchone()[0]
        _pair(
            conn, Owner(user_id=uid), "Fictional tablet"
        )  # paired while signed in (drops the moved pending code)
        assert _owner_rows(conn, None, uid) == {"user_jobs": 2, "jobs": 1, "pairing": 3, "sync_runs": 1}

        confirm = c.get("/delete").text
        assert "your JobLens account" in confirm
        assert "Jobs you brought in (2)" in confirm and "Paired browsers (2)" in confirm
        assert "Saved and tracked jobs (1)" in confirm and "profile (1)" in confirm

        done = c.post("/delete")
        assert done.status_code == 200 and "Your data is deleted" in done.text
        assert "Your JobLens account</dt><dd>1</dd>" in done.text
        assert "Jobs you brought in (alerts, extension, pasted links)</dt><dd>2</dd>" in done.text
        assert "Paired browsers (extension access)</dt><dd>2</dd>" in done.text
        assert _owner_rows(conn, None, uid) == {"user_jobs": 0, "jobs": 0, "pairing": 0, "sync_runs": 0}
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (uid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["private"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["public"],)).fetchone()[0] == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM users WHERE id = 0").fetchone()[0] == 1
        )  # the guest sentinel
