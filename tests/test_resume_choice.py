"""DR-045: a new resume keeps the preferences the person set, and sign-in never replaces an account's resume with a
different guest upload without asking. Providers are faked (tests.test_auth); the LLM is off. All people, resumes
and jobs are fictional."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from joblens.profile import store as profile_store
from joblens.profile.store import token_hash
from tests.test_auth import db, fake, make_client, make_env, sign_in  # noqa: F401 (fixture)
from tests.test_multi_device import device_sign_in, make_report, report_ids, use, user_profiles
from tests.test_profile_api import RESUME

OTHER = RESUME.replace("Sam Example", "Riley Sample").replace("Austin, TX", "Denver, CO")
PREFS = {
    "target_titles": ["Fictional Platform Engineer"],
    "locations": ["Denver, CO"],
    "salary_floor": 150000,
    "salary_currency": "USD",
    "dealbreakers": ["fictional-crypto"],
}


def upload(c: TestClient, text: str = RESUME) -> dict:
    r = c.post("/api/profile", files={"file": ("resume.txt", text.encode(), "text/plain")})
    assert r.status_code == 201, r.text
    return r.json()


def set_prefs(c: TestClient, pid: int) -> None:
    r = c.put(f"/api/profile/{pid}/preferences", json=PREFS)
    assert r.status_code == 200, r.text


def prefs_of(conn, pid: int) -> tuple[dict, int]:
    row = conn.execute(
        "SELECT preferences_json, preferences_user_set FROM profiles WHERE id = ?", (pid,)
    ).fetchone()
    return json.loads(row[0]), row[1]


def held_sign_in(c: TestClient, tok_account: str) -> tuple[int, int, str, str]:
    """The account (on device A) has RESUME with preferences set; device B uploads OTHER as a guest, makes a report
    from it, and signs in. Returns (account pid, guest pid, guest report, sign-in location)."""
    use(c, tok_account)
    pid = upload(c)["profile_id"]
    set_prefs(c, pid)
    use(c, None)
    gpid = upload(c, OTHER)["profile_id"]
    report = make_report(c, "profile")
    r = sign_in(c, "google", next_="/applications")
    assert r.status_code == 303
    return pid, gpid, report, r.headers["location"]


def test_replacing_a_resume_keeps_the_preferences_the_person_set(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        first = upload(c)
        assert first["preferences_kept"] is False
        set_prefs(c, first["profile_id"])
        # /start says what a new upload replaces and keeps, before the file is picked
        start = c.get("/start").text
        assert "Replace your resume" in start and "The preferences you set stay" in start
        second = upload(c, OTHER)
        assert second["preferences_kept"] is True
        prefs, user_set = prefs_of(conn, second["profile_id"])
        assert user_set == 1
        for key, value in PREFS.items():
            assert prefs[key] == value
        assert (
            c.get(f"/p/{second['profile_id']}").text.count("A new resume keeps the preferences you set.") == 1
        )


def test_untouched_preferences_are_suggested_again_from_the_new_resume(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        upload(c)
        assert "We'll suggest preferences from the new one." in c.get("/start").text
        second = upload(c, OTHER)
        assert second["preferences_kept"] is False
        assert prefs_of(db(c), second["profile_id"])[1] == 0


def test_a_different_guest_upload_waits_for_a_choice_at_sign_in(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        pid, gpid, report, location = held_sign_in(c, tok_a)
        assert location == "/resume/choose?next=/applications"
        assert c.cookies.get("jl_held")
        assert user_profiles(conn) == [pid]  # nothing replaced
        page = c.get(location)
        assert page.status_code == 200
        assert "Which resume should your account keep?" in page.text
        assert page.text.count('name="keep" value="upload"') == 1 and 'name="keep" value="saved"' in page.text
        assert "Preferences you set" in page.text
        assert report in report_ids(conn) and gpid in [r[0] for r in conn.execute("SELECT id FROM profiles")]


def test_keeping_the_saved_resume_deletes_the_upload(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        pid, gpid, report, location = held_sign_in(c, tok_a)
        r = c.post("/resume/choose", data={"keep": "saved", "next": "/applications"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/applications"
        assert not c.cookies.get("jl_held")
        assert user_profiles(conn) == [pid]
        assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (gpid,)).fetchone()[0] == 0
        assert report not in report_ids(conn)
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id IS NULL").fetchone()[0] == 0
        assert c.get("/resume/choose", follow_redirects=False).headers["location"] == "/"


def test_using_the_upload_replaces_the_account_resume_and_keeps_account_preferences(
    tmp_path,
    monkeypatch,
    fake,  # noqa: F811
):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        pid, gpid, report, location = held_sign_in(c, tok_a)
        tok_b = c.cookies.get("jl_sid")
        r = c.post("/resume/choose", data={"keep": "upload", "next": "/applications"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/p/{gpid}/feed"
        assert user_profiles(conn) == [gpid]
        prefs, user_set = prefs_of(conn, gpid)
        assert user_set == 1 and prefs["salary_floor"] == PREFS["salary_floor"]
        assert report in report_ids(conn)
        for tok in (tok_a, tok_b):
            assert profile_store.latest_profile_id(conn, token_hash(tok)) == gpid
        use(c, tok_a)
        assert c.get(f"/fit/{report}").status_code == 200


def test_the_same_file_at_sign_in_needs_no_choice(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        tok_a = device_sign_in(c, None)
        use(c, tok_a)
        upload(c)
        use(c, None)
        upload(c)  # the same resume again, as a guest
        r = sign_in(c, "google", next_="/applications")
        assert r.headers["location"] == "/applications" and not c.cookies.get("jl_held")


def test_delete_my_data_takes_a_held_upload_too(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        tok_a = device_sign_in(c, None)
        _pid, gpid, _report, _location = held_sign_in(c, tok_a)
        r = c.delete("/api/me")
        assert r.status_code == 200
        assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
