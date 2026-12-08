"""Tests for guest trial attempts and site-wide daily AI budget (INBOX 2026-10-30).

Specs:
1. Guests (no account): 3 AI deep checks and 3 AI resume reads per UTC day,
   counted per guest session AND per client IP (main.client_ip, so clearing cookies
   doesn't reset it). Signed-in users: no per-user limit.
2. Site-wide daily AI budget (config, e.g. JOBLENS_LLM_DAILY_CALLS, default 600 calls)
   shared by everyone. When spent or every free model in cooldown, all AI features
   fall back to normal non-AI match score with a clear note; nothing errors.
   The resume falls back to the rules parser.
3. Remove omniroute from JobLens's default LLM chain (Gemini + OpenRouter :free only).
4. UI: when a guest hits the limit, show "You've used today's 3 free AI checks. Sign in (free) for unlimited, or come back tomorrow. The match score below still works." with the sign-in buttons. Show remaining tries near the Deep check button for guests.
5. Tests for counters (guest session, IP, signed-in bypass, global cap, UTC reset).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from joblens.auth import store as auth_store
from joblens.db import connect, migrate
from joblens.llm import LLMClient, _cool, reset_cooldowns
from joblens.trial import (
    check_global_budget,
    check_guest_trial,
    get_global_ai_calls,
    get_guest_usage,
    purge_old_usage,
    record_global_ai_call,
    record_guest_trial,
)
from tests.test_rerank_flow import RESUME, FakeGemini, poll_done

pytest_plugins = ["tests.test_rerank_flow"]


def _mem_db() -> sqlite3.Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


def test_counters_guest_session():
    conn = _mem_db()
    sid = "sess_guest_1"
    ip = "192.168.1.100"

    # Initially 3 remaining
    allowed, rem = check_guest_trial(conn, "deep_check", sid, ip)
    assert allowed is True
    assert rem == 3

    # Use 1
    record_guest_trial(conn, "deep_check", sid, ip)
    allowed, rem = check_guest_trial(conn, "deep_check", sid, ip)
    assert allowed is True
    assert rem == 2

    # Use 2 more
    record_guest_trial(conn, "deep_check", sid, ip)
    record_guest_trial(conn, "deep_check", sid, ip)
    allowed, rem = check_guest_trial(conn, "deep_check", sid, ip)
    assert allowed is False
    assert rem == 0


def test_counters_client_ip_persists_after_cookie_clearing():
    conn = _mem_db()
    ip = "203.0.113.42"

    # Guest 1 on this IP uses all 3 attempts
    record_guest_trial(conn, "resume_read", "session_A", ip)
    record_guest_trial(conn, "resume_read", "session_A", ip)
    record_guest_trial(conn, "resume_read", "session_A", ip)

    # DR-038: another guest (or the same one after clearing cookies) on this IP still has their own 3
    allowed, rem = check_guest_trial(conn, "resume_read", "session_B", ip)
    assert allowed is True
    assert rem == 3

    # ... until the IP backstop: 10 a day per IP, whatever the sessions
    for i in range(7):
        record_guest_trial(conn, "resume_read", f"session_{i}", ip)
    allowed, rem = check_guest_trial(conn, "resume_read", "session_new", ip)
    assert allowed is False
    assert rem == 0
    used, rem = get_guest_usage(conn, "resume_read", "session_new", ip)
    assert (used, rem) == (3, 0)


def test_counters_session_limit_is_three_on_a_fresh_ip():
    conn = _mem_db()
    for _ in range(3):
        record_guest_trial(conn, "deep_check", "sess_one", "203.0.113.7")
    allowed, rem = check_guest_trial(conn, "deep_check", "sess_one", "203.0.113.99")
    assert allowed is False
    assert rem == 0


def test_counters_utc_reset():
    conn = _mem_db()
    sid = "sess_day1"
    ip = "198.51.100.1"

    day1 = datetime(2026, 10, 30, 22, 0, 0, tzinfo=UTC)
    day2 = datetime(2026, 10, 31, 0, 1, 0, tzinfo=UTC)

    # Exhaust limit on day 1
    for _ in range(3):
        record_guest_trial(conn, "deep_check", sid, ip, now=day1)

    allowed, rem = check_guest_trial(conn, "deep_check", sid, ip, now=day1)
    assert allowed is False
    assert rem == 0

    # Advance to day 2 (UTC day rollover)
    allowed, rem = check_guest_trial(conn, "deep_check", sid, ip, now=day2)
    assert allowed is True
    assert rem == 3


def test_global_ai_daily_budget():
    conn = _mem_db()
    cap = 5

    assert check_global_budget(conn, daily_cap=cap) is True
    assert get_global_ai_calls(conn) == 0

    for _ in range(4):
        record_global_ai_call(conn)
    assert check_global_budget(conn, daily_cap=cap) is True
    assert get_global_ai_calls(conn) == 4

    record_global_ai_call(conn)
    assert get_global_ai_calls(conn) == 5
    assert check_global_budget(conn, daily_cap=cap) is False


def test_purge_old_usage():
    conn = _mem_db()
    now = datetime(2026, 10, 30, 12, 0, 0, tzinfo=UTC)
    old = now - timedelta(days=10)

    record_guest_trial(conn, "deep_check", "s_old", "1.1.1.1", now=old)
    record_guest_trial(conn, "deep_check", "s_now", "1.1.1.2", now=now)

    purged = purge_old_usage(conn, keep_days=7, now=now)
    assert purged >= 2  # old session and old ip rows deleted

    # Current usage survives
    used, rem = get_guest_usage(conn, "deep_check", "s_now", "1.1.1.2", now=now)
    assert used == 1


def test_default_models_has_no_omniroute():
    from joblens.llm import DEFAULT_MODELS

    assert (
        "omniroute" not in DEFAULT_MODELS
    )  # Saumya 2026-11-03: AI stays on free Gemini keys, never Hermes's gateway
    # Saumya 2026-12-04: Nemotron only, from NVIDIA's free API Catalog; no OpenRouter, no Gemini in the default chain.
    assert all(e.startswith("nvidia:nvidia/nemotron") for e in DEFAULT_MODELS.split(","))
    assert "openrouter" not in DEFAULT_MODELS and "gemini" not in DEFAULT_MODELS


def test_all_cooling_method():
    reset_cooldowns()
    client = LLMClient("gemini:model-a", keys={"gemini": "key123"})
    assert client.all_cooling() is False

    _cool("gemini:model-a", 3600.0, time.monotonic())
    assert client.all_cooling() is True
    reset_cooldowns()


def test_guest_deep_check_limit_and_fallback(env):
    make_client, db = env
    # Google and GitHub configured, LinkedIn not: the limit message offers only working sign-in buttons.
    client, token, pid = make_client(
        FakeGemini(),
        JOBLENS_GOOGLE_CLIENT_ID="gid",
        JOBLENS_GOOGLE_CLIENT_SECRET="gsecret",
        JOBLENS_GITHUB_CLIENT_ID="hid",
        JOBLENS_GITHUB_CLIENT_SECRET="hsecret",
    )

    # Initial feed page shows 3 free checks left today
    page = client.get(f"/p/{pid}/feed")
    assert page.status_code == 200
    assert "3 of 3 free deep checks left today" in page.text

    # Run check 1
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "done"

    page = client.get(f"/p/{pid}/feed")
    assert "2 of 3 free deep checks left today" in page.text

    # Run check 2
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "done"

    page = client.get(f"/p/{pid}/feed")
    assert "1 of 3 free deep checks left today" in page.text

    # Run check 3
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "done"

    # Guest exhausted: check 4
    page = client.get(f"/p/{pid}/feed")
    assert "You've used today's 3 free deep checks." in page.text
    assert "/auth/login/google" in page.text
    assert "/auth/login/github" in page.text
    assert "/auth/login/linkedin" not in page.text  # disabled provider: no dead button

    # Check 4 via API falls back gracefully without error
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "fallback"
    for it in res["items"]:
        assert it["fit"]["source"] == "fallback"
        assert it["fit"]["note"] == "guest limit reached"


def test_signed_in_bypasses_guest_trial_limit(env):
    make_client, db = env
    client, token, pid = make_client(FakeGemini())

    # Pre-record 3 guest uses
    conn = client.app.state.db
    record_guest_trial(conn, "deep_check", "sid_other", "testclient")
    record_guest_trial(conn, "deep_check", "sid_other", "testclient")
    record_guest_trial(conn, "deep_check", "sid_other", "testclient")

    # Sign in user 42
    cur_sid = auth_store.session_for_token(conn, token)
    conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (42, 'test@example.com')")
    conn.execute("UPDATE sessions SET user_id = 42 WHERE id = ?", (cur_sid,))

    # Feed page should not show guest limit warning
    page = client.get(f"/p/{pid}/feed")
    assert "You've used today's 3 free deep checks." not in page.text
    assert "free deep checks left today" not in page.text

    # POST rerank succeeds normally with LLM
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "done"


def test_site_budget_exhaustion_falls_back(env):
    make_client, db = env
    client, token, pid = make_client(FakeGemini(), JOBLENS_LLM_DAILY_CALLS=2)

    conn = client.app.state.db
    record_global_ai_call(conn, count=2)

    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "fallback"
    for it in res["items"]:
        assert it["fit"]["source"] == "fallback"
        assert it["fit"]["note"] == "daily budget reached"


def test_all_models_in_cooldown_falls_back(env):
    reset_cooldowns()
    make_client, db = env
    client, token, pid = make_client(FakeGemini())

    _cool("gemini:fake-model", 3600.0, time.monotonic())

    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    res = poll_done(client, pid)
    assert res["status"] == "fallback"
    for it in res["items"]:
        assert it["fit"]["source"] == "fallback"
        assert it["fit"]["note"] == "all models in cooldown"
    reset_cooldowns()


def _deep_check_rows(conn) -> list[tuple]:
    return [
        tuple(r)
        for r in conn.execute(
            "SELECT entity_type, entity_id, count FROM ai_usage WHERE kind = 'deep_check' ORDER BY entity_type"
        )
    ]


@pytest.mark.parametrize("cause", ["budget", "cooldown"])
def test_guest_is_not_charged_when_the_ai_cannot_run(env, cause):
    """RA-14 (DR-016): with the site budget spent or every model cooling down, a guest's deep check falls back and
    the guest's trial counters (ai_usage, kind deep_check, per session and per IP) are left exactly as they were,
    so the bar's "this check wasn't counted" is true and the meter still shows 3 of 3."""
    reset_cooldowns()
    make_client, _db = env
    extra = {"JOBLENS_LLM_DAILY_CALLS": 2} if cause == "budget" else {}
    client, token, pid = make_client(FakeGemini(), **extra)
    conn = client.app.state.db
    if cause == "budget":
        record_global_ai_call(conn, count=2)
    else:
        _cool("gemini:fake-model", 3600.0, time.monotonic())
    sid = auth_store.session_for_token(conn, token)
    before = _deep_check_rows(conn)

    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    assert poll_done(client, pid)["status"] == "fallback"

    assert _deep_check_rows(conn) == before == []
    assert get_guest_usage(conn, "deep_check", sid, "testclient") == (0, 3)
    page = client.get(f"/p/{pid}/feed")
    assert "this check wasn't counted" in page.text
    assert "3 of 3 free deep checks left today" in page.text
    reset_cooldowns()


@pytest.mark.parametrize("cause", ["kill_switch", "opted_out"])
def test_guest_is_not_charged_when_the_ai_step_is_off(env, cause):
    """RA-14: the AI kill switch or a profile that opted out of the AI step can't run the AI either; no charge."""
    make_client, _db = env
    if cause == "kill_switch":
        client, token, pid = make_client(FakeGemini(), JOBLENS_LLM_ENABLED=False)
    else:
        client, token, pid = make_client(FakeGemini(), use_llm=False)
    conn = client.app.state.db
    r = client.post(f"/api/feed/{pid}/rerank")
    assert r.status_code == 202
    assert poll_done(client, pid)["status"] == "fallback"
    assert _deep_check_rows(conn) == []


def test_guest_is_still_charged_when_the_ai_runs(env):
    """RA-14 guard: the reorder must not make real deep checks free; one AI run costs the guest one check."""
    make_client, _db = env
    client, token, pid = make_client(FakeGemini())
    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, token)
    client.post(f"/api/feed/{pid}/rerank")
    assert poll_done(client, pid)["status"] == "done"
    assert get_guest_usage(conn, "deep_check", sid, "testclient") == (1, 2)


def test_resume_upload_guest_trial_limit_and_rules_fallback(env):
    make_client, db = env
    client, token, pid = make_client(FakeGemini())

    files = {"file": ("resume.txt", RESUME.encode(), "text/plain")}

    # Clear prior usage
    conn = client.app.state.db
    conn.execute("DELETE FROM ai_usage WHERE kind = 'resume_read'")

    # Upload 1
    r1 = client.post("/api/profile", files=files)
    assert r1.status_code == 201
    assert r1.json()["llm"] == "pending"

    # Upload 2
    r2 = client.post("/api/profile", files=files)
    assert r2.status_code == 201
    assert r2.json()["llm"] == "pending"

    # Upload 3
    r3 = client.post("/api/profile", files=files)
    assert r3.status_code == 201
    assert r3.json()["llm"] == "pending"

    # Upload 4 -> guest limit reached!
    r4 = client.post("/api/profile", files=files)
    assert r4.status_code == 201
    # LLM is disabled, rules profile created, nothing errors
    assert r4.json()["llm"] == "disabled"
    assert r4.json()["status"] == "rules"
    assert "profile" in r4.json()


def test_guest_trial_is_counted_once_for_a_double_start(env):
    """Batch-1 follow-up: a guest's trial is recorded only when a deep-check job actually starts. A second start
    while the first is still running is refused (started: false) and leaves the counters alone."""
    reset_cooldowns()
    make_client, _db = env
    gate = threading.Event()
    client, token, pid = make_client(FakeGemini(gate))
    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, token)
    try:
        assert client.post(f"/api/feed/{pid}/rerank").json()["started"] is True
        second = client.post(f"/api/feed/{pid}/rerank")
        assert second.status_code == 202 and second.json()["started"] is False
    finally:
        gate.set()
    poll_done(client, pid)
    assert check_guest_trial(conn, "deep_check", sid, "testclient") == (True, 2)


def test_guest_trial_is_not_counted_when_every_rerank_slot_is_busy(env, monkeypatch):
    """Batch-1 follow-up: a start refused with 429 (too many reranks running) costs the guest nothing."""
    from joblens.match import rerank_jobs

    reset_cooldowns()
    make_client, _db = env
    client, token, pid = make_client(FakeGemini())
    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, token)

    def busy(*a, **k):
        raise rerank_jobs.Busy()

    monkeypatch.setattr(rerank_jobs, "start", busy)
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 429
    assert check_guest_trial(conn, "deep_check", sid, "testclient") == (True, 3)
