"""Saved jobs + tracker: store functions, JSON routes, owner isolation, and delete-my-data coverage.

Synthetic, clearly fictional data only.
"""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from joblens.config import get_settings
from joblens.db import connect, migrate
from joblens.main import create_app
from joblens.profile import store as pstore
from joblens.profile.models import Preferences, Profile
from joblens.tracker import store as T
from joblens.tracker.store import STATUSES, Owner


def _add_job(conn, i: int, *, owner_user_id: int | None = None, closed: bool = False) -> int:
    if owner_user_id is not None:
        conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (?, ?)", (owner_user_id, "u@example.com"))
    conn.execute(
        "INSERT INTO jobs(id, fingerprint, title, company_name, location_raw, country_code, workplace, posted_at,"
        " apply_url, closed_at, owner_user_id) VALUES (?, ?, ?, ?, ?, 'US', 'remote', '2026-10-20T00:00:00Z', ?,"
        " ?, ?)",
        (
            i,
            f"fictional-{i}",
            f"Fictional Role {i}",
            f"Fictional Co {i}",
            "Remote, US",
            f"https://example.com/jobs/{i}",
            "2026-10-28T00:00:00Z" if closed else None,
            owner_user_id,
        ),
    )
    return i


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBLENS_DB_PATH", str(tmp_path / "tracker.db"))
    get_settings.cache_clear()
    conn = connect(get_settings().db_path)
    migrate(conn)
    for i in range(1, 6):
        _add_job(conn, i, closed=(i == 5))
    _add_job(conn, 9, owner_user_id=7)  # someone's private job
    yield conn
    conn.close()
    get_settings.cache_clear()


def _guest(conn) -> tuple[str, Owner]:
    token, sid = pstore.new_guest_session(conn)
    return token, Owner(session_id=sid, user_id=None)


def test_save_list_update_unsave(db):
    _, me = _guest(db)
    item = T.save_job(db, me, 1)
    assert item["job_id"] == 1 and item["status"] == "saved" and item["note"] is None
    assert item["title"] == "Fictional Role 1" and item["company_name"] == "Fictional Co 1"
    assert item["apply_url"] == "https://example.com/jobs/1" and item["closed"] is False
    assert {"location_raw", "country_code", "workplace", "posted_at", "closed_at", "updated_at"} <= set(item)

    T.save_job(db, me, 2, "applied", "FICTIONAL note: sent CV")
    time.sleep(0.01)
    T.save_job(db, me, 5)  # a closed job can be tracked
    items = T.list_saved(db, me)
    assert [i["job_id"] for i in items] == [5, 2, 1]  # newest updated first
    assert items[0]["closed"] is True

    time.sleep(0.01)
    upd = T.update_saved(db, me, 1, status="interview")
    assert upd["status"] == "interview"
    assert [i["job_id"] for i in T.list_saved(db, me)][0] == 1
    assert [i["job_id"] for i in T.list_saved(db, me, "applied")] == [2]

    # note: None leaves it, '' clears it
    assert T.update_saved(db, me, 2, status="offer")["note"] == "FICTIONAL note: sent CV"
    assert T.update_saved(db, me, 2, note="")["note"] is None
    assert T.update_saved(db, me, 2, note="  call back Monday ")["note"] == "call back Monday"

    # upsert: saving again sets the status, keeps the note unless given
    again = T.save_job(db, me, 2, "rejected")
    assert again["status"] == "rejected" and again["note"] == "call back Monday"
    assert len(T.list_saved(db, me)) == 3

    assert T.saved_status_map(db, me, [1, 2, 3, 4, 5]) == {1: "interview", 2: "rejected", 5: "saved"}
    assert T.saved_status_map(db, me, []) == {}
    assert T.saved_counts(db, me) == {"saved": 1, "applied": 0, "interview": 1, "offer": 0, "rejected": 1}

    assert T.unsave(db, me, 1) is True
    assert T.unsave(db, me, 1) is False
    assert 1 not in T.saved_status_map(db, me, [1])


def test_validation_and_missing(db):
    _, me = _guest(db)
    assert STATUSES == ("saved", "applied", "interview", "offer", "rejected")
    with pytest.raises(ValueError):
        T.save_job(db, me, 1, "ghosted")
    with pytest.raises(ValueError):
        T.save_job(db, me, 1, note="x" * (T.NOTE_MAX + 1))
    with pytest.raises(LookupError):
        T.save_job(db, me, 999)
    with pytest.raises(LookupError):  # someone else's private job
        T.save_job(db, me, 9)
    with pytest.raises(LookupError):  # not saved yet
        T.update_saved(db, me, 1, status="applied")
    T.save_job(db, me, 1)
    with pytest.raises(ValueError):
        T.update_saved(db, me, 1, status="ghosted")
    with pytest.raises(ValueError):
        T.list_saved(db, me, "ghosted")


def test_owners_are_isolated_and_user_rows_survive_sessions(db):
    _, a = _guest(db)
    _, b = _guest(db)
    T.save_job(db, a, 1, "applied")
    T.save_job(db, b, 1)
    assert T.saved_status_map(db, a, [1]) == {1: "applied"}
    assert T.saved_status_map(db, b, [1]) == {1: "saved"}
    assert T.unsave(db, b, 1) and T.saved_status_map(db, a, [1]) == {1: "applied"}

    # signed-in user 7: rows keyed by user id, visible from any of the user's sessions; own private job allowed
    sid1 = pstore.token_hash("fictional-user-session-1")
    db.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES (?, 7, '2099-01-01T00:00:00Z')", (sid1,))
    u1 = Owner(session_id=sid1, user_id=7)
    T.save_job(db, u1, 9, "interview")
    row = db.execute("SELECT session_id, user_id FROM saved_jobs WHERE job_id = 9").fetchone()
    assert tuple(row) == (None, 7)
    assert T.saved_status_map(db, Owner(session_id="another", user_id=7), [9]) == {9: "interview"}
    assert T.saved_status_map(db, a, [9]) == {}


def test_deleted_job_row_cascades_saved_rows(db):
    """Deleting a job row (retention) removes its saved rows through the FK cascade."""
    _, me = _guest(db)
    T.save_job(db, me, 4)
    db.execute("DELETE FROM jobs WHERE id = 4")
    assert T.list_saved(db, me) == []


# ------------------------------------------------------------------------------------------------- API


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBLENS_DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://joblens.club/")
    get_settings.cache_clear()
    with TestClient(create_app(get_settings()), base_url="https://testserver") as c:
        conn = c.app.state.db
        for i in range(1, 4):
            _add_job(conn, i)
        _add_job(conn, 9, owner_user_id=7)
        yield c
    get_settings.cache_clear()


def _login(client) -> str:
    token, _ = pstore.new_guest_session(client.app.state.db)
    client.cookies.set("jl_sid", token)
    return token


def test_api_requires_session(client):
    assert client.get("/api/saved").status_code == 401
    assert client.post("/api/saved", json={"job_id": 1}).status_code == 401
    assert client.patch("/api/saved/1", json={"status": "applied"}).status_code == 401
    assert client.delete("/api/saved/1").status_code == 401
    client.cookies.set("jl_sid", "not-a-real-token")
    assert client.get("/api/saved").status_code == 401


def test_api_expired_session_is_401(client):
    conn = client.app.state.db
    past = pstore.now_utc() - timedelta(hours=30)
    token, _ = pstore.new_guest_session(conn, now=past)
    client.cookies.set("jl_sid", token)
    assert client.get("/api/saved").status_code == 401


def test_api_flow(client):
    _login(client)
    r = client.post("/api/saved", json={"job_id": 1})
    assert r.status_code == 201 and r.json()["status"] == "saved" and r.json()["title"] == "Fictional Role 1"
    assert (
        client.post("/api/saved", json={"job_id": 2, "status": "applied", "note": "FICTIONAL"}).status_code
        == 201
    )
    assert client.post("/api/saved", json={"job_id": 2, "status": "ghosted"}).status_code == 422
    assert client.post("/api/saved", json={"job_id": 999}).status_code == 404
    assert client.post("/api/saved", json={"job_id": 9}).status_code == 404  # foreign private job

    body = client.get("/api/saved").json()
    assert {i["job_id"] for i in body["items"]} == {1, 2}
    assert body["counts"]["saved"] == 1 and body["counts"]["applied"] == 1
    assert [i["job_id"] for i in client.get("/api/saved", params={"status": "applied"}).json()["items"]] == [
        2
    ]
    assert client.get("/api/saved", params={"status": "nope"}).status_code == 422

    r = client.patch("/api/saved/1", json={"status": "interview", "note": "FICTIONAL: panel on Friday"})
    assert (
        r.status_code == 200
        and r.json()["status"] == "interview"
        and r.json()["note"].startswith("FICTIONAL")
    )
    assert client.patch("/api/saved/3", json={"status": "offer"}).status_code == 404
    assert client.patch("/api/saved/1", json={"status": "bogus"}).status_code == 422

    assert client.delete("/api/saved/1").json() == {"deleted": True, "job_id": 1}
    assert client.delete("/api/saved/1").status_code == 404
    assert [i["job_id"] for i in client.get("/api/saved").json()["items"]] == [2]
    assert client.get("/api/saved").headers["cache-control"] == "no-store"


def test_api_other_session_cannot_see_or_change(client):
    _login(client)
    client.post("/api/saved", json={"job_id": 1, "status": "applied"})
    _login(client)  # a second guest
    assert client.get("/api/saved").json()["items"] == []
    assert client.patch("/api/saved/1", json={"status": "rejected"}).status_code == 404
    assert client.delete("/api/saved/1").status_code == 404
    assert (
        client.app.state.db.execute("SELECT status FROM saved_jobs WHERE job_id = 1").fetchone()[0]
        == "applied"
    )


def test_delete_me_removes_saved_jobs(client):
    token = _login(client)
    conn = client.app.state.db
    sid = pstore.token_hash(token)
    pstore.insert_profile(
        conn, sid, "a" * 64, Profile(titles=["Fictional Tester"]), Preferences(), "disabled"
    )
    client.post("/api/saved", json={"job_id": 1})
    client.post("/api/saved", json={"job_id": 2, "status": "offer"})
    # another guest's saved job must survive
    other_token, other_sid = pstore.new_guest_session(conn)
    T.save_job(conn, Owner(other_sid, None), 3)

    r = client.delete("/api/me")
    assert r.status_code == 200 and r.json()["deleted"]["saved_jobs"] == 2
    assert conn.execute("SELECT COUNT(*) FROM saved_jobs WHERE session_id = ?", (sid,)).fetchone()[0] == 0
    assert (
        conn.execute("SELECT COUNT(*) FROM saved_jobs WHERE session_id = ?", (other_sid,)).fetchone()[0] == 1
    )
    client.cookies.set("jl_sid", token)  # the old cookie no longer maps to a session
    assert client.get("/api/saved").status_code == 401


def test_save_never_500s_while_another_request_unsaves(tmp_path):
    """Sweep 2026-11-05: save_job read its row back after its transaction, so an unsave from another request in
    between hit `assert item is not None` (a 500) in 328 of 3,000 concurrent save/unsave pairs."""
    import threading

    conn = connect(tmp_path / "s.db")
    migrate(conn)
    _add_job(conn, 1)
    _token, sid = pstore.new_guest_session(conn)
    owner = Owner(session_id=sid, user_id=None)
    errors: list[str] = []
    stop = threading.Event()

    def unsaver() -> None:
        while not stop.is_set():
            T.unsave(conn, owner, 1)

    t = threading.Thread(target=unsaver)
    t.start()
    try:
        for _ in range(3000):
            try:
                T.save_job(conn, owner, 1)
            except AssertionError:
                errors.append("assert")
    finally:
        stop.set()
        t.join()
    assert not errors, len(errors)


# ------------------------------------------------------------------------------------------------ DR-046


def test_stage_date_moves_only_when_the_stage_moves(db):
    _, me = _guest(db)
    first = T.save_job(db, me, 1)
    assert first["stage_since"]
    time.sleep(0.01)
    same = T.update_saved(db, me, 1, status="saved", note="FICTIONAL note")
    assert same["stage_since"] == first["stage_since"]  # a note or the same stage is not a move
    time.sleep(0.01)
    moved = T.update_saved(db, me, 1, status="applied")
    assert moved["stage_since"] > first["stage_since"]
    again = T.save_job(db, me, 1, "applied")
    assert again["stage_since"] == moved["stage_since"]


def test_rows_from_before_the_migration_read_their_updated_date(db):
    _, me = _guest(db)
    T.save_job(db, me, 1)
    db.execute("UPDATE saved_jobs SET stage_changed_at = NULL")
    item = T.list_saved(db, me)[0]
    assert item["stage_since"] == item["updated_at"]


def test_next_step_is_set_cleared_and_sorted_first(db):
    _, me = _guest(db)
    for i in (1, 2, 3):
        T.save_job(db, me, i)
        time.sleep(0.01)
    item = T.update_saved(db, me, 1, next_step_on="2026-12-20", next_step="  Follow up   with the recruiter ")
    assert item["next_step_on"] == "2026-12-20" and item["next_step"] == "Follow up with the recruiter"
    T.update_saved(db, me, 2, next_step_on="2026-12-15")
    assert [i["job_id"] for i in T.list_saved(db, me)] == [2, 1, 3]  # soonest next step first, then newest
    assert T.update_saved(db, me, 1, status="interview")["next_step"] == "Follow up with the recruiter"
    cleared = T.update_saved(db, me, 1, next_step_on="", next_step="")
    assert cleared["next_step_on"] is None and cleared["next_step"] is None
    with pytest.raises(ValueError):
        T.update_saved(db, me, 2, next_step_on="20-12-2026")
    with pytest.raises(ValueError):
        T.update_saved(db, me, 2, next_step="x" * (T.NEXT_STEP_MAX + 1))


def test_api_patches_the_next_step(client):
    _login(client)
    client.post("/api/saved", json={"job_id": 1, "status": "applied"})
    r = client.patch(
        "/api/saved/1", json={"next_step_on": "2026-12-18", "next_step": "FICTIONAL: send portfolio"}
    )
    assert r.status_code == 200 and r.json()["next_step_on"] == "2026-12-18"
    assert client.patch("/api/saved/1", json={"next_step_on": "tomorrow"}).status_code == 422


def test_board_and_list_show_the_stage_date_and_next_step(client):
    _login(client)
    client.post("/api/saved", json={"job_id": 1, "status": "applied"})
    r = client.post(
        "/tracker/1",
        data={
            "next_step": "FICTIONAL: call back",
            "next_step_on": "2026-12-18",
            "note": "",
            "next": "/applications",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    board = client.get("/applications").text
    assert "Applied just now" in board and "<b>Next:</b> FICTIONAL: call back" in board
    assert 'name="next_step_on" type="date" value="2026-12-18"' in board
    listing = client.get("/applications?view=list").text
    assert "Applied just now" in listing and "FICTIONAL: call back" in listing
    # HTMX on the board: the reply is the board, with the edited card's form left open
    r = client.patch(
        "/tracker/1",
        data={"next_step": "FICTIONAL: thank-you note", "next_step_on": ""},
        headers={"HX-Request": "true", "HX-Target": "board"},
    )
    assert "FICTIONAL: thank-you note" in r.text and '<details class="step-edit" open>' in r.text
    assert "Note and next step saved." in r.text
