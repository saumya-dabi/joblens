"""P6 extension pairing: one-time codes, throttling, bearer auth, revocation, caps, guest expiry, CORS, and jobs
landing in user_jobs for the right owner (synthetic, fictional data only)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.main import create_app
from joblens.pairing import api as pairing_api
from joblens.pairing import store
from joblens.profile.store import now_utc, ts
from joblens.userjobs.store import can_view_job

RESUME = """FICTIONAL - synthetic test resume. Not a real person.
Riya Example
Pune, India | riya.example@example.com

EXPERIENCE
Backend Engineer, Example Fintech, Pune, Jan 2020 - Present
- Python and PostgreSQL services.

SKILLS
Python, Django, PostgreSQL, AWS
"""

EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def make_app(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app",
        JOBLENS_DB_PATH=tmp_path / "pair.db",
        JOBLENS_LLM_ENABLED=False,
    )
    return create_app(settings)


def guest(app) -> TestClient:
    c = TestClient(app, base_url="https://testserver")
    r = c.post(
        "/api/profile", files={"file": ("cv.txt", RESUME.encode(), "text/plain")}, data={"use_llm": "0"}
    )
    assert r.status_code == 201, r.text
    assert c.cookies.get("jl_sid")
    return c


def signed_in(app, email="fictional.user@example.org") -> tuple[TestClient, int]:
    conn = app.state.db
    uid = conn.execute("INSERT INTO users(email) VALUES (?)", (email,)).lastrowid
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(id, user_id, expires_at) VALUES (?,?,?)",
        (hashlib.sha256(token.encode()).hexdigest(), uid, ts(now_utc() + timedelta(days=30))),
    )
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("jl_sid", token)
    return c, uid


def anon(app) -> TestClient:
    return TestClient(app, base_url="https://testserver")


def pair(app, c: TestClient, label="Fictional laptop", ip="203.0.113.7") -> str:
    code = c.post("/api/pairing").json()["code"]
    r = anon(app).post(
        "/api/ext/pair", json={"code": code, "label": label}, headers={"X-Vercel-Forwarded-For": ip}
    )
    assert r.status_code == 201, r.text
    return r.json()["token"]


def job(i: int, **kw) -> dict:
    base = {
        "external_id": f"40{i:08d}",
        "title": f"Backend Engineer {i}",
        "company": "Fictional Payments Pvt Ltd",
        "location": "Pune, Maharashtra, India (Hybrid)",
        "url": f"https://www.linkedin.com/jobs/view/40{i:08d}/",
        "posted_text": "2 days ago",
        "description": "Build Python services. FICTIONAL test posting.",
        "salary_text": "₹20L/yr - ₹30L/yr",
        "workplace": "Hybrid",
    }
    base.update(kw)
    return base


def send(app, token, jobs, platform="linkedin", origin=None):
    headers = {"Authorization": f"Bearer {token}"}
    if origin:
        headers["Origin"] = origin
    return anon(app).post(
        "/api/ext/jobs",
        json={
            "platform": platform,
            "page_url": "https://www.linkedin.com/jobs/search/?keywords=x",
            "jobs": jobs,
        },
        headers=headers,
    )


@pytest.fixture
def app(tmp_path):
    a = make_app(tmp_path)
    with TestClient(a):  # runs the lifespan (migrations, app.state.db)
        yield a


def test_code_issue_pair_sync_and_ownership(app):
    c = guest(app)
    r = c.post("/api/pairing")
    assert r.status_code == 201
    body = r.json()
    assert len(body["code"]) == 9 and body["code"][4] == "-"
    assert set(body["code"].replace("-", "")) <= set(store.CODE_ALPHABET)
    exp = body["expires_at"]
    assert ts(now_utc() + timedelta(minutes=9)) < exp <= ts(now_utc() + timedelta(minutes=10, seconds=5))
    # the code itself is never stored, only its hash
    rows = [dict(x) for x in app.state.db.execute("SELECT * FROM pairing_tokens")]
    assert body["code"].replace("-", "") not in str(rows)

    r = anon(app).post("/api/ext/pair", json={"code": body["code"].lower(), "label": "Fictional laptop"})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    assert len(token) >= 40
    assert token not in str([dict(x) for x in app.state.db.execute("SELECT * FROM pairing_tokens")])
    # one-time use
    r2 = anon(app).post("/api/ext/pair", json={"code": body["code"]})
    assert r2.status_code == 400

    devices = c.get("/api/pairing").json()["devices"]
    assert [d["label"] for d in devices] == ["Fictional laptop"] and devices[0]["last_used_at"] is None
    assert set(devices[0]) >= {"id", "label", "created_at", "last_used_at"}

    r = send(app, token, [job(1), job(2), job(1)])
    assert r.status_code == 200, r.text
    assert r.json() == {"seen": 3, "added": 2, "linked_public": 0, "skipped": 0}
    assert c.get("/api/pairing").json()["devices"][0]["last_used_at"] is not None

    conn = app.state.db
    sid = conn.execute("SELECT id FROM sessions").fetchone()[0]
    links = conn.execute(
        "SELECT session_id, user_id, via, platform, external_ref, job_id FROM user_jobs"
    ).fetchall()
    assert {(x[0], x[1], x[2], x[3]) for x in links} == {(sid, None, "extension", "linkedin")}
    assert sorted(x[4] for x in links) == ["4000000001", "4000000002"]
    jid = links[0][5]
    j = conn.execute(
        "SELECT owner_user_id, owner_session_id, salary_min, salary_max, posted_at FROM jobs WHERE id=?",
        (jid,),
    )
    owner_uid, owner_sid, smin, smax, posted = j.fetchone()
    assert (owner_uid, owner_sid) == (0, sid)
    assert (smin, smax) == (2_000_000, 3_000_000)
    assert posted is not None and posted < ts(now_utc() - timedelta(days=1))
    # private rows are invisible to everyone else
    assert can_view_job(conn, jid, sid, None)
    assert not can_view_job(conn, jid, "someone-else", None) and not can_view_job(conn, jid, None, 1)
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE owner_user_id IS NULL").fetchone()[0] == 0
    run = conn.execute(
        "SELECT via, platform, status, items_seen, items_new, session_id FROM sync_runs"
    ).fetchall()
    assert [tuple(x) for x in run] == [("extension", "linkedin", "ok", 3, 2, sid)]


def test_codes_bind_to_their_owner_and_new_code_replaces_old(app):
    a, b = guest(app), guest(app)
    old = a.post("/api/pairing").json()["code"]
    new = a.post("/api/pairing").json()["code"]
    assert anon(app).post("/api/ext/pair", json={"code": old}).status_code == 400
    tok_a = anon(app).post("/api/ext/pair", json={"code": new}).json()["token"]
    tok_b = pair(app, b)
    assert send(app, tok_a, [job(1)]).status_code == 200
    assert send(app, tok_b, [job(2)]).status_code == 200
    conn = app.state.db
    per = conn.execute("SELECT session_id, COUNT(*) FROM user_jobs GROUP BY session_id").fetchall()
    assert len(per) == 2 and all(n == 1 for _, n in per)
    # b's job is not viewable by a
    sid_a = conn.execute("SELECT session_id FROM user_jobs WHERE external_ref='4000000001'").fetchone()[0]
    jid_b = conn.execute("SELECT job_id FROM user_jobs WHERE external_ref='4000000002'").fetchone()[0]
    assert not can_view_job(conn, jid_b, sid_a, None)
    assert len(a.get("/api/pairing").json()["devices"]) == 1


def test_web_routes_need_a_session(app):
    for method in ("post", "get", "delete"):
        assert getattr(anon(app), method)("/api/pairing").status_code == 401


def test_expired_code_is_rejected(app):
    c = guest(app)
    conn = app.state.db
    sid = conn.execute("SELECT id FROM sessions").fetchone()[0]
    from joblens.userjobs.store import Owner

    code, _ = store.issue_code(conn, Owner(session_id=sid), now=now_utc() - timedelta(minutes=11))
    assert anon(app).post("/api/ext/pair", json={"code": code}).status_code == 400
    assert c.get("/api/pairing").json()["devices"] == []


def test_wrong_code_throttle_per_ip(app, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(pairing_api, "_clock", lambda: t[0])
    c = guest(app)
    good = c.post("/api/pairing").json()["code"]
    bad_ip = {"X-Vercel-Forwarded-For": "198.51.100.9, 10.0.0.1"}
    for i in range(5):
        r = anon(app).post("/api/ext/pair", json={"code": f"ZZZZ-ZZZ{i + 2}"}, headers=bad_ip)
        assert r.status_code == 400
    r = anon(app).post("/api/ext/pair", json={"code": good}, headers=bad_ip)
    assert r.status_code == 429  # even a right code is refused while throttled
    # junk that is not even code-shaped counts too, and other IPs are unaffected
    other = {"X-Vercel-Forwarded-For": "198.51.100.10"}
    assert anon(app).post("/api/ext/pair", json={"code": "nope"}, headers=other).status_code == 400
    assert anon(app).post("/api/ext/pair", json={"code": good}, headers=other).status_code == 201
    t[0] += 601
    good2 = c.post("/api/pairing").json()["code"]
    assert anon(app).post("/api/ext/pair", json={"code": good2}, headers=bad_ip).status_code == 201


def test_bearer_auth_required(app):
    assert send(app, None, [job(1)]).status_code == 401
    assert send(app, "not-a-real-token", [job(1)]).status_code == 401
    r = anon(app).post(
        "/api/ext/jobs", json={"platform": "naukri", "jobs": [job(1)]}, headers={"Authorization": "Basic abc"}
    )
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    # a pairing code is never accepted as a bearer token
    c = guest(app)
    code = c.post("/api/pairing").json()["code"]
    assert send(app, code, [job(1)]).status_code == 401
    assert send(app, code.replace("-", ""), [job(1)]).status_code == 401


def test_revocation(app):
    c = guest(app)
    t1 = pair(app, c, "Laptop")
    t2 = pair(app, c, "Desktop")
    devices = c.get("/api/pairing").json()["devices"]
    assert sorted(d["label"] for d in devices) == ["Desktop", "Laptop"]
    lap = next(d["id"] for d in devices if d["label"] == "Laptop")
    other = guest(app)
    assert other.delete(f"/api/pairing/{lap}").status_code == 404  # not theirs
    assert c.delete(f"/api/pairing/{lap}").json() == {"revoked": 1}
    assert send(app, t1, [job(1)]).status_code == 401
    assert send(app, t2, [job(1)]).status_code == 200
    pending = c.post("/api/pairing").json()["code"]
    assert c.delete("/api/pairing").json() == {"revoked": 1}
    assert send(app, t2, [job(2)]).status_code == 401
    assert anon(app).post("/api/ext/pair", json={"code": pending}).status_code == 400  # pending code died too
    assert c.get("/api/pairing").json()["devices"] == []


def test_extension_unpairs_itself(app):
    c = guest(app)
    t1, t2 = pair(app, c, "Laptop"), pair(app, c, "Desktop")
    r = anon(app).delete("/api/ext/pair", headers={"Authorization": f"Bearer {t1}", "Origin": EXT})
    assert r.status_code == 200 and r.json() == {"revoked": 1}
    assert r.headers["access-control-allow-origin"] == EXT
    assert send(app, t1, [job(1)]).status_code == 401
    assert send(app, t2, [job(1)]).status_code == 200
    assert [d["label"] for d in c.get("/api/pairing").json()["devices"]] == ["Desktop"]
    assert anon(app).delete("/api/ext/pair", headers={"Authorization": f"Bearer {t1}"}).status_code == 401


def test_per_call_and_per_day_caps(app):
    c = guest(app)
    token = pair(app, c)
    r = send(app, token, [job(i) for i in range(101)])
    assert r.status_code == 422
    assert send(app, token, []).status_code == 422
    r = send(app, token, [job(i) for i in range(100)])
    assert r.status_code == 200 and r.json()["seen"] == 100
    conn = app.state.db
    sid = conn.execute("SELECT id FROM sessions").fetchone()[0]
    # 850 more synced in the last day (older runs fall out of the window)
    conn.execute(
        "INSERT INTO sync_runs(session_id, via, platform, items_seen, status) VALUES (?, 'extension', 'naukri', 850, 'ok')",
        (sid,),
    )
    conn.execute(
        "INSERT INTO sync_runs(session_id, via, platform, items_seen, status, started_at)"
        " VALUES (?, 'extension', 'naukri', 5000, 'ok', ?)",
        (sid, ts(now_utc() - timedelta(hours=25))),
    )
    r = send(app, token, [job(i) for i in range(100, 151)])
    assert r.status_code == 429 and "50 left" in r.json()["detail"]
    assert send(app, token, [job(i) for i in range(100, 150)]).status_code == 200
    assert send(app, token, [job(999)]).status_code == 429


def test_validation(app):
    c = guest(app)
    token = pair(app, c)
    assert send(app, token, [job(1)], platform="glassdoor").status_code == 422
    assert send(app, token, [job(1, url="javascript:alert(1)")]).status_code == 422
    assert send(app, token, [job(1, title="x" * 301)]).status_code == 422
    assert send(app, token, [job(1, company="  ")]).status_code == 422
    assert send(app, token, [job(1, description="d" * 20_001)]).status_code == 422
    r = send(app, token, [job(1, url=None, external_id=None, salary_text=None, posted_text="whenever")])
    assert r.status_code == 200 and r.json()["added"] == 1
    long_label = anon(app).post(
        "/api/ext/pair", json={"code": c.post("/api/pairing").json()["code"], "label": "L" * 90}
    )
    assert long_label.status_code == 201
    assert max(len(d["label"]) for d in c.get("/api/pairing").json()["devices"]) == store.LABEL_MAX


def test_links_to_an_open_public_job(app):
    conn = app.state.db
    ensure_source(conn, "linkedin_guest", "search")
    raw = RawJob(
        source_id="linkedin_guest",
        external_id="4012345678",
        title="Data Engineer",
        company_name="Fictional Rivers Analytics",
        location_raw="Bengaluru, India",
        apply_url="https://www.linkedin.com/jobs/view/4012345678",
    )
    upsert_jobs(conn, [normalize(raw)])
    c = guest(app)
    token = pair(app, c)
    r = send(
        app,
        token,
        [job(1, external_id="4012345678", url="https://www.linkedin.com/jobs/view/4012345678/?trk=x")],
    )
    assert r.json() == {"seen": 1, "added": 1, "linked_public": 1, "skipped": 0}


def test_guest_token_expires_with_the_session_user_token_30_days(app):
    c = guest(app)
    token = pair(app, c)
    conn = app.state.db
    sess_exp = conn.execute("SELECT expires_at FROM sessions").fetchone()[0]
    tok_exp = conn.execute("SELECT expires_at FROM pairing_tokens WHERE label <> 'code:pending'").fetchone()[
        0
    ]
    assert tok_exp == sess_exp
    conn.execute("UPDATE sessions SET expires_at = ?", (ts(now_utc() - timedelta(seconds=1)),))
    assert send(app, token, [job(1)]).status_code == 401
    # the guest purge removes the token row with the session
    conn.execute("DELETE FROM sessions")
    assert conn.execute("SELECT COUNT(*) FROM pairing_tokens").fetchone()[0] == 0

    u, uid = signed_in(app)
    code = u.post("/api/pairing").json()["code"]
    r = anon(app).post("/api/ext/pair", json={"code": code})
    exp = r.json()["expires_at"]
    assert ts(now_utc() + timedelta(days=29, hours=23)) < exp <= ts(now_utc() + timedelta(days=30, seconds=5))
    assert send(app, r.json()["token"], [job(5)], platform="naukri").status_code == 200
    row = conn.execute("SELECT session_id, user_id, platform FROM user_jobs").fetchone()
    assert tuple(row) == (None, uid, "naukri")
    jid = conn.execute("SELECT job_id FROM user_jobs").fetchone()[0]
    assert can_view_job(conn, jid, None, uid) and not can_view_job(conn, jid, None, uid + 1)
    # the user token survives the web session ending (user-keyed)
    conn.execute("DELETE FROM sessions")
    assert send(app, r.json()["token"], [job(6)], platform="naukri").status_code == 200


def test_cors_preflight_and_headers(app):
    pre = anon(app).options(
        "/api/ext/jobs",
        headers={
            "Origin": "chrome-extension://abc",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert pre.status_code == 204
    assert pre.headers["access-control-allow-origin"] == "chrome-extension://abc"
    assert "Authorization" in pre.headers["access-control-allow-headers"]
    assert "POST" in pre.headers["access-control-allow-methods"]
    pre2 = anon(app).options("/api/ext/pair", headers={"Origin": "chrome-extension://abc"})
    assert pre2.status_code == 204 and pre2.headers["access-control-allow-origin"] == "chrome-extension://abc"
    # errors carry the headers too, so the extension can read them
    r = send(app, "bad", [job(1)], origin=EXT)
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == EXT
    r = send(app, "bad", [], origin=EXT)
    assert r.status_code == 422 and r.headers["access-control-allow-origin"] == EXT
    # other web origins get nothing
    evil = anon(app).options("/api/ext/jobs", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers
    r = send(app, "bad", [job(1)], origin="https://evil.example")
    assert "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize(
    ("raw", "want"),
    [("abcd-2345", "ABCD2345"), (" ABCD 2345 ", "ABCD2345"), ("ABCD-2340", None), ("ABC", None), ("", None)],
)
def test_normalize_code(raw, want):
    assert store.normalize_code(raw) == want


def test_text_helpers():
    now = now_utc().replace(microsecond=0)
    assert store.posted_at_from_text("Posted 3 days ago", now) == ts(now - timedelta(days=3))
    assert store.posted_at_from_text("30+ days ago", now) == ts(now - timedelta(days=30))
    assert store.posted_at_from_text("2 weeks ago", now) == ts(now - timedelta(days=14))
    assert store.posted_at_from_text("5 hours ago", now) == ts(now - timedelta(hours=5))
    assert store.posted_at_from_text("Just now", now) == ts(now)
    assert store.posted_at_from_text("Few Hours Ago", now) == ts(now)
    assert store.posted_at_from_text("12 Oct", now) is None
    assert store.inr_lakhs("10-15 Lacs PA") == (1_000_000, 1_500_000)
    assert store.inr_lakhs("₹15L – ₹25L") == (1_500_000, 2_500_000)
    assert store.inr_lakhs("3-6 Yrs") is None and store.inr_lakhs("Not disclosed") is None
    assert store.clean_label("code:pending").startswith("device ")
    assert store.clean_label(" \n ") == store.DEFAULT_LABEL


def test_clean_job_url():
    c = store.clean_job_url
    assert c("linkedin", "https://www.linkedin.com/jobs/view/4012345678/?refId=a&trk=b") == (
        "https://www.linkedin.com/jobs/view/4012345678"
    )
    assert c("linkedin", "https://in.linkedin.com/jobs/view/data-engineer-at-fictional-4012345678") == (
        "https://www.linkedin.com/jobs/view/4012345678"
    )
    assert c("indeed", "https://in.indeed.com/rc/clk?jk=0A1B2C3D4E5F6071&from=vj") == (
        "https://in.indeed.com/viewjob?jk=0a1b2c3d4e5f6071"
    )
    assert c("naukri", "https://www.naukri.com/job-listings-x-301024012345?src=jobsearchDesk#a") == (
        "https://www.naukri.com/job-listings-x-301024012345"
    )
    assert c("wellfound", None) is None
