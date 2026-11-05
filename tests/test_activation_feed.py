"""Activation lane B (DR-026, rulings R2/R3): an upload lands on the feed, and the first deep check of the top 10
starts by itself when the AI step can actually run, through the "Deep check top 10" button's own code path (one
guest trial, charged only when the job starts). The guest "Keep this feed" invitation waits for the first checked
scores.

The AI is a fake Gemini over httpx.MockTransport (tests.test_rerank_flow.FakeGemini): no network, no real keys.
Resumes are the fictional spike files. One test drives real Chromium against a loopback server.
"""

from __future__ import annotations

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
STARTED = "deep check auto-started"
BUTTON = "Deep check top 10"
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
    assert 'window.location.assign("/p/" + body.profile_id + "/feed")' in js
    assert 'window.location.assign("/p/" + body.profile_id);' not in js


def test_start_page_discloses_the_auto_start(act):
    html = act(FakeGemini()).get("/start").text
    help_line = html.split('id="llm-help">', 1)[1].split("</p>", 1)[0]
    assert "The deep check of your top 10 starts when your feed opens." in help_line
    assert "nothing leaves JobLens" in help_line  # today's meaning stays


# ------------------------------------------------------------------------------------------------ auto-start


def test_first_feed_render_starts_the_deep_check_once(act, caplog):
    client = act(FakeGemini())
    pid = upload(client, use_llm="1")
    assert rerank_row(client, pid) is None and checks_used(client) == 0
    with web_logs(caplog):
        first = client.get(f"/p/{pid}/feed")
        assert first.status_code == 200
        assert rerank_row(client, pid) is not None
        assert checks_used(client) == 1
        assert bar_state(first.text) in ("queued", "running", "done")
        assert BUTTON not in first.text
        assert rerank_jobs.wait_idle(30)
        second = client.get(f"/p/{pid}/feed")
    assert second.status_code == 200 and bar_state(second.text) == "done"
    assert checks_used(client) == 1
    assert len(started_lines(caplog)) == 1
    assert started_lines(caplog)[0].profile_id == pid


def _ai_off_at_upload(make):
    client = make(FakeGemini())
    return client, upload(client, use_llm="0"), None


def _ai_disabled(make):
    client = make(FakeGemini(), JOBLENS_LLM_ENABLED=False)
    return client, upload(client, use_llm="1"), None


def _out_of_checks(make):
    client = make(FakeGemini())
    pid = upload(client, use_llm="1")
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
    assert any(rec.getMessage() == "deep check auto-start failed" for rec in caplog.records)


# ------------------------------------------------------------------------------------------------ invitation (R3)


def test_feed_invite_waits_for_the_first_checked_scores(act):
    fake = FakeGemini()
    client = act(fake)
    pid = upload(client, use_llm="1")
    fake.gate = threading.Event()  # the upload's AI read is done; hold the deep check in queued/running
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
