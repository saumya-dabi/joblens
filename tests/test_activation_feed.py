"""Activation lane B (DR-026, rulings R2/R3): an upload lands on the feed, and the first fit check of the top 10
starts by itself when the AI step can actually run, through the "Fit check top 10" button's own code path (one
guest trial, charged only when the job starts). The guest "Keep this feed" invitation waits for the first checked
scores.

The AI is a fake Gemini over httpx.MockTransport (tests.test_rerank_flow.FakeGemini): no network, no real keys.
Resumes are the fictional spike files. One test drives real Chromium against a loopback server.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens import llm as llm_mod
from joblens.config import Settings
from joblens.llm import LLMClient
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import rerank_jobs
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.profile import api as profile_api
from joblens.profile import store
from joblens.trial import GUEST_DAILY_LIMIT, get_guest_usage, record_guest_trial
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db
from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture
from tests.test_rerank_flow import FakeGemini
from tests.test_v3_feed import _live

ROOT = Path(__file__).resolve().parents[1]
RESUME = ROOT / "spikes" / "003-resume-parsing" / "resumes" / "r02_product_manager.txt"
HX = {"HX-Request": "true"}
STARTED = "fit check auto-started"
BUTTON = "Fit check top 10"
BAR_STATE = re.compile(r'class="deepbar deep deep-(\w+)')


class SlowGemini(FakeGemini):
    """FakeGemini with a little latency per call, so a browser sees the bar's running state."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        time.sleep(0.15)
        return super().__call__(request)


@pytest.fixture
def act(tmp_path, monkeypatch):
    """make(fake, **settings) -> a TestClient with no session yet, on a synthetic index, with the AI enabled through
    the fake (both the Depends dependency and the web routes' direct profile_api.get_llm_client calls)."""
    db = tmp_path / "act.db"
    make_db(db).close()
    emb = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=emb, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(emb)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    web_stats.clear()
    llm_mod.reset_cooldowns()
    original = profile_api.get_llm_client
    opened: list[TestClient] = []

    def make(fake: FakeGemini, **settings_kw) -> TestClient:
        kw = {"JOBLENS_LLM_ENABLED": True, **settings_kw}
        settings = Settings(PUBLIC_BASE_URL="https://joblens.club", JOBLENS_DB_PATH=db, **kw)

        def fake_client(request=None) -> LLMClient:
            return LLMClient(
                "gemini:fake-model",
                enabled=settings.llm_enabled,
                keys={"gemini": "k"},
                transport=httpx.MockTransport(fake),
            )

        app = create_app(settings)
        app.dependency_overrides[original] = fake_client  # /api/* routes (Depends)
        monkeypatch.setattr(profile_api, "get_llm_client", fake_client)  # web routes call it directly
        client = TestClient(app, base_url="https://testserver")
        client.__enter__()
        opened.append(client)
        return client

    yield make
    assert rerank_jobs.wait_idle(30)
    for c in opened:
        c.__exit__(None, None, None)
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


@contextmanager
def web_logs(caplog):
    """create_app's setup_logging cleared the root handlers (caplog's too): listen on the web logger itself."""
    web_log = logging.getLogger("joblens.web")
    web_log.addHandler(caplog.handler)
    try:
        yield
    finally:
        web_log.removeHandler(caplog.handler)


def upload(client: TestClient, use_llm: str = "1") -> int:
    r = client.post(
        "/start",
        files={"file": (RESUME.name, RESUME.read_bytes(), "text/plain")},
        data={"use_llm": use_llm},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text[:300]
    m = re.fullmatch(r"/p/(\d+)/feed", r.headers["location"])
    assert m, r.headers["location"]
    return int(m.group(1))


def sid_of(client: TestClient) -> str:
    return store.session_for_token(client.app.state.db, client.cookies.get("jl_sid"))


def checks_used(client: TestClient) -> int:
    return get_guest_usage(client.app.state.db, "deep_check", sid_of(client), "testclient")[0]


def first_checks_used(client: TestClient) -> int:
    """DR-044: the automatic first check spends its own free allowance, never one of the guest's fit checks."""
    return get_guest_usage(client.app.state.db, "first_check", sid_of(client), "testclient")[0]


def rerank_row(client: TestClient, pid: int) -> dict | None:
    row = client.app.state.db.execute("SELECT * FROM rerank_jobs WHERE profile_id = ?", (pid,)).fetchone()
    return dict(row) if row else None


def started_lines(caplog) -> list[logging.LogRecord]:
    return [rec for rec in caplog.records if rec.getMessage() == STARTED]


def bar_state(html: str) -> str:
    m = BAR_STATE.search(html)
    assert m, "no deep-check bar"
    return m.group(1)


# ------------------------------------------------------------------------------------------------ upload -> feed


def test_upload_lands_on_the_feed(act):
    client = act(FakeGemini())
    r = client.post(
        "/start",
        files={"file": (RESUME.name, RESUME.read_bytes(), "text/plain")},
        data={"use_llm": "0"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert re.fullmatch(r"/p/\d+/feed", r.headers["location"]), r.headers["location"]
    cookie = ",".join(r.headers.get_list("set-cookie"))
    assert "jl_sid=" in cookie and "HttpOnly" in cookie
    assert client.get(r.headers["location"]).status_code == 200


def test_js_upload_goes_to_the_feed():
    js = (ROOT / "joblens" / "web" / "static" / "app.js").read_text()
    assert (
        'window.location.assign("/p/" + body.profile_id + "/feed" + (body.read_limited ? "?read=rules" : ""))'
        in js
    )
    assert 'window.location.assign("/p/" + body.profile_id);' not in js


def test_start_page_discloses_the_auto_start(act):
    html = act(FakeGemini()).get("/start").text
    help_line = html.split('id="llm-help">', 1)[1].split("</p>", 1)[0]
    assert "The fit check of your top 10 starts when your feed opens, and it is free" in help_line
    # DR-044: the first check costs none of the guest's checks, and the page says so before the file is picked
    assert "your 3 fit checks a day stay for the jobs you choose." in help_line
    assert "nothing leaves JobLens" in help_line  # today's meaning stays
    aside = html.split('id="next-h"', 1)[1].split("</aside>", 1)[0]
    assert "optional fit check" not in aside
    assert "the fit check of your top 10 starts by itself (AI step on)" in aside


# ------------------------------------------------------------------------------------------------ auto-start


def test_first_feed_render_starts_the_deep_check_once(act, caplog):
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")
    assert rerank_row(client, pid) is None and checks_used(client) == 0
    with web_logs(caplog):
        first = client.get(f"/p/{pid}/feed")
        assert first.status_code == 200
        assert rerank_row(client, pid) is not None
        assert checks_used(client) == 0 and first_checks_used(client) == 1  # DR-044: free
        assert bar_state(first.text) in ("queued", "running", "done")
        assert BUTTON not in first.text
        assert rerank_jobs.wait_idle(30)
        second = client.get(f"/p/{pid}/feed")
    assert second.status_code == 200 and bar_state(second.text) == "done"
    assert checks_used(client) == 0 and first_checks_used(client) == 1  # the reload starts nothing
    assert len(started_lines(caplog)) == 1
    assert started_lines(caplog)[0].profile_id == pid


def _ai_off_at_upload(make):
    client = make(FakeGemini())
    return client, upload(client, use_llm="0"), None


def _ai_disabled(make):
    client = make(FakeGemini(), JOBLENS_LLM_ENABLED=False)
    return client, upload(client, use_llm="1"), None


def _out_of_checks(make):
    """DR-044: no auto-start only when the free first check AND the guest's fit checks are spent."""
    client = make(FakeGemini())
    pid = upload(client, use_llm="1")
    record_guest_trial(client.app.state.db, "first_check", sid_of(client), "testclient")
    for _ in range(GUEST_DAILY_LIMIT):
        record_guest_trial(client.app.state.db, "deep_check", sid_of(client), "testclient")
    return client, pid, None


def _demo(make):
    client = make(FakeGemini())
    r = client.get("/demo", follow_redirects=False)
    assert r.status_code == 303
    pid = int(re.fullmatch(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    return client, pid, None


def _htmx(make):
    client = make(FakeGemini())
    return client, upload(client, use_llm="1"), {"headers": {**HX, "HX-Target": "results"}}


def _page_two(make):
    client = make(FakeGemini())
    return client, upload(client, use_llm="1"), {"params": {"offset": 20}}


def _read_only(make):
    """Maintenance mode lets GETs through but no writes: the auto-start must not write either."""
    client = make(FakeGemini())
    pid = upload(client, use_llm="1")
    ro = make(FakeGemini(), JOBLENS_READ_ONLY=True)
    ro.cookies.set("jl_sid", client.cookies.get("jl_sid"))
    return ro, pid, None


@pytest.mark.parametrize(
    "setup",
    [_ai_off_at_upload, _ai_disabled, _out_of_checks, _demo, _htmx, _page_two, _read_only],
    ids=["ai-step-off", "ai-disabled", "out-of-checks", "demo", "htmx", "offset-20", "read-only"],
)
def test_no_auto_start_when_the_ai_step_cannot_run(act, caplog, setup):
    client, pid, req = setup(act)
    before_row = rerank_row(client, pid)
    before_used = checks_used(client)
    with web_logs(caplog):
        r = client.get(f"/p/{pid}/feed", **(req or {}))
    assert r.status_code == 200
    assert rerank_jobs.wait_idle(30)
    assert rerank_row(client, pid) == before_row  # none created (the demo's seeded row, if any, untouched)
    assert checks_used(client) == before_used
    assert not started_lines(caplog)
    if setup is _out_of_checks:
        assert "You've used today's" in r.text  # today's limit bar (it has no start button)
    elif before_row is None:
        assert BUTTON in r.text


def test_an_auto_start_failure_still_renders_the_feed(act, caplog, monkeypatch):
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")

    def boom(*a, **k):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(A, "start_rerank", boom)
    with web_logs(caplog):
        r = client.get(f"/p/{pid}/feed")
    assert r.status_code == 200 and BUTTON in r.text
    assert rerank_row(client, pid) is None and checks_used(client) == 0
    assert any(rec.getMessage() == "fit check auto-start failed" for rec in caplog.records)


LLM_PROFILE = {
    "titles": ["Senior Backend Engineer"],
    "total_years_experience": 10,
    "seniority": "senior",
    "skills": ["SQL"],
    "industries": [],
    "education": [],
    "locations": ["Austin, Texas, US"],
    "links": [],
    "email": None,
    "summary": "Backend-leaning analytics lead.",
}


class ProfileGatedGemini(FakeGemini):
    """FakeGemini whose resume read (the profile prompt) waits for `profile_gate` and answers a profile that ranks the
    feed differently from the rules profile; every other prompt answers at once."""

    def __init__(self) -> None:
        super().__init__()
        self.profile_asked = threading.Event()
        self.profile_gate = threading.Event()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        if "structured candidate profile" not in prompt:
            return super().__call__(request)
        self.profile_asked.set()
        self.profile_gate.wait(20)
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(LLM_PROFILE)}]}}]}
        )


def top_ids(client: TestClient, pid: int, n: int = 10) -> list[int]:
    return [it["job_id"] for it in client.get(f"/api/feed/{pid}", params={"limit": n}).json()["items"]]


def test_auto_started_check_waits_for_the_ai_profile_read(act):
    """Finding 1: the first feed GET arrives while the AI resume read is still pending. The auto-started check waits
    for the merge (polling llm_status) and ranks the top 10 with the merged profile, so the checked set is the top 10
    the feed shows after the merge."""
    fake = ProfileGatedGemini()
    client = act(fake)
    token, _sid = store.new_guest_session(client.app.state.db)
    client.cookies.set("jl_sid", token)  # the upload response (and its cookie) only returns after the merge
    got: list[int] = []
    th = threading.Thread(target=lambda: got.append(upload(client, use_llm="1")))
    th.start()
    try:
        assert fake.profile_asked.wait(20)
        pid = client.app.state.db.execute("SELECT max(id) FROM profiles").fetchone()[0]
        assert (
            client.app.state.db.execute("SELECT llm_status FROM profiles WHERE id = ?", (pid,)).fetchone()[0]
            == "pending"
        )
        assert client.get(f"/p/{pid}/feed").status_code == 200  # auto-starts the check
        assert rerank_row(client, pid) is not None
        rules_top = top_ids(client, pid)
        time.sleep(1.5)
        row = rerank_row(client, pid)
        assert row["status"] == "queued" and json.loads(row["job_ids_json"]) == [], row  # waiting, not ranked
    finally:
        fake.profile_gate.set()
        th.join(30)
    assert got == [pid]
    assert rerank_jobs.wait_idle(40)
    assert (
        client.app.state.db.execute("SELECT llm_status FROM profiles WHERE id = ?", (pid,)).fetchone()[0]
        == "done"
    )
    merged_top = top_ids(client, pid)
    assert merged_top != rules_top  # the merge does change the top 10, so the check below means something
    row = rerank_row(client, pid)
    assert row["status"] in ("done", "partial"), row
    assert json.loads(row["job_ids_json"]) == merged_top


def test_auto_started_check_stops_waiting_for_a_stuck_profile_read(act, monkeypatch):
    """Finding 1, the bound: an AI resume read that never finishes holds the auto-started check for at most
    PROFILE_WAIT_S; then the check ranks with the profile as it stands (rules only) and runs."""
    monkeypatch.setattr(rerank_jobs, "PROFILE_WAIT_S", 0.6)
    monkeypatch.setattr(rerank_jobs, "PROFILE_POLL_S", 0.05)
    fake = ProfileGatedGemini()
    client = act(fake)
    token, _sid = store.new_guest_session(client.app.state.db)
    client.cookies.set("jl_sid", token)
    th = threading.Thread(target=lambda: upload(client, use_llm="1"))
    th.start()
    try:
        assert fake.profile_asked.wait(20)
        pid = client.app.state.db.execute("SELECT max(id) FROM profiles").fetchone()[0]
        t0 = time.monotonic()
        assert client.get(f"/p/{pid}/feed").status_code == 200
        rules_top = top_ids(client, pid)
        assert rerank_jobs.wait_idle(10)
        assert time.monotonic() - t0 < 8
        row = rerank_row(client, pid)
        assert row["status"] in ("done", "partial"), row
        assert json.loads(row["job_ids_json"]) == rules_top
        assert (
            client.app.state.db.execute("SELECT llm_status FROM profiles WHERE id = ?", (pid,)).fetchone()[0]
            == "pending"
        )
    finally:
        fake.profile_gate.set()
        th.join(30)


def test_two_concurrent_first_renders_start_one_check(act, caplog, monkeypatch):
    """Finding 2: two full GETs of a fresh feed at once. Request B passes the "no rerank_jobs row" check before A
    inserts the row and reaches start only after A's job has finished; the auto-start lock makes B wait and see the
    row instead, so there is one check, one guest trial and one "fit check auto-started" record."""
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")
    original = A._ai_step_runs
    arrivals: list[int] = []
    both = threading.Event()
    mu = threading.Lock()
    seen = threading.local()

    def racing(db, profile_id, llm):
        # Only a request's first call is the auto-start helper's; start_rerank asks again (charge_trial) and passes.
        if getattr(seen, "called", False):
            return original(db, profile_id, llm)
        seen.called = True
        with mu:
            arrivals.append(1)
            n = len(arrivals)
        if n == 2:
            both.set()
        both.wait(1.0)  # without the lock both requests are here at once
        if n == 2:  # B: go on only after A's check has finished (the window the review describes)
            end = time.time() + 20
            while time.time() < end:
                r = rerank_row(client, pid)
                if r and r["status"] not in rerank_jobs.ACTIVE and not rerank_jobs.is_active(pid):
                    break
                time.sleep(0.05)
        return original(db, profile_id, llm)

    monkeypatch.setattr(A, "_ai_step_runs", racing)
    codes: list[int] = []
    with web_logs(caplog):
        threads = [threading.Thread(target=lambda: codes.append(client.get(f"/p/{pid}/feed").status_code))
                   for _ in range(2)]  # fmt: skip
        for t in threads:
            t.start()
        for t in threads:
            t.join(40)
        assert rerank_jobs.wait_idle(30)
    assert codes == [200, 200]
    n_rows = client.app.state.db.execute(
        "SELECT count(*) FROM rerank_jobs WHERE profile_id = ?", (pid,)
    ).fetchone()[0]
    assert n_rows == 1
    assert checks_used(client) == 0 and first_checks_used(client) == 1  # DR-044: one free first check
    assert len(started_lines(caplog)) == 1


# ------------------------------------------------------------------------------------------------ invitation (R3)


def test_feed_invite_waits_for_the_first_checked_scores(act):
    fake = FakeGemini()
    client = act(fake)
    pid = upload(client, use_llm="1")
    fake.gate = threading.Event()  # the upload's AI read is done; hold the fit check in queued/running
    try:
        first = client.get(f"/p/{pid}/feed")
        assert bar_state(first.text) in ("queued", "running")
        assert "rnote-invite" not in first.text
        assert "jl_notes=feed" not in ",".join(first.headers.get_list("set-cookie"))
    finally:
        fake.gate.set()
    assert rerank_jobs.wait_idle(30)
    assert rerank_row(client, pid)["status"] in ("done", "partial")
    done = client.get(f"/p/{pid}/feed")
    assert "Keep this feed" in done.text and "rnote-invite" in done.text
    assert "jl_notes=feed" in ",".join(done.headers.get_list("set-cookie"))
    assert "rnote-invite" not in client.get(f"/p/{pid}/feed").text  # once


# ------------------------------------------------------------------------------------------------ real browser


HERO_STATE = """(() => {
  const bar = document.getElementById('deep-check');
  return { path: location.pathname,
           bar: bar ? bar.className : '',
           checked: document.querySelectorAll('#job-list .onescore-state.is-checked').length,
           tokens: [...document.querySelectorAll('#job-list .ev-line .tok')].map(t => t.textContent).slice(0, 3),
           dialog: !!document.querySelector('dialog[open]'),
           invite: !!document.querySelector('.rnote-invite') };
})()"""


def test_hero_upload_shows_checked_cards_without_a_click(act, chrome):  # noqa: F811
    """From the landing hero, choosing a TXT resume lands on the feed; checked scores with [L..] citations appear
    within 20 s with no further click, and neither the sign-in popup nor the invitation shows while the check runs."""
    client = act(SlowGemini())
    server, th, base = _live(client.app)
    try:
        chrome.call(
            "Emulation.setDeviceMetricsOverride", width=1280, height=900, deviceScaleFactor=1, mobile=False
        )
        chrome.nav(base + "/")
        chrome.wait("document.querySelector('#hero-upload input[type=file]')", 20)
        chrome.set_file("#hero-upload input[type=file]", str(RESUME))
        chrome.wait("/^\\/p\\/\\d+\\/feed$/.test(location.pathname)", 30)
        chrome.wait("document.getElementById('deep-check')", 20)
        end = time.time() + 20
        seen_running = False
        state: dict = {}
        while time.time() < end:
            state = chrome.eval(HERO_STATE)
            running = "deep-queued" in state["bar"] or "deep-running" in state["bar"]
            seen_running = seen_running or running
            if running:
                assert not state["dialog"] and not state["invite"], state
            if state["checked"] >= 1 and any(t.startswith("[L") for t in state["tokens"]):
                break
            chrome.pump(0.25)
        assert state["checked"] >= 1, state
        assert any(t.startswith("[L") for t in state["tokens"]), state
        assert seen_running or "deep-done" in state["bar"], state
        assert not state["dialog"], state
        assert not chrome.errors(), chrome.errors()
    finally:
        server.should_exit = True
        th.join(10)


def test_auto_start_tags_its_deep_check_event(act, ph_events):
    """Activation x analytics: the auto-started fit check says so (trigger=auto), so the activation funnel can tell it
    from a click on the bar's button (trigger=button), which keeps the default."""
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")
    assert client.get(f"/p/{pid}/feed").status_code == 200
    assert rerank_jobs.wait_idle(30)
    (ev,) = ph_events.by("deep_check_requested")
    assert ev["properties"]["outcome"] == "started" and ev["properties"]["trigger"] == "auto"

    ph_events.events.clear()
    r = client.post(f"/p/{pid}/deep-check", headers={"HX-Request": "true"})
    assert r.status_code in (200, 202), r.status_code
    assert rerank_jobs.wait_idle(30)
    for ev in ph_events.by("deep_check_requested"):
        assert ev["properties"]["trigger"] == "button"


def test_first_check_is_free_even_with_no_fit_checks_left(act, caplog):
    """DR-044: a guest who spent today's fit checks still gets the automatic first check of a new feed, from its own
    allowance (1 per session); the guest's fit checks stay where they were."""
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")
    for _ in range(GUEST_DAILY_LIMIT):
        record_guest_trial(client.app.state.db, "deep_check", sid_of(client), "testclient")
    with web_logs(caplog):
        r = client.get(f"/p/{pid}/feed")
        assert r.status_code == 200
        assert rerank_row(client, pid) is not None
        assert first_checks_used(client) == 1 and checks_used(client) == GUEST_DAILY_LIMIT
        assert rerank_jobs.wait_idle(30)
    assert len(started_lines(caplog)) == 1
