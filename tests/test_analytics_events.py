"""PostHog B3 (spec 2026-11-05 section 6.1): activation, intent and limit events from the handlers and the background
workers, recorded by the fake client (joblens.analytics.testing.Recorder via the `ph_events` fixture).

The LLM is faked over httpx.MockTransport (tests.test_rerank_flow `env`, tests.test_jdfit_report FakeTailorGemini);
the fictional resume and JD carry sentinel strings that must never reach an event. Fictional data only.
"""

from __future__ import annotations

import json
import re

import pytest

from joblens.match import rerank_jobs
from joblens.match.jdfit import report as fit_report
from joblens.profile import api as profile_api
from joblens.trial import record_guest_trial
from tests.test_jdfit_report import JD, FakeTailorGemini
from tests.test_rerank_flow import RESUME, FakeGemini

pytest_plugins = ["tests.test_rerank_flow"]

COMMON = {"app", "release", "signed_in", "is_demo", "internal"}
EMAIL = "alice@example.com"
RESUME_SENTINEL = "ZEBRA-QUOKKA-7731"
JD_SENTINEL = "QUOKKA-PIVOT-555"
NOTE_SENTINEL = "WOMBAT-NOTE-4242"
GUEST = re.compile(r"^g_[0-9a-f]{20}$")
VISITOR = re.compile(r"^v_[0-9a-f]{16}$")


@pytest.fixture(autouse=True)
def _idle_workers():
    yield
    assert fit_report.wait_idle(30)
    assert rerank_jobs.wait_idle(30)


def one(rec, name: str) -> dict:
    found = rec.by(name)
    assert len(found) == 1, (name, [e["event"] for e in rec.events])
    ev = found[0]
    assert set(ev["properties"]) >= COMMON, (name, sorted(ev["properties"]))
    return ev


def txt(text: str = RESUME) -> dict:
    return {"file": ("resume.txt", text.encode(), "text/plain")}


# ------------------------------------------------------------------------------------------------ activation


def test_demo_started_carries_the_visitor_id(ph_events, env):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    client.cookies.clear()  # a first visit: no session yet
    r = client.get("/demo", follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    ev = one(ph_events, "demo_started")
    p = ev["properties"]
    assert GUEST.match(ev["distinct_id"])
    assert VISITOR.match(p["visitor_id"])
    assert p["new_session"] is True and p["replaced_profile"] is False
    assert p["is_demo"] is True and p["signed_in"] is False
    assert p["$process_person_profile"] is False


def test_upload_events(ph_events, env, monkeypatch):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    # POST /start calls profile_api.get_llm_client directly (not through Depends), so the dependency override does not
    # reach it: without this the no-JS upload builds the real chain, which has no keys in the gate env (all_cooling ->
    # 'models_cooling') but does when ~/.hermes/.env is readable. Route it to the same fake as /api/profile.
    fake_client = client.app.dependency_overrides[profile_api.get_llm_client]
    # patched after the app captured its Depends target, so the /api/profile override (keyed by the original) holds
    monkeypatch.setattr(profile_api, "get_llm_client", lambda request=None: fake_client())
    r = client.post("/api/profile", files=txt(), data={"use_llm": "0"})
    assert r.status_code == 201
    p = one(ph_events, "resume_uploaded")["properties"]
    assert (p["file_kind"], p["ai_step"], p["via"], p["new_session"]) == ("txt", "off_by_user", "js", False)

    png = {"file": ("photo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")}
    assert client.post("/api/profile", files=png).status_code == 415
    p = one(ph_events, "resume_upload_failed")["properties"]
    assert (p["reason"], p["status"]) == ("unsupported_type", 415)

    # the no-JS form posts to /start: same handler, via no_js; the AI step runs, then its merge reports back
    ph_events.events.clear()
    r = client.post("/start", files=txt(), follow_redirects=False)
    assert r.status_code == 303
    p = one(ph_events, "resume_uploaded")["properties"]
    assert (p["via"], p["ai_step"]) == ("no_js", "on")
    parsed = one(ph_events, "resume_parsed")
    assert parsed["properties"]["outcome"] in ("hybrid", "failed")
    assert isinstance(parsed["properties"]["seconds"], int | float)
    assert GUEST.match(parsed["distinct_id"]) and parsed["properties"]["$geoip_disable"] is True

    # not multipart: 415 not_multipart
    assert (
        client.post("/api/profile", content=b"x", headers={"content-type": "text/plain"}).status_code == 415
    )
    assert ph_events.by("resume_upload_failed")[-1]["properties"]["reason"] == "not_multipart"


def test_new_session_upload_is_attributed_to_the_new_guest(ph_events, env):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    client.cookies.clear()
    assert client.post("/api/profile", files=txt(), data={"use_llm": "0"}).status_code == 201
    ev = one(ph_events, "resume_uploaded")
    assert GUEST.match(ev["distinct_id"])
    assert ev["properties"]["new_session"] is True and VISITOR.match(ev["properties"]["visitor_id"])


def test_profile_edited_names_fields_only(ph_events, env):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    r = client.post(
        f"/p/{pid}",
        data={"target_titles": "Data Platform Engineer", "salary_floor": "abc", "remote_ok": "1"},
    )
    assert r.status_code == 422
    p = one(ph_events, "profile_edited")["properties"]
    assert p["errors"] == 1 and "salary_floor" in p["fields"]
    ph_events.events.clear()
    r = client.post(f"/p/{pid}", data={"target_titles": "Data Platform Engineer"}, follow_redirects=False)
    assert r.status_code == 303
    p = one(ph_events, "profile_edited")["properties"]
    assert p["errors"] == 0 and "target_titles" in p["fields"]
    assert "Data Platform Engineer" not in json.dumps(ph_events.events)


def test_feed_and_deep_check_events(ph_events, env):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    assert client.get(f"/p/{pid}/feed", params={"remote": "1"}).status_code == 200
    p = one(ph_events, "feed_viewed")["properties"]
    assert (p["trigger"], p["offset"], p["remote"]) == ("page", 0, True)
    assert isinstance(p["results"], int)
    client.get(f"/p/{pid}/feed", params={"offset": 20, "fragment": "more"}, headers={"HX-Request": "true"})
    assert ph_events.by("feed_viewed")[-1]["properties"]["trigger"] == "more"
    client.get(f"/p/{pid}/feed", headers={"HX-Request": "true", "HX-Target": "results"})
    assert ph_events.by("feed_viewed")[-1]["properties"]["trigger"] == "filter"

    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    p = one(ph_events, "deep_check_requested")["properties"]
    assert (p["outcome"], p["ai"], p["top_n"]) == ("started", "on", 3)
    assert rerank_jobs.wait_idle(30)
    done = one(ph_events, "deep_check_completed")
    assert GUEST.match(done["distinct_id"])
    p = done["properties"]
    assert p["status"] == "done" and p["jobs"] == 3 and p["ai_scored"] == 3
    assert isinstance(p["seconds"], int | float) and p["$geoip_disable"] is True


def test_fit_check_events(ph_events, env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    assert client.post("/check", data={"jd_text": "Too short."}).status_code == 422
    assert one(ph_events, "fit_check_failed")["properties"]["reason"] == "too_short"
    assert client.post("/check", data={"jd_text": ""}).status_code == 422
    assert ph_events.by("fit_check_failed")[-1]["properties"]["reason"] == "empty"

    r = client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    p = one(ph_events, "fit_check_started")["properties"]
    assert (p["input"], p["resume_source"], p["ai"], p["jd_chars"], p["new_session"]) == (
        "text", "profile", "on", "<1k", False,
    )  # fmt: skip
    assert fit_report.wait_idle(30)
    done = one(ph_events, "fit_report_completed")
    assert GUEST.match(done["distinct_id"])
    p = done["properties"]
    assert p["status"] in ("done", "partial") and p["tailoring"] in ("llm", "rules")
    assert isinstance(p["score"], int) and isinstance(p["seconds"], int | float)

    ph_events.events.clear()
    r = client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    assert one(ph_events, "fit_check_started")["properties"]["input"] == "job"


def test_job_viewed(ph_events, env):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    assert client.get(f"/jobs/1?p={pid}").status_code == 200
    p = one(ph_events, "job_viewed")["properties"]
    assert (p["job_id"], p["via"], p["fit_state"]) == (1, "page", "estimate")
    assert isinstance(p["score"], int | float)
    assert client.get(f"/jobs/1/pane?p={pid}", headers={"HX-Request": "true"}).status_code == 200
    assert ph_events.by("job_viewed")[-1]["properties"]["via"] == "pane"


def test_save_unsave_and_stage_change(ph_events, env):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    client.post("/saved/1", data={"next": f"/p/{pid}/feed"}, headers={"HX-Request": "true"})
    p = one(ph_events, "job_saved")["properties"]
    assert (p["job_id"], p["from"]) == (1, "feed")
    client.post("/tracker/1", data={"status": "applied", "next": "/saved"}, follow_redirects=False)
    p = one(ph_events, "tracker_stage_changed")["properties"]
    assert (p["from_stage"], p["to_stage"]) == ("saved", "applied")
    client.post("/tracker/1", data={"note": NOTE_SENTINEL, "next": "/saved"}, follow_redirects=False)
    assert one(ph_events, "tracker_note_saved")["properties"]["chars"] == "<100"
    client.post("/saved/1", data={"action": "unsave", "next": "/jobs/1"}, follow_redirects=False)
    assert one(ph_events, "job_unsaved")["properties"]["from"] == "job_page"

    # the JSON API
    ph_events.events.clear()
    assert client.post("/api/saved", json={"job_id": 2}).status_code == 201
    assert one(ph_events, "job_saved")["properties"]["from"] == "api"
    assert client.patch("/api/saved/2", json={"status": "interview"}).status_code == 200
    p = one(ph_events, "tracker_stage_changed")["properties"]
    assert (p["from_stage"], p["to_stage"]) == ("saved", "interview")
    assert client.delete("/api/saved/2").status_code == 200
    assert one(ph_events, "job_unsaved")["properties"]["from"] == "api"
    assert NOTE_SENTINEL not in json.dumps(ph_events.events)


def test_guest_limit_emits_limit_reached(ph_events, env):
    make_client, _ = env
    client, token, pid = make_client(FakeGemini())
    from joblens.profile.store import session_for_token

    sid = session_for_token(client.app.state.db, token)
    for _ in range(3):
        record_guest_trial(client.app.state.db, "deep_check", sid, "testclient")
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    p = one(ph_events, "limit_reached")["properties"]
    assert (p["limit"], p["where"]) == ("guest_deep_checks", "deep_check")
    assert one(ph_events, "deep_check_requested")["properties"]["ai"] == "guest_limit"
    assert rerank_jobs.wait_idle(30)
    assert one(ph_events, "deep_check_completed")["properties"]["status"] == "fallback"


def test_fit_check_over_the_guest_limit_completes_as_fallback(ph_events, env):
    """A fit check that falls back before any worker runs (guest limit, budget, cooling) still reports how it ended:
    fit_report_completed{status: fallback}, like the deep check's fallback run (the health dashboard's fallback share
    and the limit funnel read it). Found live 2026-11-06: the VM's 4th guest fit check sent fit_check_started and
    limit_reached, then nothing."""
    make_client, _ = env
    client, token, _ = make_client(FakeTailorGemini())
    from joblens.profile.store import session_for_token

    sid = session_for_token(client.app.state.db, token)
    for _ in range(3):
        record_guest_trial(client.app.state.db, "deep_check", sid, "testclient")
    r = client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    assert one(ph_events, "fit_check_started")["properties"]["ai"] == "guest_limit"
    done = one(ph_events, "fit_report_completed")
    assert GUEST.match(done["distinct_id"])
    p = done["properties"]
    assert p["status"] == "fallback" and p["tailoring"] == "rules"
    assert p["score"] is None or isinstance(p["score"], int)
    assert p["seconds"] == 0 and p["is_demo"] is False


def test_rate_limit_429_emits_limit_reached(ph_events, env):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    from joblens.auth.security import match_limit

    lim = match_limit("POST", "/check")
    for _ in range(lim.max_hits):
        client.app.state.rate_limiter.hit(lim, "testclient")
    assert client.post("/check", data={"jd_text": JD}).status_code == 429
    p = one(ph_events, "limit_reached")["properties"]
    assert (p["limit"], p["where"]) == ("rate_limit", "deep_check")


def test_no_user_content_in_any_event(ph_events, env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    resume = RESUME + f"\nContact: {EMAIL}\n- {RESUME_SENTINEL} led the revamp of the onboarding funnel.\n"
    r = client.post("/api/profile", files=txt(resume))
    assert r.status_code == 201
    pid = r.json()["profile_id"]
    assert client.get(f"/p/{pid}/feed").status_code == 200
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert rerank_jobs.wait_idle(30)
    jd = JD + f" Reference {JD_SENTINEL}. Apply at {EMAIL}."
    r = client.post("/check", data={"jd_text": jd, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    rid = r.headers["location"].rsplit("/", 1)[1]
    assert fit_report.wait_idle(30)
    client.post("/saved/1", data={"next": f"/p/{pid}/feed"}, headers={"HX-Request": "true"})
    client.post("/tracker/1", data={"note": f"{NOTE_SENTINEL} {EMAIL}", "next": "/saved"})
    client.get(f"/jobs/1?p={pid}")
    names = {e["event"] for e in ph_events.events}
    assert {"resume_uploaded", "resume_parsed", "feed_viewed", "deep_check_requested", "deep_check_completed",
            "fit_check_started", "fit_report_completed", "job_saved", "tracker_note_saved",
            "job_viewed"} <= names  # fmt: skip
    dumped = json.dumps(ph_events.events)
    for secret in (EMAIL, RESUME_SENTINEL, JD_SENTINEL, NOTE_SENTINEL, rid, "led the revamp"):
        assert secret not in dumped, secret
    for e in ph_events.events:
        assert e["event"] not in ("$identify", "$create_alias", "$merge_dangerously")
