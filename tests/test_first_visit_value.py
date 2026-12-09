"""First visit to value (2026-12-08, docs/design/RESEARCH-3.md): DR-037 estimate bands and the checked group,
DR-039 the hero's staged upload, DR-040 the paste-text fallback, DR-041 the first-result event. Fictional data only."""

from __future__ import annotations

from joblens.web import view
from tests.test_job_steps import steps, tick_until_done  # noqa: F401 - fixture
from tests.test_profile_api import RESUME, make_client
from tests.test_redesign_feed_cards import chrome  # noqa: F401 - fixture
from tests.test_rerank_flow import FakeGemini

pytest_plugins = ["tests.test_rerank_flow"]


# ------------------------------------------------------------------------------------------------ DR-037


def test_estimate_level_cut_points():
    assert [view.estimate_level(v) for v in (100, 75, 74.99, 60, 59.9, 0, None)] == [
        "high", "high", "medium", "medium", "low", "low", "low",
    ]  # fmt: skip


def _it(jid, score, fit=None):
    return {"job_id": jid, "score": score, "fit": fit}


def test_split_checked_never_sorts_checked_scores_against_estimates():
    items = [
        _it(1, 82, {"score": 48, "source": "llm"}),
        _it(2, 81, {"score": 25, "source": "llm"}),
        _it(3, 80),
        _it(4, 79, {"score": 68, "source": "llm"}),
        _it(5, 78, {"score": 77, "source": "fallback"}),  # the AI step failed: still an estimate
        _it(6, 77),
    ]
    checked, rest = view.split_checked(items)
    assert [it["job_id"] for it in checked] == [4, 1, 2]  # best checked score first
    assert [it["job_id"] for it in rest] == [3, 5, 6]  # Stage 2 order kept
    assert [it["job_id"] for it in view.order_by_shown_score(items)] == [4, 1, 2, 3, 5, 6]


def test_feed_shows_bands_for_estimates_and_groups_checked_jobs(env, steps):  # noqa: F811
    make_client_r, _db = env
    client, _, pid = make_client_r(FakeGemini())
    first = client.get(f"/p/{pid}/feed").text
    assert "estimate" in first and "Not checked yet" not in first
    assert (
        '<details class="how-scores">' in first
    )  # DR-044: closed, so the first card is in the first phone screen
    assert "Estimated match:" in first
    client.post(f"/api/feed/{pid}/rerank")
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    page = client.get(f"/p/{pid}/feed").text
    assert "Checked against your resume" in page and 'id="job-list-checked"' in page
    assert "checked jobs first, then the rest by estimate" in page
    # DR-037: no estimate is printed as a 0-100 number anywhere on the feed
    assert "out of 100, estimate" not in page and "out of 100, estimate" not in first


def test_finished_check_offers_regroup_instead_of_reloading(env, steps):  # noqa: F811
    make_client_r, _db = env
    client, _, pid = make_client_r(FakeGemini())
    client.get(f"/p/{pid}/feed")
    client.post(f"/api/feed/{pid}/rerank")
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    bar = client.get(f"/p/{pid}/deep-check", params={"ids": ""}, headers={"HX-Request": "true"}).text
    assert 'hx-trigger="load"' not in bar  # DR-037: nothing reloads the list by itself


def test_desktop_pane_opens_the_first_checked_job_and_checked_titles_open_in_it(env, steps, chrome):  # noqa: F811
    """Found on the live walk of 2026-12-08: the pane wiring selected only #job-list (the "Not checked yet" list),
    so the pane opened an unchecked job and a checked card's title left the feed. Real Chromium at 1440 x 900."""
    from tests.test_v3_feed import _live

    make_client_r, _db = env
    client, _, pid = make_client_r(FakeGemini())
    client.get(f"/p/{pid}/feed")
    client.post(f"/api/feed/{pid}/rerank")
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    server, th, base = _live(client.app)
    try:
        chrome.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False
        )
        chrome.call("Emulation.setTouchEmulationEnabled", enabled=False, maxTouchPoints=1)
        chrome.call("Network.setCookie", name="jl_sid", value=client.cookies.get("jl_sid"), url=base + "/")
        chrome.events.clear()
        chrome.nav(f"{base}/p/{pid}/feed")
        first = chrome.eval("document.querySelector('#job-list-checked .job').id.slice(4)")
        chrome.wait(f"document.querySelector('#job-pane .pane[data-job-id=\"{first}\"]')")
        assert (
            chrome.eval("document.querySelector('#job-list-checked .job').getAttribute('aria-current')")
            == "true"
        )
        second = chrome.eval("document.querySelector('#job-list-checked .job:nth-child(2)').id.slice(4)")
        chrome.click("#job-list-checked .job:nth-child(2) .job-title a[data-pane]")
        chrome.wait(f"document.querySelector('#job-pane .pane[data-job-id=\"{second}\"]')")
        assert chrome.eval("location.pathname") == f"/p/{pid}/feed"  # opened in the pane, not a page load
        assert not chrome.errors(), chrome.errors()
    finally:
        server.should_exit = True
        th.join(10)


# ------------------------------------------------------------------------------------------------ DR-040


def test_pasted_text_stands_in_for_a_file(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        r = client.post(
            "/api/profile",
            files={"file": ("", b"", "application/octet-stream")},
            data={"text": RESUME, "use_llm": "0"},
        )
    assert r.status_code == 201, r.text
    assert r.json()["profile_id"]


def test_no_file_and_no_text_is_a_clear_400(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        r = client.post("/api/profile", files={"other": ("x.txt", b"x", "text/plain")}, data={"use_llm": "0"})
    assert r.status_code == 400 and "paste the text" in r.json()["detail"]


def test_start_page_offers_the_paste_fallback(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        page = client.get("/start").text
    assert 'name="text"' in page and "Paste your resume text" in page


# ------------------------------------------------------------------------------------------------ DR-039


def test_landing_hero_has_a_status_line_and_short_ai_help(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        page = client.get("/").text
    assert 'id="hero-status"' in page
    help_text = page.split('id="hero-ai-help">', 1)[1].split("</p>", 1)[0]
    assert len(help_text.split()) <= 35 and "free AI provider" in help_text  # disclosure kept


# ------------------------------------------------------------------------------------------------ DR-041


def test_first_checked_result_is_tracked_once(env, steps, ph_events):  # noqa: F811
    make_client_r, _db = env
    client, _, pid = make_client_r(FakeGemini())
    client.post(f"/api/feed/{pid}/rerank")
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    firsts = [e for e in ph_events.events if e["event"] == "deep_check_first_result"]
    assert len(firsts) == 1
    p = firsts[0]["properties"]
    assert p["jobs"] >= 1 and p["seconds"] >= 0 and "is_demo" in p
