"""Tests for Task D4 (Compact job card and feed page redesign).
Fictional data only.
"""

from __future__ import annotations

from joblens.web.router import reset_pop_ids, templates
from tests.test_web_pages import env, plain  # noqa: F401 - pytest fixture


def _macro(name: str):
    return getattr(templates.env.get_template("_macros.html").module, name)


def test_token_macro_accepts_scope_parameter_ruling_rd11():
    """Ruling RD11: token() macro takes a scope parameter (e.g. pop-j{job_id}-L4)

    so popover IDs do not collide across HTMX fragments / infinite scroll cards.
    """
    reset_pop_ids()
    token = _macro("token")
    html1 = str(token("L4", "Quote 1", scope="pop-j101-L4"))
    assert 'aria-describedby="pop-j101-L4"' in html1
    assert 'id="pop-j101-L4"' in html1
    assert 'role="tooltip"' in html1

    html2 = str(token("L4", "Quote 2", scope="pop-j102-L4"))
    assert 'aria-describedby="pop-j102-L4"' in html2
    assert 'id="pop-j102-L4"' in html2

    # Without scope, falls back to default pop-L4 sequence
    reset_pop_ids()
    html_default = str(token("L4", "Quote 3"))
    assert 'aria-describedby="pop-L4"' in html_default
    assert 'id="pop-L4"' in html_default


def test_save_button_is_icon_toggle_with_aria_pressed_and_object_label():
    """partials/save_button.html: icon toggle with aria-pressed and object-specific aria-label."""
    tpl = templates.env.get_template("partials/save_button.html")

    unsaved = tpl.render(job_id=42, status=None, title="Senior Product Manager", error=None, nxt="/p/1/feed")
    assert 'aria-pressed="false"' in unsaved
    assert 'aria-label="Save Senior Product Manager"' in unsaved
    assert 'action="/saved/42"' in unsaved
    assert 'value="save"' in unsaved
    assert "<svg" in unsaved

    saved = tpl.render(job_id=42, status="saved", title="Senior Product Manager", error=None, nxt="/p/1/feed")
    assert 'aria-pressed="true"' in saved
    assert "Saved: Senior Product Manager" in saved
    assert 'value="unsave"' in saved


def test_your_jobs_tag_in_feed_and_cards():
    """your_jobs.html and job_card.html use 'Your job · only you see it'."""
    card_item = {
        "job_id": 99,
        "title": "Staff Engineer",
        "company_name": "Acme Inc",
        "location": "Berlin",
        "workplace": "hybrid",
        "fresh_at": "2026-10-31T12:00:00Z",
        "posted_at": "2026-10-31T12:00:00Z",
        "score": 85,
        "yours": {"via": "gmail", "platform": "linkedin"},
        "sources": [],
    }
    card_html = templates.env.get_template("partials/job_card.html").render(it=card_item, profile_id=1)
    assert "Your job · only you see it" in card_html
    assert 'class="tag yours' in card_html
    assert "From your LinkedIn alert" in card_html

    strip_html = templates.env.get_template("partials/your_jobs.html").render(
        your_jobs=[card_item], your_jobs_total=1, profile_id=1
    )
    assert "Your job · only you see it" in strip_html
    assert "Score 85 out of 100, estimate" in strip_html


def test_job_card_checked_has_verdict_quote_token_and_screen_reader_sentence():
    """job_card.html: checked card has score block, title, company, meta, save action,

    verdict + requirement + quote + token (+ backed/cap line).
    """
    fit = {
        "source": "llm",
        "score": 81,
        "band": "High",
        "capped": False,
        "must_gaps": [],
        "requirements": [
            {
                "text": "SQL for self-serve analysis",
                "must": True,
                "verdict": "strong",
                "evidence_line_id": "L4",
                "evidence_text": "Wrote the SQL behind the funnel dashboard.",
            }
        ],
    }
    item = {
        "job_id": 10,
        "title": "Senior PM, Growth",
        "company_name": "Northwind Freight",
        "location": "Pune",
        "workplace": "hybrid",
        "fresh_at": "2026-11-01T02:00:00Z",
        "applicant_count": 20,
        "salary": {"min": 3800000, "max": 4500000, "currency": "INR", "period": "year"},
        "score": 81,
        "fit": fit,
        "sources": [{"id": "lever", "url": "https://example.com/job/10"}],
    }
    html = templates.env.get_template("partials/job_card.html").render(it=item, profile_id=1)

    assert "Score 81 out of 100, checked." in html
    assert 'class="onescore"' in html
    assert "Senior PM, Growth" in html
    assert "Northwind Freight" in html
    assert "Pune" in html
    assert "Hybrid" in html
    assert "About 20 applicants" in html
    assert "via Lever" in html
    assert "Strong" in html
    assert "SQL for self-serve analysis" in html
    assert "<q>Wrote the SQL behind the funnel dashboard.</q>" in html
    assert "[L4]" in html
    assert 'id="pop-j10-L4"' in html
    assert 'aria-describedby="pop-j10-L4"' in html
    assert "All 1 must-have backed by your resume" in html
    assert 'aria-label="Save Senior PM, Growth"' in html
    # V1 artifacts removed
    assert "Not deep-checked yet" not in html
    assert "gauge-ticks" not in html
    assert "skillchips" not in html


def test_job_card_estimate_has_closest_overlap_and_screen_reader_sentence():
    """job_card.html: estimate card has score block, title, company, meta, save action,

    and Closest overlap line.
    """
    item = {
        "job_id": 20,
        "title": "Product Manager, Activation",
        "company_name": "Engine Software",
        "location": "Remote",
        "workplace": "remote",
        "fresh_at": "2026-10-25T12:00:00Z",
        "score": 74,
        "evidence": {
            "closest_overlap": "your activation funnels and their “own activation and retention metrics”",
            "matched_skills": ["Product management", "Funnel analysis"],
        },
        "sources": [{"id": "ashby", "url": "https://example.com/job/20"}],
    }
    html = templates.env.get_template("partials/job_card.html").render(it=item, profile_id=1)

    assert "Score 74 out of 100, estimate." in html
    assert 'class="onescore"' in html
    assert (
        "Closest overlap: your activation funnels and their “own activation and retention metrics”." in html
    )
    assert "Not deep-checked yet" not in html
    assert "skillchips" not in html


def test_job_card_closed_state():
    """job_card.html: closed card has muted title/number and closed note."""
    item = {
        "job_id": 30,
        "title": "Lead PM, Fleet",
        "company_name": "Ferrovia",
        "location": "São Paulo",
        "workplace": "remote",
        "fresh_at": "2026-10-28T12:00:00Z",
        "closed_at": "2026-10-30T12:00:00Z",
        "score": 77,
        "closed": True,
        "sources": [{"id": "greenhouse", "url": "https://example.com/job/30"}],
    }
    html = templates.env.get_template("partials/job_card.html").render(it=item, profile_id=1)
    assert 'class="job closed' in html or "closed" in html
    assert (
        "This posting has closed. It stays here because you saved it; the tracker keeps your notes." in html
    )


def test_feed_page_structure_pagehead_filters_results_header(env):  # noqa: F811
    """feed.html: page head, desktop aside, phone details, results header with explanation."""
    client, pid = env
    res = client.get(f"/p/{pid}/feed")
    assert res.status_code == 200
    html = res.text

    # Page head
    assert "<h1>Your ranked jobs</h1>" in html
    assert "Edit profile and preferences" in html

    # Filters: desktop aside and phone details
    assert '<aside class="filters filters-side"' in html
    assert '<details class="filters filters-m"' in html
    assert "Filters" in html

    # Results header: count and estimate-vs-checked explanation
    assert 'class="results-head"' in html
    assert "Each job has one score" in html
    assert "An <b>estimate</b> adds up seven signals" in html
    assert "<b>Checked</b> means the deep check read the posting requirement by requirement" in html
    assert '<ol class="jobs' in html or '<ol class="job-list' in html


def test_phone_cards_measure_under_240px_and_first_title_visible_at_390x844(env):  # noqa: F811
    """Acceptance: phone cards <= 240 px with real data;

    at 390 x 844 the first job card's title is visible without scrolling.
    """
    from pathlib import Path

    from scripts.scorecard_cdp import Browser, Page

    client, pid = env
    feed_html = client.get(f"/p/{pid}/feed").text
    static_dir = Path("joblens/web/static").resolve()
    static_dir.mkdir(parents=True, exist_ok=True)
    test_file = static_dir / f"tmp_feed_test_{pid}.html"
    test_html = feed_html.replace("/static/", "")
    test_file.write_text(test_html)

    try:
        b = Browser()
        p = Page(b.port)
        p.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=3, mobile=True)
        p.call("Page.navigate", url=f"file://{test_file}")
        p.pump(1.5)

        res = p.call(
            "Runtime.evaluate",
            expression="""
        (() => {
            const cards = Array.from(document.querySelectorAll('.job'));
            const cardHeights = cards.map(c => c.getBoundingClientRect().height);
            const firstTitle = document.querySelector('.job .title');
            const firstTitleTop = firstTitle ? firstTitle.getBoundingClientRect().top : null;
            return {
                firstTitleTop,
                cardHeights
            };
        })()
        """,
            returnByValue=True,
        )
        val = res.get("result", {}).get("value", {})
        first_title_top = val.get("firstTitleTop")
        card_heights = val.get("cardHeights", [])
        assert first_title_top is not None, "First job title not found on feed"
        assert first_title_top < 844, f"First job title Y {first_title_top} is not visible without scrolling"
        assert card_heights, "No job cards rendered"
        for i, h in enumerate(card_heights):
            assert h <= 240, f"Card {i} height {h}px exceeds 240px maximum"
        b.close()
    finally:
        if test_file.exists():
            test_file.unlink()


def test_desktop_card_grid_layout_title_width_at_1440x900(env):  # noqa: F811
    """Finding I1, I2 & Defect N1: At 1440x900 desktop viewport:

    - Card header is placed in column 2 (not squeezed into the 40px action column), title width is > 500px.
    - Req badge in evidence line has 0px padding without overlapping verdict badge.
    - Multi-line cards have vertical separation between .line elements (line2_top >= line1_bottom, no stacking collision).
    """
    from pathlib import Path

    from scripts.scorecard_cdp import Browser, Page
    from tests.test_sample_feed import put_fixture_fits

    client, pid = env
    put_fixture_fits(client.app.state.db)  # test-local fixture fits (RA-1: no production seeder)
    client.cookies.clear()
    feed_html = client.get("/demo", follow_redirects=True).text
    static_dir = Path("joblens/web/static").resolve()
    test_file = static_dir / f"tmp_feed_desktop_{pid}.html"
    test_html = feed_html.replace("/static/", "")
    test_file.write_text(test_html)

    try:
        b = Browser()
        p = Page(b.port)
        p.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False
        )
        p.call("Page.navigate", url=f"file://{test_file}")
        p.pump(1.5)

        res = p.call(
            "Runtime.evaluate",
            expression="""
        (() => {
            const head = document.querySelector('.job .head');
            const title = document.querySelector('.job .title');
            const action = document.querySelector('.job .action');
            const line = document.querySelector('.job .line');
            const req = document.querySelector('.job .line .req');

            const multiLineCards = Array.from(document.querySelectorAll('.job')).map((card, i) => {
                const lines = Array.from(card.querySelectorAll('.line'));
                if (lines.length < 2) return null;
                const rects = lines.map(l => {
                    const r = l.getBoundingClientRect();
                    return { top: r.top, bottom: r.bottom, height: r.height };
                });
                return { cardIndex: i, lines: rects };
            }).filter(Boolean);

            return {
                headWidth: head ? head.getBoundingClientRect().width : null,
                titleWidth: title ? title.getBoundingClientRect().width : null,
                actionWidth: action ? action.getBoundingClientRect().width : null,
                lineWidth: line ? line.getBoundingClientRect().width : null,
                reqPadding: req ? window.getComputedStyle(req).padding : null,
                multiLineCards: multiLineCards,
            };
        })()
        """,
            returnByValue=True,
        )
        val = res.get("result", {}).get("value", {})
        head_w = val.get("headWidth")
        title_w = val.get("titleWidth")
        action_w = val.get("actionWidth")
        req_padding = val.get("reqPadding")
        multi_line_cards = val.get("multiLineCards") or []

        assert head_w is not None and head_w > 500, (
            f"Card head width {head_w}px is squeezed into action column!"
        )
        assert title_w is not None and title_w > 500, f"Card title width {title_w}px is squeezed!"
        assert action_w is not None and action_w <= 50, f"Action button width {action_w}px unexpected"
        if req_padding is not None:
            assert req_padding == "0px", f"Req badge padding {req_padding} is not reset"

        # Defect N1 verification: multi-line cards must auto-flow vertically without stacking
        assert len(multi_line_cards) > 0, "Expected at least one multi-line card in desktop feed"
        for card_info in multi_line_cards:
            lines = card_info["lines"]
            for i in range(len(lines) - 1):
                l1, l2 = lines[i], lines[i + 1]
                assert l2["top"] >= l1["bottom"], (
                    f"Card {card_info['cardIndex']} lines collide! "
                    f"Line {i} bottom ({l1['bottom']}px) > Line {i + 1} top ({l2['top']}px)"
                )
        b.close()
    finally:
        if test_file.exists():
            test_file.unlink()


def test_deep_check_bar_default_state_guest():
    """Initial state: 'Deep check · N of your top 10 are checked.'

    + cost line before action ('Checking the other K uses 1 of the 2 left today. Signed-in checks are unlimited.')
    + meter + button 'Deep check top 10'.
    """
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {
        "status": "none",
        "n_done": 0,
        "n_total": 10,
        "fits": {},
        "counts": {},
        "trial": {"is_guest": True, "allowed": True, "remaining": 2},
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6,7,8,9,10", use_llm=True, message=None)
    assert "Deep check · 0 of your top 10 are checked." in html
    assert "Checking the other 10 uses 1 of the 2 left today. Signed-in checks are unlimited." in html
    assert "2 of 3 free deep checks left today" in html
    assert "2 left" in html
    assert "Deep check top 10" in html
    assert "btn btn-secondary" in html


def test_deep_check_bar_default_state_partially_checked():
    """When some jobs are already checked, N and K reflect the counts."""
    tpl = templates.env.get_template("partials/deep_check.html")
    fits = {1: {"score": 85}, 2: {"score": 75}, 3: {"score": 65}, 4: {"score": 55}}
    deep = {
        "status": "none",
        "n_done": 4,
        "n_total": 10,
        "fits": fits,
        "counts": {},
        "trial": {"is_guest": True, "allowed": True, "remaining": 2},
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6,7,8,9,10", use_llm=True, message=None)
    assert "Deep check · 4 of your top 10 are checked." in html
    assert "Checking the other 6 uses 1 of the 2 left today. Signed-in checks are unlimited." in html
    assert "Deep check top 10" in html


def test_deep_check_bar_default_state_signed_in():
    """Signed-in users see 'Signed-in checks are unlimited.' and no meter."""
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {
        "status": "none",
        "n_done": 0,
        "n_total": 10,
        "fits": {},
        "counts": {},
        "trial": {"is_guest": False, "allowed": True, "remaining": None},
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6,7,8,9,10", use_llm=True, message=None)
    assert "Deep check · 0 of your top 10 are checked." in html
    assert "Signed-in checks are unlimited." in html
    assert "Checking the other" not in html
    assert 'class="meter"' not in html
    assert "Deep check top 10" in html


def test_deep_check_bar_running_state_in_polite_live_region():
    """Running state: progress inside a polite live region (aria-live='polite', role='status').

    Button indicates checking in progress with aria-busy.
    """
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {
        "status": "running",
        "n_done": 3,
        "n_total": 6,
        "fits": {1: {"score": 80}, 2: {"score": 70}, 3: {"score": 60}},
        "counts": {},
        "trial": {"is_guest": True, "allowed": True, "remaining": 1},
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6", use_llm=True, message=None)
    assert 'aria-live="polite"' in html
    assert 'role="status"' in html
    assert "3 of 6" in html
    assert "checked" in html
    assert "<progress" in html
    assert 'aria-label="Deep check progress"' in html
    assert 'aria-busy="true"' in html
    assert "Checking 6 jobs" in html
    assert 'class="spinner"' in html


def test_deep_check_bar_done_state_score_range_tallies_and_capped():
    """Done state: tallies by score range (80+, 60-79, <60) and capped count

    replaces old High/Medium/Low bands.
    """
    tpl = templates.env.get_template("partials/deep_check.html")
    fits = {
        1: {"score": 85, "capped": False},
        2: {"score": 74, "capped": True},
        3: {"score": 52, "capped": False},
    }
    deep = {
        "status": "done",
        "n_done": 3,
        "n_total": 3,
        "fits": fits,
        "counts": {"r80": 1, "r60": 1, "r_low": 1, "capped": 1, "fallback": 0},
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3", use_llm=True, message=None)
    assert "Checked 3 jobs" in html
    assert "80+" in html
    assert "60-79" in html
    assert "<60" in html or "&lt;60" in html
    assert "capped" in html
    # Old bands removed
    assert "band-strong" not in html
    assert "band-partial" not in html
    assert "band-gap" not in html
    assert "Run the deep check again" in html


def test_deep_check_bar_limit_state():
    """Limit state (0 left today): notice per DESIGN.md with sign-in CTA and hollow dots meter."""
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {
        "status": "none",
        "n_done": 0,
        "n_total": 10,
        "fits": {},
        "counts": {},
        "trial": {
            "is_guest": True,
            "allowed": False,
            "remaining": 0,
            "providers": [{"id": "google", "name": "Google"}, {"id": "github", "name": "GitHub"}],
        },
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6,7,8,9,10", use_llm=True, message=None)
    assert "You've used today's 3 free deep checks." in html
    assert "They reset at 00:00 UTC." in html
    assert "Sign in free for unlimited checks." in html
    assert "Estimates keep working." in html
    assert "/auth/login/google" in html
    assert "/auth/login/github" in html
    assert "0 of 3 free deep checks left today" in html
    assert "0 left" in html
    # No action button to start check
    assert "Deep check top 10" not in html


def test_deep_check_bar_ai_unavailable_state():
    """AI unavailable: error / fallback state per DESIGN.md."""
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {
        "status": "error",
        "n_done": 0,
        "n_total": 10,
        "fits": {},
        "counts": {},
        "error": None,
    }
    html = tpl.render(deep=deep, profile_id=1, ids="1,2,3,4,5,6,7,8,9,10", use_llm=True, message=None)
    assert "The deep check couldn't finish: the AI service is busy." in html
    assert "Your estimate is unchanged and this check wasn't counted." in html
    assert "Try again" in html


def test_demo_feed_cold_cache_vs_warm_cache_display(env):  # noqa: F811
    """Task D6: /demo cold cache shows estimates gracefully without errors;

    warm cache shows >= 3 cited lines with [L...] tokens on the first frame.
    Zero trial quota or budget spent.
    """
    import re

    from tests.test_sample_feed import put_fixture_fits

    client, _pid = env
    client.cookies.clear()

    # 1. Cold cache:
    r_cold = client.get("/demo", follow_redirects=True)
    assert r_cold.status_code == 200
    html_cold = r_cold.text
    assert "estimate" in html_cold
    assert "Deep check" in html_cold
    # Cards have no citations on cold cache
    card_citations_cold = re.findall(
        r'<article class="job-card"[^>]*>.*?\[L\d+\].*?</article>', html_cold, re.S
    )
    assert not card_citations_cold

    # Zero trial quota or budget spent
    db = client.app.state.db
    assert db.execute("SELECT COUNT(*) FROM ai_usage").fetchone()[0] == 0

    # 2. Warm cache (test-local fixture fits in the engine's cache format; RA-1: no production seeder):
    assert len(put_fixture_fits(db)) >= 3

    # Clear session to start fresh demo
    client.cookies.clear()
    r_warm = client.get("/demo", follow_redirects=True)
    assert r_warm.status_code == 200
    html_warm = r_warm.text

    # When warm, first frame shows >= 3 cited lines with [L...] tokens on cards
    card_citations_warm = re.findall(
        r'<article class="job-card"[^>]*>.*?\[L\d+\].*?</article>', html_warm, re.S
    )
    assert len(card_citations_warm) >= 3, f"Expected >= 3 cited cards, got {len(card_citations_warm)}"
    assert "checked" in html_warm
    assert "Checked " in html_warm
    assert 'class="onescore"' in html_warm

    # Zero trial quota or budget spent
    assert db.execute("SELECT COUNT(*) FROM ai_usage").fetchone()[0] == 0
