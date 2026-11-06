"""Whole-branch review fixes (final-review.md I1-I3, I5, M4, M5): crawlers send no events, a 429 flood sends one
`limit_reached` per window, demo work is sent with is_demo true, and analytics-only work (id lookups, HMACs, demo
checks) is skipped while analytics is off and never raises into a handler while it is on. Fictional data only."""

from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from joblens import analytics
from joblens.analytics import client as ph_client
from joblens.analytics import errors, identity
from joblens.auth.security import LIMITS, Limit, RateLimiter
from joblens.config import Settings
from joblens.main import create_app
from joblens.match import rerank_jobs
from joblens.match.jdfit import report as fit_report
from joblens.profile import store
from joblens.tracker import store as tracker_store
from joblens.web import demo as web_demo
from tests.test_jdfit_report import JD, FakeTailorGemini
from tests.test_rerank_flow import (
    PREFS,
    PROFILE,
    RESUME,
    FakeGemini,
    env,  # noqa: F401 - pytest fixture
)

CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
SAME_ORIGIN = {
    "Origin": "https://testserver",
    "Sec-Fetch-Site": "same-origin",
    "Content-Type": "application/json",
}


@pytest.fixture(autouse=True)
def _idle_workers():
    yield
    assert fit_report.wait_idle(30)
    assert rerank_jobs.wait_idle(30)


def _txt(text: str = RESUME) -> dict:
    return {"file": ("resume.txt", text.encode(), "text/plain")}


# ------------------------------------------------------------------------------------------------ I1 crawlers


def test_crawler_job_view_sends_no_event_but_a_browser_does(ph_events, env):  # noqa: F811
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    assert client.get(f"/jobs/1?p={pid}", headers={"User-Agent": GOOGLEBOT}).status_code == 200
    assert ph_events.by("job_viewed") == []
    assert client.get(f"/jobs/1?p={pid}", headers={"User-Agent": CHROME}).status_code == 200
    assert len(ph_events.by("job_viewed")) == 1


def test_track_drops_any_event_from_a_crawler_request(ph_events, env):  # noqa: F811
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    r = client.post(
        "/api/ux", content=json.dumps({"e": "extension_downloaded", "p": {}}),
        headers={**SAME_ORIGIN, "User-Agent": "Bingbot/2.0"},
    )  # fmt: skip
    assert r.status_code == 204
    assert ph_events.events == []


# ------------------------------------------------------------------------------------------------ I2 429 flood


def test_ux_flood_sends_one_limit_reached(tmp_path, ph_events):
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "ux.db", JOBLENS_LLM_ENABLED=False
    )
    body = json.dumps({"e": "extension_downloaded", "p": {}})
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        codes = [c.post("/api/ux", content=body, headers=SAME_ORIGIN).status_code for _ in range(125)]
    assert codes[:120] == [204] * 120 and codes[120:] == [429] * 5
    limits = ph_events.by("limit_reached")
    assert len(limits) == 1, len(limits)
    assert (limits[0]["properties"]["limit"], limits[0]["properties"]["where"]) == ("rate_limit", "ux")


def test_first_refusal_is_reported_once_per_window():
    now = [1000.0]
    rl = RateLimiter(clock=lambda: now[0])
    lim = Limit("t", frozenset({"POST"}), LIMITS[0].pattern, 1, 10.0)
    assert rl.hit(lim, "ip") is None
    assert rl.hit(lim, "ip") is not None and rl.first_refusal(lim, "ip") is True
    assert rl.hit(lim, "ip") is not None and rl.first_refusal(lim, "ip") is False
    assert rl.first_refusal(lim, "other-ip") is True  # per client key
    now[0] += 11  # the window rolled
    assert rl.hit(lim, "ip") is None
    assert rl.hit(lim, "ip") is not None and rl.first_refusal(lim, "ip") is True


# ------------------------------------------------------------------------------------------------ I3 is_demo


def test_demo_deep_check_events_are_is_demo(ph_events, env):  # noqa: F811
    make_client, _ = env
    client, token, _ = make_client(FakeGemini())
    conn = client.app.state.db
    sid = store.session_for_token(conn, token)
    demo_pid = store.insert_profile(
        conn, sid, web_demo.demo_sha256(), PROFILE, PREFS, "disabled", resume_text=RESUME, use_llm=True
    )
    assert client.post(f"/api/feed/{demo_pid}/rerank").status_code == 202
    assert rerank_jobs.wait_idle(30)
    (req,) = ph_events.by("deep_check_requested")
    (done,) = ph_events.by("deep_check_completed")
    assert req["properties"]["is_demo"] is True
    assert done["properties"]["is_demo"] is True


def test_normal_deep_check_events_are_not_demo(ph_events, env):  # noqa: F811
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert rerank_jobs.wait_idle(30)
    assert ph_events.by("deep_check_requested")[0]["properties"]["is_demo"] is False
    assert ph_events.by("deep_check_completed")[0]["properties"]["is_demo"] is False


def test_sample_resume_fit_report_is_demo(ph_events, env):  # noqa: F811
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    r = client.post("/check", data={"jd_text": JD, "resume": "sample"}, follow_redirects=False)
    assert r.status_code == 303
    assert fit_report.wait_idle(30)
    (done,) = ph_events.by("fit_report_completed")
    assert done["properties"]["is_demo"] is True
    ph_events.events.clear()
    r = client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    assert fit_report.wait_idle(30)
    (done,) = ph_events.by("fit_report_completed")
    assert done["properties"]["is_demo"] is False


# ------------------------------------------------------------------------------------------------ I5 off = no work


def test_analytics_off_does_no_analytics_work(env, monkeypatch):  # noqa: F811
    assert not analytics.enabled()
    calls: list[str] = []
    for name in ("for_session", "for_profile", "visitor_id", "guest_id", "user_id", "for_request"):
        real = getattr(identity, name)

        def spy(*a, _name=name, _real=real, **k):
            calls.append(_name)
            return _real(*a, **k)

        monkeypatch.setattr(identity, name, spy)
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    r = client.post("/api/profile", files=_txt())
    assert r.status_code == 201
    pid = r.json()["profile_id"]
    assert client.get(f"/p/{pid}/feed").status_code == 200
    assert rerank_jobs.wait_idle(30)
    r = client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    assert fit_report.wait_idle(30)
    assert client.get("/jobs/1").status_code == 200
    client.post("/saved/1", data={"next": f"/p/{pid}/feed"}, headers={"HX-Request": "true"})
    status_reads: list[int] = []
    real_map = tracker_store.saved_status_map
    monkeypatch.setattr(
        tracker_store, "saved_status_map", lambda *a, **k: status_reads.append(1) or real_map(*a, **k)
    )
    assert client.patch("/api/saved/1", json={"status": "applied"}).status_code == 200
    client.post("/tracker/1", data={"status": "interview", "next": "/saved"}, follow_redirects=False)
    assert status_reads == []
    assert calls == []
    assert identity._day_keys == {}


def test_a_raising_id_lookup_never_breaks_a_handler(ph_events, env, monkeypatch):  # noqa: F811
    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    for name in ("for_session", "for_profile", "visitor_id", "guest_id"):
        monkeypatch.setattr(identity, name, broken)
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    r = client.post("/api/profile", files=_txt(), data={"use_llm": "0"})
    assert r.status_code == 201
    pid = r.json()["profile_id"]
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert rerank_jobs.wait_idle(30)
    r = client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
    assert r.status_code == 303
    client.cookies.clear()
    assert client.get("/demo", follow_redirects=False).status_code == 303


# ------------------------------------------------------------------------------------------------ minors


def test_frames_drop_the_sdks_code_variables():
    assert "code_variables" in errors.FRAME_DROP_KEYS


def test_deny_set_is_bounded(monkeypatch):
    analytics.use(None)
    monkeypatch.setattr(ph_client, "DENIED_MAX", 3)
    for i in range(5):
        ph_client.deny(f"g_{i:020d}")
    assert len(ph_client._denied) == 3
    assert not ph_client.is_denied(f"g_{0:020d}") and ph_client.is_denied(f"g_{4:020d}")


def test_deny_entries_expire_after_the_ttl(monkeypatch):
    analytics.use(None)
    now = [5000.0]
    monkeypatch.setattr(ph_client, "_clock", lambda: now[0])
    ph_client.deny("u_" + "a" * 32)
    assert ph_client.is_denied("u_" + "a" * 32)
    now[0] += ph_client.DENIED_TTL_S + 1
    assert not ph_client.is_denied("u_" + "a" * 32)
    analytics.use(None)
