"""v3 lane C (feed): the desktop detail pane route and its access rules, the list + pane slots, compact cards without
absence facts, the estimate overlap de-dupe, the results head disclosure, and the one-row deep-check bar.
Fictional data only (the synthetic index from test_match_retrieve)."""

from __future__ import annotations

import re
from pathlib import Path

from joblens.profile import store
from joblens.userjobs.store import Owner, add_user_job
from joblens.web.router import reset_pop_ids, templates
from tests.test_feed_userjobs import _raw, two_guests  # noqa: F401 - pytest fixture
from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture
from tests.test_web_pages import PREFS, PROFILE, env  # noqa: F401 - pytest fixture

HX = {"HX-Request": "true"}


def _cards(html: str) -> list[str]:
    return re.findall(r'<li class="job[^"]*"[^>]*>.*?</li>', html, re.S)


def test_pane_route_html_and_redirect(env):  # noqa: F811
    client, pid = env
    r = client.get(f"/jobs/1/pane?p={pid}", headers=HX)
    assert r.status_code == 200
    assert r.headers["x-robots-tag"] == "noindex"
    html = r.text
    assert "Senior Backend Engineer" in html
    assert f'class="btn btn-secondary pane-open" href="/jobs/1?p={pid}"' in html
    assert ">Open the job page<" in html
    assert 'href="https://example.com/jobs/1"' in html and "Apply on the original site" in html
    assert 'action="/saved/1"' in html and ">Save<" in html
    assert html.count('class="onescore"') == 1  # one score (DR-022)
    assert "<html" not in html  # a partial, not a page

    # no JS / a copied URL: the job page
    r = client.get(f"/jobs/1/pane?p={pid}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/jobs/1?p={pid}"
    r = client.get("/jobs/1/pane", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/jobs/1"

    # unknown id: the pane's 404 state
    r = client.get("/jobs/99999/pane", headers=HX)
    assert r.status_code == 404 and "This job isn't here" in r.text
    assert r.headers["x-robots-tag"] == "noindex"

    # a foreign ?p= (another session's profile) is ignored: a session with no profile of its own gets no score
    conn = client.app.state.db
    token_b, _sid_b = store.new_guest_session(conn)
    client.cookies.set("jl_sid", token_b)
    r = client.get(f"/jobs/1/pane?p={pid}", headers=HX)
    assert r.status_code == 200
    assert 'class="onescore"' not in r.text
    assert f"?p={pid}" not in r.text


def test_pane_never_shows_a_private_job_to_another_session(two_guests):  # noqa: F811
    client, conn, (g1, g2) = two_guests
    res = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(1), via="paste", platform="web")
    assert res.created and not res.public
    client.cookies.set("jl_sid", g2["token"])
    assert client.get(f"/jobs/{res.job_id}/pane?p={g1['pid']}", headers=HX).status_code == 404
    assert client.get(f"/jobs/{res.job_id}/pane?p={g2['pid']}", headers=HX).status_code == 404
    client.cookies.clear()
    assert client.get(f"/jobs/{res.job_id}/pane", headers=HX).status_code == 404
    client.cookies.set("jl_sid", g1["token"])
    own = client.get(f"/jobs/{res.job_id}/pane?p={g1['pid']}", headers=HX)
    assert own.status_code == 200 and "only you can see this job" in own.text


def test_feed_has_list_and_pane_slots(env):  # noqa: F811
    client, pid = env
    html = client.get(f"/p/{pid}/feed").text
    # the pane slot (branch review: not one big aria-live region; the title is announced instead)
    assert '<aside id="job-pane" class="job-pane" aria-label="Selected job">' in html
    assert "Opening the top job" in html  # DR-044 (F7): JS opens the first job at once
    assert 'class="feed-split' in html
    cards = _cards(html)
    assert cards
    for c in cards:
        jid = re.search(r'data-job-id="(\d+)"', c).group(1)
        assert f'data-pane="/jobs/{jid}/pane?p={pid}"' in c
        assert f'href="/jobs/{jid}?p={pid}"' in c  # the link still opens the job page (no JS, middle click)
    # private feeds stay noindex
    assert '<meta name="robots" content="noindex">' in html


def test_sample_feed_has_new_cards_but_no_pane(env):  # noqa: F811
    client, _pid = env
    html = client.get("/jobs/sample").text
    assert 'id="job-pane"' not in html and "data-pane=" not in html
    assert "Applicants not shared" not in html and "Pay not stated" not in html


def test_cards_drop_absence_facts(env):  # noqa: F811
    client, pid = env
    html = client.get(f"/p/{pid}/feed?min_fit=0").text
    assert "Applicants not shared" not in html
    assert "Pay not stated" not in html
    assert "Remote · Remote" not in html
    card = templates.env.get_template("partials/job_card.html").render(
        it={
            "job_id": 12,
            "title": "Backend Engineer",
            "company_name": "Fictional Highpay",
            "location": "Remote",
            "workplace": "remote",
            "posted_at": "2026-10-31T12:00:00Z",
            "score": 70,
            "salary": {"min": 170000, "max": 200000, "currency": "USD", "period": "year"},
            "sources": [],
        },
        profile_id=1,
    )
    assert "170" in card and "200" in card  # pay prints when present
    assert "Remote · Remote" not in card
    meta = re.search(r'<div class="meta">(.*?)</div>', card, re.S).group(1)
    assert meta.index("170") < meta.index('class="age')  # pay first


def _est_item(jid: int, skills: list[str]) -> dict:
    return {
        "job_id": jid,
        "title": f"Fictional role {jid}",
        "company_name": f"Fictional Co {jid}",
        "location": "Austin, US",
        "workplace": "onsite",
        "posted_at": "2026-10-31T12:00:00Z",
        "score": 60 - jid,
        "evidence": {"matched_skills": skills},
        "sources": [],
        "fit": None,
    }


def _render_results(items: list[dict]) -> str:
    reset_pop_ids()
    return templates.env.get_template("partials/feed_results.html").render(
        items=items,
        total=len(items),
        offset=0,
        next_offset=None,
        filter_query="",
        filters={"age": "", "remote": False, "seniority": [], "source": "", "min_fit": "0"},
        profile_id=7,
        deep={"status": "none", "fits": {}, "n_total": 10, "counts": {}},
        ids="",
        use_llm=False,
        htmx=False,
    )


def test_estimate_overlap_line_not_repeated():
    html = _render_results(
        [_est_item(1, ["Python", "SQL"]), _est_item(2, ["Python", "SQL"]), _est_item(3, ["Figma"])]
    )
    cards = _cards(html)
    assert len(cards) == 3
    assert "Closest overlap: Python, SQL." in cards[0]
    assert "Closest overlap" not in cards[1]
    assert "Closest overlap: Figma." in cards[2]


def test_results_head_explains_once_in_a_disclosure(env):  # noqa: F811
    client, pid = env
    html = client.get(f"/p/{pid}/feed").text
    head = re.search(r'<div class="results-head">(.*?)</details>', html, re.S).group(1)
    # DR-037: the disclosure starts open until the first checked score shows
    assert (
        '<p class="count">' in re.split(r'<details class="how-scores"[^>]*>', head)[0]
    )  # the count line stays visible
    details = re.split(r'<details class="how-scores"[^>]*>', html, maxsplit=1)[1].split("</details>", 1)[0]
    assert "<summary>How scores work</summary>" in details
    assert "An <b>estimate</b> adds up seven signals" in details
    assert html.count("adds up seven signals") == 1


def test_deep_bar_tally_in_words_one_row():
    html = templates.env.get_template("partials/deep_check.html").render(
        deep={
            "status": "done",
            "fits": {1: {}, 2: {}, 3: {}},
            "n_done": 3,
            "n_total": 3,
            "counts": {"r80": 1, "r60": 2, "r_low": 0, "capped": 1, "fallback": 0},
            "trial": {"is_guest": False, "allowed": True, "remaining": None},
        },
        profile_id=7,
        ids="1,2,3",
        use_llm=True,
    )
    tally = re.search(r'<p class="tally">(.*?)</p>', html, re.S).group(1)
    text = re.sub(r"<[^>]+>", "", tally)
    assert (
        "1 strong fit (80+)" in text and "2 good (60-79)" in text and "0 weak" in text and "1 capped" in text
    )
    assert 'class="deepbar deep deep-done deep-row"' in html


def test_feed_order_matches_the_shown_scores_one_score_per_card(env):  # noqa: F811
    client, pid = env
    html = client.get(f"/p/{pid}/feed").text
    nums = [int(n) for n in re.findall(r'<span class="onescore-num" aria-hidden="true">(\d+)</span>', html)]
    assert nums == sorted(nums, reverse=True)  # page 1 order = the score each card shows (RA-3)
    for c in _cards(html):
        assert c.count('class="onescore"') == 1  # one score per card


def test_selected_card_keeps_the_fresh_age_pill_visible():
    """Integration fix: the fresh-age pill is lens-tint on a paper card, and the selected card is lens-tint too, so the
    pill vanished on the selected card. A selected card's fresh pill gets a paper ground."""
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.css").read_text()
    assert re.search(r'\.job\[aria-current="true"\] \.age\.fresh\s*\{[^}]*background:\s*var\(--paper\)', css)


def _feed_css() -> str:
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.css").read_text()
    return css.split("/* ===== v3 feed:", 1)[1].split("/* ===== end v3 feed ===== */", 1)[0]


def test_wide_touch_screens_get_44px_targets_in_the_split_view():
    """Review Important 1: on touch screens >= 1061 px (iPad landscape) the split view keeps every control >= 44 px:
    the pane links and a 44 px action column for the 44 px coarse Save; the filter pills (layout pass) are 44 px on
    every coarse pointer."""
    block = _feed_css().split("@media (pointer: coarse) and (min-width: 1061px) {", 1)[1]
    rules = block.split("\n}\n", 1)[0]
    css = Path(__file__).resolve().parents[1].joinpath("joblens", "web", "static", "app.css").read_text()
    lp = (
        css.split("/* ===== layout pass: filters", 1)[1]
        .split("@media (pointer: coarse) {", 1)[1]
        .split("}", 1)[0]
    )
    assert ".fp > summary" in lp and ".fbar .fchip" in lp and "min-height: 44px" in lp
    for sel in (
        ".pane-foot a",
        ".pane .hint a",
    ):
        assert re.search(re.escape(sel) + r"[^{]*\{[^}]*min-height:\s*44px", rules), sel
    assert re.search(
        r"\.feed-split \.job\s*\{[^}]*grid-template-columns:\s*64px minmax\(0, 1fr\) 44px", rules
    )


def _feed_js() -> str:
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.js").read_text()
    return js.split("/* ===== v3 feed", 1)[1].split("/* ===== end v3 feed ===== */", 1)[0]


def test_no_js_desktop_gets_the_single_list_not_a_dead_pane():
    """Review Minor 2: the split grid and the pane show only under .js (app.js adds it on <html>), so a no-JS desktop
    gets the one-column list instead of an empty pane that promises a click it cannot deliver."""
    css = _feed_css()
    assert re.search(r"\.js \.feed-split\s*\{[^}]*display:\s*grid", css)
    assert re.search(r"\.js \.job-pane\s*\{[^}]*display:\s*block", css)
    assert not re.search(r"(?<!\.js )\.feed-split\s*\{[^}]*display:\s*grid", css)
    assert not re.search(r"(?<!\.js )\.job-pane\s*\{[^}]*display:\s*block", css)


def test_pane_404_partial_is_swapped_in():
    """Review Minor 1: htmx 2 does not swap 4xx; the feed block swaps the pane's 404 partial into #job-pane."""
    js = _feed_js()
    m = re.search(r"htmx:beforeSwap.*?\}\);", js, re.S)
    assert m, "no htmx:beforeSwap listener in the v3 feed block"
    body = m.group(0)
    assert "job-pane" in body and "404" in body
    assert "shouldSwap = true" in body and "isError = false" in body


def _fallback_pane(use_llm: bool) -> str:
    """The pane for a job whose fit check fell back (a fit with no requirements): the score stays an estimate."""
    job = {
        "id": 5,
        "title": "Fictional Data Engineer",
        "company_name": "Fictional Co",
        "posted_at": "2026-10-31T12:00:00Z",
        "apply_url": "https://example.com/jobs/5",
        "score": {"score": 61, "components": {}, "evidence": {}},
        "fit": {"score": 61, "requirements": []},
        "description_text": "Build pipelines.",
    }
    return templates.env.get_template("partials/job_pane.html").render(
        job=job, profile_id=7, saved_status=None, use_llm=use_llm
    )


def test_pane_fallback_says_why_like_the_job_page():
    """Review Minor 3: the pane's fallback sentence says why there are no citations, the way job.html does."""
    off = _fallback_pane(use_llm=False)
    on = _fallback_pane(use_llm=True)
    assert "you turned the AI step off for this upload" in off and "AI step was unavailable" not in off
    assert "the AI step was unavailable for this job" in on and "turned the AI step off" not in on
    assert "couldn't cite your resume for this job, so its score stays an estimate" in on


def _live(app):
    """The test app on a real loopback port (a thread), for Chromium to drive; yields the base URL."""
    import importlib
    import socket
    import threading
    import time

    uv = importlib.import_module("uvicorn")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uv.Server(uv.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    end = time.time() + 15
    while not server.started and time.time() < end:
        time.sleep(0.05)
    return server, th, f"http://127.0.0.1:{port}"


PANE_SAVE_STATE = """(() => {
  const card = document.querySelector('#job-list .save-form[action="/saved/%s"] button');
  const a = document.activeElement;
  return { inPane: !!a.closest('#job-pane'), focused: a.textContent.trim(),
           said: document.getElementById('announcer').textContent,
           card: card.getAttribute('aria-pressed'), cardLabel: card.getAttribute('aria-label'),
           cardAction: card.form.querySelector('input[name="action"]').value,
           pane: document.querySelector('#job-pane .save-form .btn').getAttribute('aria-pressed') };
})()"""


def test_pane_save_keeps_focus_in_the_pane_and_syncs_the_card(env, chrome):  # noqa: F811
    """Review Important 2, in real Chromium at 1440 x 900 against a live server: Save in the pane keeps focus in
    #job-pane, announces "Saved." (then "Removed from saved jobs." on unsave) and the list card's toggle follows."""
    client, pid = env
    server, th, base = _live(client.app)
    try:
        chrome.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False
        )
        chrome.call("Emulation.setTouchEmulationEnabled", enabled=False, maxTouchPoints=1)
        chrome.call("Network.setCookie", name="jl_sid", value=client.cookies.get("jl_sid"), url=base + "/")
        chrome.events.clear()
        chrome.nav(f"{base}/p/{pid}/feed")
        chrome.wait("document.querySelector('#job-pane .pane')")
        chrome.click("#job-list .job:nth-child(2) .job-title a[data-pane]")
        jid = chrome.eval("document.querySelector('#job-list .job:nth-child(2)').id.slice(4)")
        chrome.wait(f"document.querySelector('#job-pane .pane[data-job-id=\"{jid}\"]')")
        state = PANE_SAVE_STATE % jid

        chrome.click("#job-pane .save-form .btn")
        chrome.wait("document.getElementById('announcer').textContent")
        m = chrome.eval(state)
        assert m["inPane"] and m["focused"] == "Saved", m
        assert m["said"] == "Saved.", m
        assert m["pane"] == "true" and m["card"] == "true" and m["cardLabel"].startswith("Saved:"), m
        assert m["cardAction"] == "unsave", m

        # unsave from the pane: the card follows back
        chrome.eval("document.getElementById('announcer').textContent = ''")
        chrome.click("#job-pane .save-form .btn")
        chrome.wait("document.getElementById('announcer').textContent")
        m = chrome.eval(state)
        assert m["inPane"] and m["said"] == "Removed from saved jobs.", m
        assert m["pane"] == "false" and m["card"] == "false" and m["cardLabel"].startswith("Save "), m
        assert m["cardAction"] == "save", m
        assert not chrome.errors(), chrome.errors()
    finally:
        server.should_exit = True
        th.join(10)


# ---------------------------------------------------------------------- whole-branch review minors (integration)


def _feed_js() -> str:
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.js").read_text()
    return js.split("/* ===== v3 feed", 1)[1].split("/* ===== end v3 feed ===== */", 1)[0]


def test_pane_follows_its_card_during_a_deep_check_run():
    """Branch review minor 1 (one score per job, DR-022): when a poll swaps the SELECTED card's fit slot out of band,
    the pane re-fetches, so card and pane never show two scores for one job during a run."""
    js = _feed_js()
    assert "htmx:oobAfterSwap" in js and "aria-current" in js and "paneLast" in js


def test_pane_is_not_one_big_live_region(env):  # noqa: F811
    """Branch review minor 2: the whole pane must not be aria-live (a wall of speech on every j/k); the title is
    announced instead."""
    client, pid = env
    html = client.get(f"/p/{pid}/feed").text
    aside = re.search(r"<aside id=\"job-pane\"[^>]*>", html)
    assert aside and "aria-live" not in aside.group(0)
    assert 'announcer("Showing "' in _feed_js()


def test_pane_swatch_has_no_double_gap_and_the_cta_names_the_report():
    """Branch review minors 3 and 4: the pane's swatch resets the global margin (its row already has a gap), and the
    estimate CTA uses the job page's name for the same action (Fit report)."""
    assert re.search(r"\.pane \.swatch \{[^}]*margin-right: 0", _feed_css())
    from pathlib import Path

    pane = (
        Path(__file__).resolve().parents[1] / "joblens" / "web" / "templates" / "partials" / "job_pane.html"
    ).read_text()
    assert "Check this job" not in pane and "Fit report</a>" in pane
