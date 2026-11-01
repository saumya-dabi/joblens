"""Tests for Task D4 (Compact job card and feed page redesign).
Fictional data only.
"""

from __future__ import annotations

from joblens.web.router import reset_pop_ids, templates
from tests.test_web_pages import env  # noqa: F401 - pytest fixture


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
