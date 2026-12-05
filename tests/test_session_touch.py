"""Plan A, task A3: sliding 30-day signed-in sessions and last seen.

`auth.store.touch(conn, session_id, now)` renews a signed-in session that has less than 15 days left to 30 days,
writes `users.last_seen_at` at most once an hour per user, and, when the previous `last_seen_at` is more than 6 hours
old, first moves it to `prev_seen_at` (a new visit; `prev_seen` serves it to "new since your last visit"). Guests are
never written. A middleware touches the request's jl_sid session after the handler: at most once a minute per session
(an in-process throttle keyed by sessions.id), in a worker thread, on a short-lived connection with a short busy
timeout, so a write lock held elsewhere (ingest) skips the touch and never the request. A renewed session gets the
same token back in a cookie with a 30-day Max-Age.

The store tests drive touch() with explicit times; the API tests use one TestClient as every device (swapping the
jl_sid cookie) with faked providers (tests.test_auth). All people, resumes and accounts are fictional.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from starlette.responses import Response

from joblens import main as app_main
from joblens.auth import security, store
from joblens.auth.api import renew_session_cookie
from joblens.auth.providers import Identity
from joblens.db import connect, migrate
from joblens.profile.store import new_guest_session, session_for_token, token_hash, ts
from tests.test_auth import db, fake, make_client, make_env  # noqa: F401 (fixture)
from tests.test_multi_device import device_sign_in, feed_ok, make_report, upload, use

SQLITE_ONLY = pytest.mark.skipif(
    os.environ.get("JOBLENS_DB_DRIVER", "").lower() == "libsql",
    reason="SQLite file pragmas (WAL, busy_timeout)",
)

# sign-in time in the store tests; the session expires 2026-10-31 09:00
T0 = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
ASHA = Identity(
    provider="google",
    subject="g-a3-100",
    email="asha.fictional@example.org",
    email_verified=True,
    name="Asha Test",
)


class FakeClock:
    """A monotonic clock (seconds) the test moves by hand, for the middleware's touch throttle."""

    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "touch.db")
    migrate(c)
    yield c
    c.close()


def signed_in(conn: sqlite3.Connection, now: datetime = T0) -> tuple[int, str, str]:
    """ASHA signs in at `now` (a new session of the same user each time): (user id, cookie token, session id)."""
    uid, token, _ = store.sign_in(conn, ASHA, None, now=now)
    return uid, token, token_hash(token)


def expires_at(conn: sqlite3.Connection, sid: str) -> str | None:
    row = conn.execute("SELECT expires_at FROM sessions WHERE id = ?", (sid,)).fetchone()
    return row[0] if row else None


def seen(conn: sqlite3.Connection, uid: int) -> tuple[str | None, str | None]:
    """(users.last_seen_at, users.prev_seen_at)."""
    row = conn.execute("SELECT last_seen_at, prev_seen_at FROM users WHERE id = ?", (uid,)).fetchone()
    return row[0], row[1]


def session_cookies(response) -> list[str]:
    """The response's Set-Cookie headers for jl_sid."""
    return [v for v in response.headers.get_list("set-cookie") if v.startswith("jl_sid=")]


def expire_soon(conn: sqlite3.Connection, sid: str, days: int = 10) -> str:
    """Leave the session `days` days to live (under 15: due for renewal). Returns the new expires_at."""
    soon = ts(datetime.now(UTC) + timedelta(days=days))
    conn.execute("UPDATE sessions SET expires_at = ? WHERE id = ?", (soon, sid))
    return soon


# ------------------------------------------------------------------------------------------------ touch()


def test_session_renewed_when_under_15_days(conn):
    """Breaks if renewal never happens (a session dies 30 days after sign-in however active the user is), happens at
    15 days left or more, or extends from the old expiry instead of from now."""
    uid, token, sid = signed_in(conn)
    exactly_15_left = datetime(2026, 10, 16, 9, 0, tzinfo=UTC)
    assert store.touch(conn, sid, exactly_15_left).renewed is False
    assert expires_at(conn, sid) == "2026-10-31T09:00:00Z"
    under_15_left = datetime(2026, 10, 16, 9, 0, 1, tzinfo=UTC)
    assert store.touch(conn, sid, under_15_left) == store.Touch(user_id=uid, renewed=True, new_visit=False)
    assert expires_at(conn, sid) == "2026-11-15T09:00:01Z"  # now + 30 days
    # the cookie keeps working past the original expiry
    assert session_for_token(conn, token, datetime(2026, 11, 1, tzinfo=UTC)) == sid


def test_session_not_renewed_when_fresh(conn):
    """Breaks if every touch extends the session (a write per touch instead of one every ~15 days)."""
    uid, _, sid = signed_in(conn)
    for now, new_visit in (
        (T0, False),  # 30 days left; the first visit
        (datetime(2026, 10, 2, 9, 0, tzinfo=UTC), True),  # 29 days left; back after a day
        (datetime(2026, 10, 16, 8, 59, 59, tzinfo=UTC), True),  # 15 days and 1 second left
    ):
        assert store.touch(conn, sid, now) == store.Touch(user_id=uid, renewed=False, new_visit=new_visit)
    assert expires_at(conn, sid) == "2026-10-31T09:00:00Z"


def test_touch_never_revives_an_expired_session(conn):
    """Breaks if touch() renews a session that has already expired (an old stolen cookie would come back to life)."""
    uid, token, sid = signed_in(conn)
    for now in (datetime(2026, 10, 31, 9, 0, tzinfo=UTC), datetime(2026, 11, 9, tzinfo=UTC)):
        assert store.touch(conn, sid, now) == store.Touch(user_id=None, renewed=False, new_visit=False)
    assert expires_at(conn, sid) == "2026-10-31T09:00:00Z"
    assert seen(conn, uid) == (None, None)
    assert session_for_token(conn, token, datetime(2026, 11, 9, tzinfo=UTC)) is None


def test_guest_session_never_written(conn):
    """Guests keep their fixed 24 h (DR-008) and cost one read: breaks if a guest session is renewed (24 h is always
    under 15 days) or touch() opens a write for it."""
    _, sid = new_guest_session(conn, now=T0)
    statements: list[str] = []
    changes = conn.total_changes
    conn.set_trace_callback(statements.append)
    try:
        for now in (T0, datetime(2026, 10, 2, 8, 0, tzinfo=UTC)):  # 24 h and 1 h left
            assert store.touch(conn, sid, now) == store.Touch(user_id=None, renewed=False, new_visit=False)
    finally:
        conn.set_trace_callback(None)
    assert conn.total_changes == changes
    assert statements and all(s.lstrip().upper().startswith("SELECT") for s in statements), statements
    assert expires_at(conn, sid) == "2026-10-02T09:00:00Z"


def test_last_seen_throttled_to_hourly(conn):
    """Breaks if last_seen_at is written on every touch, or per session instead of per user (each device would
    write it), or never again after the first write."""
    uid, _, sid_a = signed_in(conn)
    store.touch(conn, sid_a, T0)
    assert seen(conn, uid) == ("2026-10-01T09:00:00Z", None)
    # the same user on a second device
    _, _, sid_b = signed_in(conn, datetime(2026, 10, 1, 9, 10, tzinfo=UTC))
    changes = conn.total_changes
    store.touch(conn, sid_b, datetime(2026, 10, 1, 9, 30, tzinfo=UTC))
    store.touch(conn, sid_a, datetime(2026, 10, 1, 9, 59, 59, tzinfo=UTC))
    assert conn.total_changes == changes  # nothing written within the hour
    assert seen(conn, uid) == ("2026-10-01T09:00:00Z", None)
    store.touch(conn, sid_b, datetime(2026, 10, 1, 10, 0, tzinfo=UTC))
    assert seen(conn, uid) == ("2026-10-01T10:00:00Z", None)


def test_prev_seen_moves_after_6h_gap(conn):
    """Breaks if prev_seen_at moves on every hourly write (it would always be about an hour ago, so "new since your
    last visit" would show almost nothing), never moves, or moves at a gap of exactly 6 hours."""
    uid, _, sid = signed_in(conn)
    assert store.touch(conn, sid, T0).new_visit is False  # the first visit: nothing to move yet
    assert store.prev_seen(conn, uid) is None
    for now in (
        datetime(2026, 10, 1, 12, 0, tzinfo=UTC),  # 3 h later: the same visit
        datetime(2026, 10, 1, 18, 0, tzinfo=UTC),  # exactly 6 h later: still the same visit
    ):
        assert store.touch(conn, sid, now).new_visit is False
    assert seen(conn, uid) == ("2026-10-01T18:00:00Z", None)
    back = datetime(2026, 10, 2, 0, 0, 1, tzinfo=UTC)  # 6 h and 1 s later: a new visit
    assert store.touch(conn, sid, back) == store.Touch(user_id=uid, renewed=False, new_visit=True)
    assert seen(conn, uid) == ("2026-10-02T00:00:01Z", "2026-10-01T18:00:00Z")
    assert store.prev_seen(conn, uid) == "2026-10-01T18:00:00Z"
    later_that_visit = datetime(2026, 10, 2, 2, 0, 1, tzinfo=UTC)
    assert store.touch(conn, sid, later_that_visit).new_visit is False
    assert seen(conn, uid) == ("2026-10-02T02:00:01Z", "2026-10-01T18:00:00Z")
    assert store.prev_seen(conn, uid + 1) is None  # no such user


# ------------------------------------------------------------------------------------------------ throttle


def test_touch_throttle_is_bounded():
    """R8: many sessions (guests, junk cookies) can't grow the throttle without limit. Breaks if nothing is ever
    evicted, the newest entries are evicted instead of the oldest, or entries older than the window are kept."""
    clock = FakeClock()
    throttle = store.TouchThrottle(clock=clock, max_entries=100)
    for i in range(1_000):
        assert throttle.due(f"sid-{i}") is True
        clock.t += 0.01
    assert len(throttle) == 100
    assert throttle.due("sid-900") is False  # the newest 100 are kept
    assert throttle.due("sid-899") is True  # older ones were evicted: one extra read, nothing worse
    clock.t += 61
    assert throttle.due("sid-new") is True
    assert len(throttle) == 1  # everything else was over a minute old


def test_touch_throttle_is_thread_safe():
    """R8: request threads share one throttle. Breaks if two threads can both win the same session's slot, or
    concurrent inserts and evictions corrupt it (an error, or more entries than the cap)."""
    throttle = store.TouchThrottle(max_entries=50)
    barrier = threading.Barrier(8)
    wins: list[bool] = []
    errors: list[BaseException] = []

    def hit(n: int) -> None:
        try:
            barrier.wait()
            wins.append(throttle.due("one-session"))
            barrier.wait()  # every thread has tried before any of them floods the throttle
            for i in range(3_000):
                throttle.due(f"t{n}-{i}")
        except BaseException as exc:  # reported below
            errors.append(exc)

    threads = [threading.Thread(target=hit, args=(n,)) for n in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    assert wins.count(True) == 1 and len(wins) == 8
    assert len(throttle) <= 50


def test_touch_throttled_per_session_for_60s(tmp_path, monkeypatch, fake):  # noqa: F811
    """R8: the middleware touches a session at most once a minute, keyed by sessions.id (the token's hash), guests
    included (one read a minute, never a write). Breaks if every request touches, guests skip the throttle, or a
    session is never touched again after its first minute."""
    make_env(monkeypatch)
    touched: list[str] = []
    real_touch = store.touch

    def counting_touch(conn, session_id, now=None):
        touched.append(session_id)
        return real_touch(conn, session_id, now)

    monkeypatch.setattr(store, "touch", counting_touch)
    with make_client(tmp_path) as c:
        conn = db(c)
        clock = FakeClock()
        c.app.state.touch_throttle = store.TouchThrottle(clock=clock)
        token = device_sign_in(c, None)
        sid = token_hash(token)
        guest_token, guest_sid = new_guest_session(conn)
        guest_expiry = expires_at(conn, guest_sid)
        for tok in (token, guest_token, token, guest_token):
            use(c, tok)
            r = c.get("/api/auth/providers")
            assert r.status_code == 200 and session_cookies(r) == []
        assert touched == [sid, guest_sid]
        assert expires_at(conn, guest_sid) == guest_expiry
        soon = expire_soon(conn, sid)
        clock.t += 59  # within the minute: not touched, so not renewed yet
        use(c, token)
        r = c.get("/api/auth/providers")
        assert touched == [sid, guest_sid] and session_cookies(r) == [] and expires_at(conn, sid) == soon
        clock.t += 1  # a minute after the first touch
        r = c.get("/api/auth/providers")
        assert touched == [sid, guest_sid, sid] and len(session_cookies(r)) == 1
        assert expires_at(conn, sid) > ts(datetime.now(UTC) + timedelta(days=29))
        assert c.app.state.touch_throttle.due(sid) is False  # marked under the hash


# ------------------------------------------------------------------------------------------------ middleware


def test_cookie_reset_on_renewal(tmp_path, monkeypatch, fake):  # noqa: F811
    """R9: a renewed session keeps its token; only the cookie's Max-Age starts again (30 days), so the browser keeps
    the cookie as long as the server keeps the session. Breaks if the cookie isn't re-set (the browser drops it 30
    days after sign-in), is re-set without renewal, or renewal mints a new token or session row."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        fresh = device_sign_in(c, None)
        r = c.get("/api/auth/providers")  # 30 days left: nothing to renew
        assert r.status_code == 200 and session_cookies(r) == []
        token = device_sign_in(c, None)  # a second device, due for renewal before its first request
        sid = token_hash(token)
        expire_soon(conn, sid)
        n_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        r = c.get("/api/auth/providers")
        assert r.status_code == 200 and r.json()["user"] is not None
        [cookie] = session_cookies(r)
        assert cookie.startswith(f"jl_sid={token};")
        assert "Max-Age=2592000" in cookie
        assert "HttpOnly" in cookie and "Secure" in cookie and "Path=/" in cookie
        assert "samesite=lax" in cookie.lower()
        assert expires_at(conn, sid) > ts(datetime.now(UTC) + timedelta(days=29))
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == n_sessions
        assert c.cookies.get("jl_sid") == token and fresh != token


def test_sign_out_cookie_wins_over_renewal(tmp_path, monkeypatch, fake):  # noqa: F811
    """A response that sets or clears jl_sid itself keeps its own cookie. Breaks if the touch re-sets the cookie of a
    session the request just ended (the browser would keep a dead token instead of clearing it)."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token = device_sign_in(c, None)
        expire_soon(conn, token_hash(token))
        r = c.post("/auth/logout", headers={"accept": "application/json"})
        assert r.json() == {"signed_out": True}
        [cookie] = session_cookies(r)
        assert "Max-Age=0" in cookie
        assert expires_at(conn, token_hash(token)) is None


def test_renewal_keeps_a_cookie_the_response_set():
    """R9 guard: a response that sets or clears jl_sid itself (sign-in, sign-out, a new guest session) keeps its own
    cookie; any other response gets the renewed one. Breaks if renewal overrides the handler's cookie (two jl_sid
    Set-Cookie headers, the browser keeps the last) or skips a response that only sets another cookie."""
    cleared = Response()
    cleared.delete_cookie("jl_sid", path="/", secure=True, httponly=True, samesite="lax")
    renew_session_cookie(cleared.headers, "renewed-token")
    [cookie] = [v for v in cleared.headers.getlist("set-cookie") if v.startswith("jl_sid=")]
    assert "Max-Age=0" in cookie and "renewed-token" not in cookie
    other = Response()
    other.set_cookie("jl_oauth", "state", path="/auth")
    renew_session_cookie(other.headers, "renewed-token")
    [cookie] = [v for v in other.headers.getlist("set-cookie") if v.startswith("jl_sid=")]
    assert cookie.startswith("jl_sid=renewed-token;") and "Max-Age=2592000" in cookie


@pytest.mark.parametrize("path", ["/static/app.css?v=1", "/favicon.ico", "/manifest.webmanifest"])
def test_renewal_never_rides_a_cacheable_response(tmp_path, monkeypatch, fake, path):  # noqa: F811
    """Review A3-I1: a response a shared cache may store (`Cache-Control: public`, static files and icons) never
    carries the renewed session cookie, and it spends neither the throttle slot nor the DB renewal: the next dynamic
    response renews. Breaks if renewal rides an asset (a shared cache would replay the 30-day bearer cookie to every
    later visitor of that URL), or the skipped touch still renews or uses up the minute."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token = device_sign_in(c, None)
        sid = token_hash(token)
        soon = expire_soon(conn, sid)
        r = c.get(path)
        assert r.status_code == 200 and "public" in r.headers["cache-control"]
        assert session_cookies(r) == []
        assert expires_at(conn, sid) == soon
        r = c.get("/api/auth/providers")  # within the same minute: the asset did not use the throttle slot
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        [cookie] = session_cookies(r)
        assert cookie.startswith(f"jl_sid={token};") and "Max-Age=2592000" in cookie
        assert expires_at(conn, sid) > ts(datetime.now(UTC) + timedelta(days=29))


@pytest.mark.parametrize(
    "cache_control,allowed",
    [
        (None, True),  # a dynamic response: the app's middleware adds no-store after SessionTouch
        ("no-store", True),
        ("private", True),
        ("private, max-age=60", True),
        ("No-Store, max-age=0", True),
        ("public, max-age=31536000, immutable", False),
        ("public, max-age=86400", False),
        ("max-age=60", False),
        ("s-maxage=60", False),
        ("no-cache", False),
        ('private="set-cookie", max-age=60', False),  # qualified private: the rest may still be shared
        ("", False),
    ],
)
def test_touch_allowed_only_on_private_responses(cache_control, allowed):
    """Ruling RA3-I1, the strict rule: the session may be touched (and its cookie re-set) only on a response whose
    Cache-Control is absent or says no-store or private. Breaks if a shareable policy (public, s-maxage, a bare
    max-age, no-cache) lets the bearer cookie through."""
    assert app_main.touch_allowed(cache_control) is allowed


def test_refused_request_never_touches_a_session(tmp_path, monkeypatch, fake):  # noqa: F811
    """Review A3-M6: SessionTouch runs inside the security middleware, so a request refused with 403 (CSRF) or 429
    (rate limit) never touches a session: no renewal cookie, expires_at unchanged, throttle slot unspent. Breaks if a
    middleware reorder puts SessionTouch outside the security checks."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        clock = FakeClock()
        c.app.state.touch_throttle = store.TouchThrottle(clock=clock)
        token = device_sign_in(c, None)
        sid = token_hash(token)
        soon = expire_soon(conn, sid)
        r = c.post("/auth/logout", headers={"Origin": "https://evil.example", "accept": "application/json"})
        assert r.status_code == 403 and r.json()["error"] == "csrf"
        assert session_cookies(r) == [] and expires_at(conn, sid) == soon
        lim = security.Limit("a3-test", frozenset({"GET"}), re.compile(r"^/api/auth/providers$"), 1, 3600.0)
        monkeypatch.setattr(security, "LIMITS", (lim,))
        ip = {"X-Vercel-Forwarded-For": "203.0.113.30"}
        assert (
            c.app.state.rate_limiter.hit(lim, ip["X-Vercel-Forwarded-For"]) is None
        )  # the bucket is now full
        r = c.get("/api/auth/providers", headers=ip)
        assert r.status_code == 429 and r.json()["error"] == "rate_limited"
        assert session_cookies(r) == [] and expires_at(conn, sid) == soon
        # the same minute, an accepted request: renews (neither refusal touched the session or spent the slot)
        r = c.get("/api/auth/providers", headers={"X-Vercel-Forwarded-For": "203.0.113.31"})
        assert r.status_code == 200 and len(session_cookies(r)) == 1
        assert expires_at(conn, sid) > ts(datetime.now(UTC) + timedelta(days=29))


@SQLITE_ONLY
def test_touch_tolerates_locked_db(tmp_path, monkeypatch, caplog, fake):  # noqa: F811
    """R7: while another connection holds the write lock (ingest writes for hours), the touch gives up after its own
    short busy timeout and the request still answers 200 in well under a second, with a debug log and no error.
    Breaks if the touch waits on the shared connection (30 s busy timeout, stalls every request), changes the shared
    connection's busy timeout, or lets the lock error reach the request."""
    make_env(monkeypatch)
    caplog.set_level(logging.DEBUG, logger="joblens.auth")
    with make_client(tmp_path) as c:
        conn = db(c)
        clock = FakeClock()
        c.app.state.touch_throttle = store.TouchThrottle(clock=clock)
        token = device_sign_in(c, None)
        sid = token_hash(token)
        soon = expire_soon(conn, sid)
        # create_app's setup_logging cleared the root handlers (caplog's too): listen on the app's loggers
        loggers = [logging.getLogger(n) for n in ("joblens.auth", "joblens.api")]
        for lg in loggers:
            lg.addHandler(caplog.handler)
        other = sqlite3.connect(tmp_path / "auth.db", isolation_level=None)
        other.execute("BEGIN IMMEDIATE")  # e.g. ingest holding the write lock
        try:
            t = time.perf_counter()
            r = c.get("/api/auth/providers")
            elapsed = time.perf_counter() - t
        finally:
            other.execute("ROLLBACK")
            other.close()
            for lg in loggers:
                lg.removeHandler(caplog.handler)
        assert r.status_code == 200 and r.json()["user"] is not None
        assert elapsed < 1.0, f"the request took {elapsed:.2f} s behind another connection's write lock"
        assert session_cookies(r) == []  # touch skipped: not renewed
        assert expires_at(conn, sid) == soon
        assert conn.execute("SELECT last_seen_at FROM users").fetchone()[0] is None
        assert [rec.levelno for rec in caplog.records if rec.getMessage() == "session touch skipped"] == [
            logging.DEBUG
        ]
        assert [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.WARNING] == []
        # the shared connection is untouched
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
        # once the lock is gone, the next touch (a minute later) renews
        clock.t += 60
        r = c.get("/api/auth/providers")
        assert len(session_cookies(r)) == 1 and expires_at(conn, sid) > soon


def test_touch_runs_off_the_event_loop(tmp_path, monkeypatch, fake):  # noqa: F811
    """R6: a touch that waits (blocked on purpose here) holds only its own request. Breaks if the middleware calls
    touch on the event loop: every other request would wait behind it."""
    make_env(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def blocked_touch(conn, session_id, now=None):
        entered.set()
        release.wait(5)
        return store.Touch(user_id=None, renewed=False, new_visit=False)

    with make_client(tmp_path) as c:
        device_sign_in(c, None)
        monkeypatch.setattr(store, "touch", blocked_touch)
        first: list = []
        th = threading.Thread(target=lambda: first.append(c.get("/api/auth/providers")))
        th.start()
        try:
            assert entered.wait(5), "the signed-in request never touched its session"
            t = time.perf_counter()
            r = c.get("/healthz")  # the same cookie: throttled, so this request doesn't touch
            elapsed = time.perf_counter() - t
            still_blocked = th.is_alive()
        finally:
            release.set()
            th.join(10)
        assert r.status_code == 200 and elapsed < 1.0, f"/healthz waited {elapsed:.2f} s behind a touch"
        assert still_blocked
        assert [x.status_code for x in first] == [200]


# ------------------------------------------------------------------------------------------------ carried from A2


def test_expired_session_sweep_keeps_the_users_profile_and_reports(tmp_path, monkeypatch, fake):  # noqa: F811
    """A2 review M1. sign_in re-attaches the user's profiles to the new session before it deletes the user's dead
    sessions, and profiles.session_id is ON DELETE CASCADE: without the re-attach, signing in on device B after
    device A's session expired would delete the profile A uploaded and, through fit_reports.profile_id, the reports
    made from it."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        sid_a = token_hash(tok_a)
        pid = upload(c)
        rid = make_report(c, "profile")
        assert conn.execute("SELECT session_id FROM profiles WHERE id = ?", (pid,)).fetchone()[0] == sid_a
        report = conn.execute(
            "SELECT profile_id, session_id FROM fit_reports WHERE id = ?", (rid,)
        ).fetchone()
        assert tuple(report) == (pid, sid_a)
        past = ts(datetime.now(UTC) - timedelta(minutes=1))
        # device A's session expired (renewal never revives one, so set it directly)
        conn.execute("UPDATE sessions SET expires_at = ? WHERE id = ?", (past, sid_a))
        tok_b = device_sign_in(c, None)
        assert expires_at(conn, sid_a) is None  # swept by B's sign-in
        assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (pid,)).fetchone()[0] == 1
        assert conn.execute("SELECT profile_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()[0] == pid
        assert feed_ok(c, tok_b, pid) == (200, 200)
        use(c, tok_b)
        assert c.get(f"/fit/{rid}").status_code == 200
