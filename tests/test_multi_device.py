"""Plan A, task A2 (DR-020): a signed-in user's data belongs to the user, not to one session, so two devices signed
in at once both keep the profile, the feed and the fit reports; a re-upload on one device replaces the profile for
both; sign-out on one device leaves the other alone. Guests keep session ownership.

One TestClient plays every device by swapping the jl_sid cookie. Providers are faked (tests.test_auth); the LLM is
off, so fit reports finish at once as 'fallback'. All people, resumes and jobs are fictional.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.match.jdfit import report as fit_report
from joblens.profile import store as profile_store
from joblens.profile.store import new_guest_session, token_hash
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


def make_report(c: TestClient) -> str:
    r = c.post("/check", data={"jd_text": JD, "resume": "sample"}, follow_redirects=False)
    assert r.status_code == 303, r.text[:500]
    return r.headers["location"].rsplit("/", 1)[1]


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
