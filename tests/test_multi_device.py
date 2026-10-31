"""Plan A, task A2 (DR-020): a signed-in user's data belongs to the user, not to one session, so two devices signed
in at once both keep the profile, the feed and the fit reports; a re-upload on one device replaces the profile for
both; sign-out on one device leaves the other alone. Guests keep session ownership. One profile per user: a guest's
upload brought in at sign-in replaces the user's profile like a re-upload (R11), and a replaced resume takes the fit
reports made from it (R12). The /demo sample is not an upload and never the user's data: it stays with the guest
session at sign-in (R11b).

One TestClient plays every device by swapping the jl_sid cookie. Providers are faked (tests.test_auth); the LLM is
off, so fit reports finish at once as 'fallback'. All people, resumes and jobs are fictional.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.match.jdfit import report as fit_report
from joblens.profile import store as profile_store
from joblens.profile.store import new_guest_session, token_hash
from joblens.web import demo as web_demo
from tests.test_auth import _raw, db, fake, make_client, make_env, sign_in  # noqa: F401 (fixture)
from tests.test_profile_api import RESUME

JD = (
    "FICTIONAL posting. Senior Data Engineer. You have built Spark and Airflow pipelines on AWS, you know dbt and"
    " Snowflake, and you write Python and SQL every day. Nice to have: Kafka."
)


def use(c: TestClient, token: str | None) -> None:
    """Switch the client to a device: only that device's session cookie."""
    c.cookies.clear()
    if token:
        c.cookies.set("jl_sid", token, domain="testserver.local")


def upload(c: TestClient) -> int:
    r = c.post("/api/profile", files={"file": ("resume.txt", RESUME.encode(), "text/plain")})
    assert r.status_code == 201, r.text
    return int(r.json()["profile_id"])


def device_sign_in(c: TestClient, token: str | None, provider: str = "google") -> str:
    use(c, token)
    assert sign_in(c, provider).status_code == 303
    token = c.cookies.get("jl_sid")
    assert token
    return token


def make_report(c: TestClient, resume: str = "sample") -> str:
    """A /check report with the fictional sample resume (no profile) or, resume='profile', with the newest profile
    the session owns (the report's profile_id)."""
    r = c.post("/check", data={"jd_text": JD, "resume": resume}, follow_redirects=False)
    assert r.status_code == 303, r.text[:500]
    return r.headers["location"].rsplit("/", 1)[1]


def report_ids(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT id FROM fit_reports")}


def report_profile(conn, rid: str) -> int | None:
    return conn.execute("SELECT profile_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()[0]


def user_profiles(conn) -> list[int]:
    """The one test user's profile ids."""
    uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
    return [r[0] for r in conn.execute("SELECT id FROM profiles WHERE user_id = ? ORDER BY id", (uid,))]


def open_demo(c: TestClient) -> int:
    """GET /demo, the real route: the fictional sample becomes the session's profile. Returns its id."""
    r = c.get("/demo", follow_redirects=False)
    assert r.status_code == 303, r.text[:500]
    pid = int(r.headers["location"].split("/")[2])
    assert pid in demo_profiles(db(c))
    return pid


def demo_profiles(conn) -> list[int]:
    """Every profile cloned from the fictional sample (the /demo profile), whoever owns it."""
    sha = web_demo.demo_sha256()
    return [r[0] for r in conn.execute("SELECT id FROM profiles WHERE resume_sha256 = ? ORDER BY id", (sha,))]


def profile_and_report(conn, pid: int, rid: str) -> tuple[tuple, tuple]:
    """A profile row (without session_id, which sign-in re-attaches) and a fit report row, to compare over time."""
    cols = "id, uid, user_id, resume_sha256, resume_text, profile_json, preferences_json, updated_at"
    profile = conn.execute(f"SELECT {cols} FROM profiles WHERE id = ?", (pid,)).fetchone()
    rep = conn.execute("SELECT * FROM fit_reports WHERE id = ?", (rid,)).fetchone()
    return tuple(profile), tuple(rep)


def hops(c: TestClient, r) -> list[int]:
    """The status codes along the redirect chain that starts with response `r`, followed like a browser."""
    codes = [r.status_code]
    while r.is_redirect and len(codes) < 5:
        r = c.get(r.headers["location"], follow_redirects=False)
        codes.append(r.status_code)
    return codes


def two_devices(c: TestClient) -> tuple[str, str, int]:
    """Device A uploads as a guest and signs in; device B signs in as the same user. (token A, token B, pid)."""
    use(c, None)
    pid = upload(c)
    tok_a = device_sign_in(c, c.cookies.get("jl_sid"))
    tok_b = device_sign_in(c, None)
    return tok_a, tok_b, pid


def feed_ok(c: TestClient, token: str, pid: int) -> tuple[int, int]:
    use(c, token)
    return c.get(f"/api/feed/{pid}").status_code, c.get(f"/p/{pid}/feed").status_code


def logout(c: TestClient, token: str) -> None:
    use(c, token)
    assert c.post("/auth/logout", headers={"accept": "application/json"}).json() == {"signed_out": True}


def test_two_devices_both_get_the_feed(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        tok_a, tok_b, pid = two_devices(c)
        assert feed_ok(c, tok_a, pid) == (200, 200)
        assert feed_ok(c, tok_b, pid) == (200, 200)
        assert profile_store.latest_profile_id(db(c), token_hash(tok_a)) == pid
        assert profile_store.latest_profile_id(db(c), token_hash(tok_b)) == pid


def test_sign_out_on_one_device_keeps_the_other(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        tok_a, tok_b, pid = two_devices(c)
        logout(c, tok_b)  # B holds the profile's session_id (latest sign-in) and signs out
        assert feed_ok(c, tok_a, pid) == (200, 200)
        use(c, tok_b)
        assert c.get(f"/api/feed/{pid}").status_code == 401
        tok_b = device_sign_in(c, None)
        logout(c, tok_a)
        assert feed_ok(c, tok_b, pid) == (200, 200)


def test_reupload_on_one_device_replaces_for_both(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        tok_a, tok_b, pid = two_devices(c)
        uid = db(c).execute("SELECT user_id FROM identities").fetchone()[0]

        def mine() -> list[int]:
            return [r[0] for r in db(c).execute("SELECT id FROM profiles WHERE user_id = ?", (uid,))]

        # a bystander guest's upload before each re-upload: SQLite reuses the highest deleted rowid, and the old
        # ids must differ from the new ones for the 404 checks to mean anything
        use(c, None)
        upload(c)
        use(c, tok_a)
        pid2 = upload(c)  # A is not the latest sign-in
        assert pid2 != pid and mine() == [pid2]
        use(c, None)
        upload(c)
        use(c, tok_b)
        pid3 = upload(c)
        assert pid3 not in (pid, pid2) and mine() == [pid3]
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(db(c), token_hash(tok)) == pid3
            for old in (pid, pid2):
                assert feed_ok(c, tok, old) == (404, 404)
            assert feed_ok(c, tok, pid3) == (200, 200)
        use(c, tok_a)  # preferences and profile edits work from the device that didn't upload
        prefs = c.get(f"/api/profile/{pid3}").json()["preferences"]
        assert c.put(f"/api/profile/{pid3}/preferences", json=prefs).status_code == 200
        assert c.put(f"/api/profile/{pid3}/profile", json={"skills": ["Python", "SQL"]}).status_code == 200


def test_other_user_and_guests_get_404(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        _, _, pid = two_devices(c)
        tok_other = device_sign_in(c, None, "github")  # a different user
        assert feed_ok(c, tok_other, pid) == (404, 404)
        use(c, tok_other)
        assert c.get(f"/api/profile/{pid}").status_code == 404
        guest_tok, _ = new_guest_session(db(c))
        assert feed_ok(c, guest_tok, pid) == (404, 404)
        use(c, guest_tok)
        assert c.get(f"/api/profile/{pid}").status_code == 404
        # a guest's own profile stays the guest's: the signed-in user can't reach it
        use(c, None)
        gpid = upload(c)
        guest2 = c.cookies.get("jl_sid")
        assert feed_ok(c, guest2, gpid) == (200, 200)
        assert feed_ok(c, tok_other, gpid) == (404, 404)


def test_signed_in_fit_report_survives_sign_out_and_shows_on_other_device(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a, tok_b, _ = two_devices(c)
        uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
        use(c, tok_a)
        rid = make_report(c)
        assert tuple(
            conn.execute("SELECT user_id, session_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()
        ) == (
            uid,
            token_hash(tok_a),
        )
        use(c, tok_b)
        assert c.get(f"/fit/{rid}").status_code == 200
        logout(c, tok_a)
        assert tuple(
            conn.execute("SELECT user_id, session_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()
        ) == (
            uid,
            None,
        )
        use(c, tok_b)
        assert c.get(f"/fit/{rid}").status_code == 200
        use(c, tok_a)  # the signed-out cookie no longer reaches it
        assert c.get(f"/fit/{rid}").status_code == 404
        tok_a = device_sign_in(c, None)
        assert c.get(f"/fit/{rid}").status_code == 200
        # the latest report for a job shows on every device of the user
        ensure_source(conn, "greenhouse", "ats")
        upsert_jobs(conn, [normalize(_raw(source_id="greenhouse", external_id="gh-7"))])
        job_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
        jr = fit_report.create(
            conn,
            session_id=token_hash(tok_a),
            user_id=uid,
            resume_source="sample",
            jd_text=JD,
            job_id=job_id,
            status="fallback",
        )
        assert fit_report.latest_for_job(conn, token_hash(tok_b), job_id) == jr
        assert (
            fit_report.latest_for_job(
                conn, token_hash(tok_other := device_sign_in(c, None, "github")), job_id
            )
            is None
        )
        rep = fit_report.get(conn, jr)
        assert fit_report.owns(conn, rep, token_hash(tok_b))
        assert not fit_report.owns(conn, rep, token_hash(tok_other))
        assert not fit_report.owns(conn, rep, None)


def test_guest_fit_report_moves_to_user_on_sign_in(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        use(c, None)
        rid = make_report(c)  # starts a guest session
        guest_tok = c.cookies.get("jl_sid")
        assert tuple(
            conn.execute("SELECT user_id, session_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()
        ) == (
            None,
            token_hash(guest_tok),
        )
        other_guest, _ = new_guest_session(conn)
        use(c, other_guest)
        assert c.get(f"/fit/{rid}").status_code == 404  # guests: session ownership
        tok_a = device_sign_in(c, guest_tok)
        uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
        assert tuple(
            conn.execute("SELECT user_id, session_id FROM fit_reports WHERE id = ?", (rid,)).fetchone()
        ) == (
            uid,
            token_hash(tok_a),
        )
        assert c.get(f"/fit/{rid}").status_code == 200
        tok_b = device_sign_in(c, None)
        assert c.get(f"/fit/{rid}").status_code == 200
        assert tok_b != tok_a


def test_purge_keeps_signed_in_reports(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok = device_sign_in(c, None)
        uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
        _, guest_sid = new_guest_session(conn)
        common = {"resume_source": "sample", "jd_text": JD, "status": "fallback"}
        mine = fit_report.create(conn, session_id=token_hash(tok), user_id=uid, **common)
        guest = fit_report.create(conn, session_id=guest_sid, **common)
        old = (datetime.now(UTC) - timedelta(days=fit_report.KEEP_DAYS + 1)).strftime(fit_report.TS)
        conn.execute("UPDATE fit_reports SET created_at = ?", (old,))
        assert fit_report.purge_old(conn) == 1
        assert [r[0] for r in conn.execute("SELECT id FROM fit_reports")] == [mine]
        assert guest != mine


def test_delete_user_removes_fit_reports(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a, tok_b, _ = two_devices(c)
        use(c, tok_a)
        make_report(c)
        logout(c, tok_a)  # a detached report (session_id NULL) still belongs to the user
        use(c, tok_b)
        make_report(c)
        r = c.delete("/api/me")
        assert r.status_code == 200, r.text
        assert r.json()["deleted"]["fit_reports"] == 2
        assert conn.execute("SELECT COUNT(*) FROM fit_reports").fetchone()[0] == 0


# ------------------------------------------------------------------------------------- fix round 1 (R11, R12)


def test_reupload_drops_the_reports_of_the_replaced_resume(tmp_path, monkeypatch, fake):  # noqa: F811
    """R12: a report cites lines ([L4]) of the resume it was made with, so a re-upload on any device deletes the
    user's reports made from the replaced profile (fit_reports.profile_id ON DELETE CASCADE). Reports not tied to
    that profile stay: the user's sample-resume report and another session's profile-based report."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a, tok_b, pid = two_devices(c)
        use(c, tok_a)
        from_profile = make_report(c, "profile")
        from_sample = make_report(c, "sample")
        assert (report_profile(conn, from_profile), report_profile(conn, from_sample)) == (pid, None)
        use(c, None)  # a bystander guest with its own profile-based report
        upload(c)
        bystander = make_report(c, "profile")
        use(c, tok_b)
        upload(c)  # the re-upload, on the other device
        assert report_ids(conn) == {from_sample, bystander}
        for tok in (tok_a, tok_b):
            use(c, tok)
            assert c.get(f"/fit/{from_profile}").status_code == 404
            assert c.get(f"/fit/{from_sample}").status_code == 200


def test_guest_upload_replaces_the_users_profile_at_sign_in(tmp_path, monkeypatch, fake):  # noqa: F811
    """R11: a guest's upload brought in at sign-in is the newest upload, so it wins like a signed-in re-upload: the
    user's older profile goes, with its caches and the reports made from it, and every device of the user gets the
    guest's profile. The guest's own report moves with its profile."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        use(c, tok_a)
        old_pid = upload(c)
        old_report = make_report(c, "profile")
        assert report_profile(conn, old_report) == old_pid
        # the old profile's cached LLM parse (personal data) goes with it, as on a re-upload (_drop_profile_cache)
        key = "fictional-old-parse-key"
        conn.execute(
            "UPDATE profiles SET llm_meta_json = ? WHERE id = ?", (json.dumps({"cache_key": key}), old_pid)
        )
        conn.execute(
            "INSERT INTO llm_cache(key, model, response, kind) VALUES (?, 'fake-model', '{}', 'profile')",
            (key,),
        )
        # device B: a guest uploads, makes a report from that upload, then signs in to the account
        use(c, None)
        gpid = upload(c)
        guest_report = make_report(c, "profile")
        tok_b = device_sign_in(c, c.cookies.get("jl_sid"))
        assert user_profiles(conn) == [gpid]
        assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (old_pid,)).fetchone()[0] == 0
        assert report_ids(conn) == {guest_report}
        assert report_profile(conn, guest_report) == gpid
        assert conn.execute("SELECT COUNT(*) FROM llm_cache WHERE key = ?", (key,)).fetchone()[0] == 0
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(conn, token_hash(tok)) == gpid
            assert feed_ok(c, tok, gpid) == (200, 200)
            assert feed_ok(c, tok, old_pid) == (404, 404)
            use(c, tok)
            assert c.get(f"/fit/{old_report}").status_code == 404
            assert c.get(f"/fit/{guest_report}").status_code == 200


def test_guest_without_upload_leaves_the_users_profile_at_sign_in(tmp_path, monkeypatch, fake):  # noqa: F811
    """R11: a guest session that brings no profile (here it only made a sample-resume report) leaves the user's
    profile and the reports made from it unchanged at sign-in."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        use(c, tok_a)
        pid = upload(c)
        report = make_report(c, "profile")
        cols = "id, uid, user_id, resume_sha256, resume_text, profile_json, preferences_json, updated_at"

        def snapshot() -> tuple[tuple, tuple]:
            profile = conn.execute(f"SELECT {cols} FROM profiles WHERE id = ?", (pid,)).fetchone()
            rep = conn.execute("SELECT * FROM fit_reports WHERE id = ?", (report,)).fetchone()
            return tuple(profile), tuple(rep)

        before = snapshot()
        use(c, None)  # device B: a guest session without an upload
        guest_report = make_report(c, "sample")
        tok_b = device_sign_in(c, c.cookies.get("jl_sid"))
        assert user_profiles(conn) == [pid]
        assert snapshot() == before
        assert report_ids(conn) == {report, guest_report}
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(conn, token_hash(tok)) == pid
            assert feed_ok(c, tok, pid) == (200, 200)
            use(c, tok)
            assert c.get(f"/fit/{report}").status_code == 200


# ------------------------------------------------------------------------------------- fix round 2 (R11b)


@pytest.mark.parametrize("link", ["demo feed", "demo report"])
def test_demo_guest_keeps_the_users_profile_at_sign_in(tmp_path, monkeypatch, fake, link):  # noqa: F811
    """R11b: the /demo sample is never the user's data. A guest who opened the demo on device B and signs in to an
    account with a real profile doesn't replace it: the user keeps that profile and the report made from it. The
    demo profile isn't moved in; it goes with the guest session, and so does the report made from it. A sign-in
    link on the demo's pages (the deep check on the demo feed, or a report made from the demo) lands on the user's
    own feed instead of the gone demo."""
    make_env(monkeypatch)
    monkeypatch.setattr(web_demo, "limiter", web_demo.CreationLimiter())
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        use(c, tok_a)
        pid = upload(c)
        report = make_report(c, "profile")
        before = profile_and_report(conn, pid, report)
        use(c, None)  # device B: a guest opens the demo and makes a report from the demo profile
        demo_pid = open_demo(c)
        demo_report = make_report(c, "profile")
        assert report_profile(conn, demo_report) == demo_pid
        nxt = f"/p/{demo_pid}/feed" if link == "demo feed" else f"/fit/{demo_report}"
        r = sign_in(c, "google", nxt)
        tok_b = c.cookies.get("jl_sid")
        assert user_profiles(conn) == [pid]
        assert profile_and_report(conn, pid, report) == before
        assert demo_profiles(conn) == []  # not moved in: it went with the guest session
        assert report_ids(conn) == {report}
        assert r.headers["location"] == f"/p/{pid}/feed"
        assert hops(c, r) == [303, 200]
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(conn, token_hash(tok)) == pid
            assert feed_ok(c, tok, pid) == (200, 200)
            assert feed_ok(c, tok, demo_pid) == (404, 404)
            use(c, tok)
            assert c.get(f"/fit/{report}").status_code == 200
            assert c.get(f"/fit/{demo_report}").status_code == 404


@pytest.mark.parametrize(
    ("link", "lands_on"),
    [
        ("/p/{demo}/feed", "/"),  # the deep check's sign-in link on the demo feed: the demo stayed behind
        ("/fit/{from_demo}", "/"),  # a report made from the demo profile went with it
        ("/fit/{from_sample}", "/fit/{from_sample}"),  # a sample-resume report moved to the user
        ("/connect", "/connect"),  # the top bar's "Sign in"
        ("/check", "/check"),  # the out-of-checks sign-in on /check
    ],
)
def test_demo_only_guest_signs_in_without_a_profile(tmp_path, monkeypatch, caplog, fake, link, lands_on):  # noqa: F811
    """R11b: a new user whose guest session only held the demo owns no profile after sign-in. Everything else the
    guest did moves (a saved job, a report made with the sample resume); the demo profile and the report made from
    it are not moved and go with the guest session. Wherever the guest signed in from, the landing is a normal
    page."""
    make_env(monkeypatch)
    monkeypatch.setattr(web_demo, "limiter", web_demo.CreationLimiter())
    with make_client(tmp_path) as c:
        conn = db(c)
        ensure_source(conn, "greenhouse", "ats")
        upsert_jobs(conn, [normalize(_raw(source_id="greenhouse", external_id="gh-8"))])
        job_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
        use(c, None)
        demo_pid = open_demo(c)
        assert c.post(f"/saved/{job_id}", data={"next": "/saved"}, follow_redirects=False).status_code == 303
        from_sample = make_report(c, "sample")
        from_demo = make_report(c, "profile")
        assert report_profile(conn, from_demo) == demo_pid
        ids = {"demo": demo_pid, "from_demo": from_demo, "from_sample": from_sample}
        # create_app's setup_logging cleared the root handlers (caplog's too), so listen on the auth logger itself
        auth_log = logging.getLogger("joblens.auth")
        auth_log.addHandler(caplog.handler)
        try:
            r = sign_in(c, "google", link.format(**ids))
        finally:
            auth_log.removeHandler(caplog.handler)
        moved = next(rec.moved for rec in caplog.records if rec.getMessage() == "signed in")
        assert (moved["profiles"], moved["saved_jobs"], moved["fit_reports"]) == (0, 1, 1)
        tok = c.cookies.get("jl_sid")
        uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
        saved = conn.execute(
            "SELECT user_id, session_id FROM saved_jobs WHERE job_id = ?", (job_id,)
        ).fetchall()
        assert [tuple(s) for s in saved] == [(uid, None)]
        assert user_profiles(conn) == []
        assert demo_profiles(conn) == []
        assert profile_store.latest_profile_id(conn, token_hash(tok)) is None
        assert report_ids(conn) == {from_sample}
        assert (
            conn.execute("SELECT user_id FROM fit_reports WHERE id = ?", (from_sample,)).fetchone()[0] == uid
        )
        assert r.headers["location"] == lands_on.format(**ids)
        assert hops(c, r) == [303, 200]
        assert f'href="/jobs/{job_id}' in c.get("/saved").text
        assert feed_ok(c, tok, demo_pid) == (404, 404)


def test_guest_upload_replaces_a_demo_account_profile_at_sign_in(tmp_path, monkeypatch, fake):  # noqa: F811
    """R11 is unchanged for a real upload: a guest's upload replaces the user's profile at sign-in even when that
    profile is the demo (opened on device A while signed in)."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        use(c, tok_a)
        demo_pid = open_demo(c)  # signed in without a profile: the demo becomes the account's profile
        assert user_profiles(conn) == [demo_pid] == demo_profiles(conn)
        use(c, None)  # device B: a guest uploads a real resume, then signs in
        gpid = upload(c)
        tok_b = device_sign_in(c, c.cookies.get("jl_sid"))
        assert user_profiles(conn) == [gpid]
        assert demo_profiles(conn) == []
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(conn, token_hash(tok)) == gpid
            assert feed_ok(c, tok, gpid) == (200, 200)
            assert feed_ok(c, tok, demo_pid) == (404, 404)
