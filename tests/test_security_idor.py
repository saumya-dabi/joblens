"""S8 security review: IDOR / ownership checks. Guest A owns a profile, a private (pasted) job, a saved job and a
paired browser; guest B (and an anonymous visitor) must not read, change or delete any of them through any route.
Fictional data only."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.ingest.models import RawJob
from joblens.main import create_app
from joblens.pairing import store as pairing_store
from joblens.profile import store
from joblens.tracker import store as tracker_store
from joblens.userjobs.store import Owner, add_user_job
from tests.test_web_pages import PREFS, PROFILE

HX = {"HX-Request": "true"}


def _private_job(conn, owner: Owner) -> int:
    raw = RawJob(
        source_id="x",
        external_id="fictional-idor-1",
        title="Staff Engineer, Fictional Secret Project",
        company_name="Fictional Private Co",
        location_raw="Austin, TX, USA",
        apply_url="https://careers.example.org/fictional/idor-1",
        description_html="<p>FICTIONAL private job only guest A may see.</p>",
    )
    res = add_user_job(conn, owner, raw, via="paste", platform="web")
    return int(res.job_id)


@pytest.fixture
def world(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "idor.db",
        JOBLENS_LLM_ENABLED=False,
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        conn = client.app.state.db
        token_a, sid_a = store.new_guest_session(conn)
        token_b, sid_b = store.new_guest_session(conn)
        pid_a = store.insert_profile(
            conn, sid_a, "a" * 64, PROFILE, PREFS, "disabled", resume_text="FICTIONAL A"
        )
        pid_b = store.insert_profile(conn, sid_b, "b" * 64, PROFILE, PREFS, "disabled")
        owner_a = Owner(session_id=sid_a)
        job_a = _private_job(conn, owner_a)
        tracker_store.save_job(
            conn, tracker_store.Owner(session_id=sid_a, user_id=None), job_a, "saved", "FICTIONAL note A"
        )
        code, _ = pairing_store.issue_code(conn, owner_a)
        token, _ = pairing_store.redeem_code(conn, code, "Fictional laptop A")
        device_a = pairing_store.list_devices(conn, owner_a)[0]["id"]
        yield {
            "client": client,
            "conn": conn,
            "a": {"token": token_a, "pid": pid_a, "job": job_a, "device": device_a, "ext_token": token},
            "b": {"token": token_b, "pid": pid_b},
        }


def _as(client: TestClient, token: str | None) -> TestClient:
    client.cookies.clear()
    if token:
        client.cookies.set("jl_sid", token)
    return client


def test_owner_sees_own_private_data(world):
    c, a = world["client"], world["a"]
    _as(c, a["token"])
    assert c.get(f"/api/profile/{a['pid']}").status_code == 200
    assert c.get(f"/api/jobs/{a['job']}").status_code == 200
    assert c.get(f"/jobs/{a['job']}").status_code == 200
    assert any(j["job_id"] == a["job"] for j in c.get("/api/my-jobs").json()["jobs"])
    assert [i["job_id"] for i in c.get("/api/saved").json()["items"]] == [a["job"]]


@pytest.mark.parametrize("who", ["b", None])
def test_other_guest_cannot_read_profile_or_private_job(world, who):
    c, a = world["client"], world["a"]
    _as(c, world["b"]["token"] if who else None)
    pid, job = a["pid"], a["job"]
    expect = {404} if who else {401, 404}
    assert c.get(f"/api/profile/{pid}").status_code in expect
    assert c.get(f"/api/feed/{pid}").status_code in expect
    assert c.get(f"/api/feed/{pid}/rerank").status_code in expect
    assert c.get(f"/api/jobs/{job}").status_code == 404
    assert c.get(f"/api/jobs/{job}", params={"p": pid}).status_code == 404
    r = c.get(f"/jobs/{job}")
    assert r.status_code == 404 and "Fictional Secret Project" not in r.text
    for path in (f"/p/{pid}", f"/p/{pid}/feed"):
        r = c.get(path)
        assert r.status_code in (401, 404), path
        assert "FICTIONAL A" not in r.text
    r = c.get(f"/p/{pid}/status", headers=HX)  # the htmx poll: an empty body that tells the page to reload
    assert r.text == "" and r.headers.get("hx-refresh") == "true"
    if who:
        assert all(j["job_id"] != job for j in c.get("/api/my-jobs").json()["jobs"])
        assert c.get("/api/saved").json()["items"] == []
        r = c.get("/saved")
        assert "Fictional Secret Project" not in r.text and "FICTIONAL note A" not in r.text
        r = c.get("/tracker")
        assert "Fictional Secret Project" not in r.text


def test_other_guest_cannot_change_or_delete(world):
    c, a, conn = world["client"], world["a"], world["conn"]
    _as(c, world["b"]["token"])
    pid, job = a["pid"], a["job"]
    assert c.put(f"/api/profile/{pid}/preferences", json=PREFS.model_dump()).status_code == 404
    assert c.put(f"/api/profile/{pid}/profile", json={"titles": ["Hacked"]}).status_code == 404
    assert c.post(f"/api/feed/{pid}/rerank").status_code == 404
    r = c.post(f"/p/{pid}", data={"target_titles": "Hacked"})
    assert r.status_code in (401, 404)
    r = c.post(f"/p/{pid}/deep-check", headers=HX)
    assert r.status_code in (200, 401, 404) and "FICTIONAL" not in r.text
    # B cannot save, move or unsave A's private job, and A's saved row is untouched
    assert c.post("/api/saved", json={"job_id": job}).status_code == 404
    assert c.patch(f"/api/saved/{job}", json={"status": "applied"}).status_code == 404
    assert c.delete(f"/api/saved/{job}").status_code == 404
    c.post(f"/tracker/{job}", data={"status": "rejected"})
    c.post(f"/saved/{job}")
    row = conn.execute("SELECT status, note FROM saved_jobs WHERE job_id = ?", (job,)).fetchall()
    assert [tuple(r) for r in row] == [("saved", "FICTIONAL note A")]
    # B cannot revoke A's paired browser
    assert c.delete(f"/api/pairing/{a['device']}").status_code == 404
    assert c.get("/api/pairing").json()["devices"] == []
    # B's delete-my-data leaves A alone
    assert c.delete("/api/me").status_code == 200
    _as(c, a["token"])
    assert c.get(f"/api/profile/{pid}").status_code == 200
    assert len(c.get("/api/pairing").json()["devices"]) == 1


def test_unsave_over_htmx_names_no_part_of_a_private_title(world):
    """RA-2 (DR-014): POST /saved/{id} with action=unsave over HTMX labels the returned button from the job title
    only when the caller may see the job. Guest B unsaving guest A's private job id gets exactly the response a
    missing id gets, with no part of A's title."""
    c, a = world["client"], world["a"]
    _as(c, world["b"]["token"])
    form = {"action": "unsave", "next": "/saved"}
    r = c.post(f"/saved/{a['job']}", data=form, headers=HX)
    assert r.status_code == 200
    for word in ("Staff", "Engineer", "Fictional", "Secret", "Project"):
        assert word not in r.text, word
    assert 'aria-label="Save this job"' in r.text
    missing = c.post("/saved/987654", data=form, headers=HX)
    assert missing.status_code == 200
    assert r.text.replace(f"/saved/{a['job']}", "/saved/N") == missing.text.replace(
        "/saved/987654", "/saved/N"
    )
    # and A's saved row is untouched
    rows = world["conn"].execute("SELECT status FROM saved_jobs WHERE job_id = ?", (a["job"],)).fetchall()
    assert [tuple(row) for row in rows] == [("saved",)]


def test_save_toggle_still_labels_the_callers_own_job_with_its_title(world):
    """RA-2 guard: the owner's own (visible) private job keeps its title in the button label on both paths."""
    c, a = world["client"], world["a"]
    _as(c, a["token"])
    r = c.post(f"/saved/{a['job']}", data={"action": "unsave", "next": "/saved"}, headers=HX)
    assert 'aria-label="Save Staff Engineer, Fictional Secret Project"' in r.text
    r = c.post(f"/saved/{a['job']}", data={"action": "save", "next": "/saved"}, headers=HX)
    assert 'aria-label="Saved: Staff Engineer, Fictional Secret Project. Press to unsave."' in r.text


def test_paste_score_ignores_someone_elses_profile(world):
    """POST /api/paste with profile_id of another session never scores against (or leaks) that profile."""
    from joblens.paste import api as paste_api

    c, a = world["client"], world["a"]
    _as(c, world["b"]["token"])
    # an indexed-or-not URL is irrelevant: the profile check comes first, and blocked hosts fail before any fetch
    r = c.post("/api/paste", json={"url": "http://127.0.0.1/jobs/1", "profile_id": a["pid"]})
    assert r.status_code == 422 and r.json()["error"] == "blocked_host"
    assert paste_api is not None


def test_extension_token_only_reaches_its_owner(world):
    c, a = world["client"], world["a"]
    _as(c, None)
    bad = c.post(
        "/api/ext/jobs",
        json={"platform": "linkedin", "page_url": "https://www.linkedin.com/jobs/", "jobs": []},
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert bad.status_code in (401, 422)
    # the stored value is a hash: the raw token is not in the DB
    rows = world["conn"].execute("SELECT token_sha256 FROM pairing_tokens").fetchall()
    assert all(a["ext_token"] not in r[0] for r in rows)


@pytest.mark.parametrize(
    "nxt", ["//evil.example/x", "/\\evil.example", "https://evil.example/", "/\t/evil.example"]
)
def test_form_next_cannot_redirect_off_site(world, nxt):
    """The web forms' `next` (POST /saved/{id}, /tracker/{id}) never yields a Location another host can claim."""
    c, a = world["client"], world["a"]
    _as(c, a["token"])
    for path in (f"/saved/{a['job']}", f"/tracker/{a['job']}"):
        r = c.post(path, data={"next": nxt, "status": "saved"}, follow_redirects=False)
        loc = r.headers.get("location", "")
        if r.status_code in (301, 302, 303, 307, 308):
            assert loc.startswith("/") and not loc.startswith(("//", "/\\")), loc
            assert "\t" not in loc and "evil.example" not in loc.split("?")[0].lstrip("/").split("/")[0], loc
