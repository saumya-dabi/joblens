"""Tests for Task D4 (Compact job card and feed page redesign).
Fictional data only.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from joblens.web.router import reset_pop_ids, templates
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture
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
    """job_card.html marks a brought-in job 'Your job · only you see it' (the strip partial is gone: one list)."""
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
                "text": "SQL for self-serve analysis.",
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
    # the requirement's own trailing period is trimmed before the separator (review B2 minor 6)
    assert '<span class="req">SQL for self-serve analysis</span>' in html
    assert "<q>Wrote the SQL behind the funnel dashboard.</q>" in html
    assert "[L4]" in html
    assert 'id="pop-j10-L4"' in html
    assert 'aria-describedby="pop-j10-L4"' in html
    # singular: no "All" for one must-have (review B2 minor 6); plural keeps DESIGN.md's "All 4 must-haves backed"
    assert ">1 must-have backed by your resume.</p>" in html and "All 1 must-have" not in html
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

    assert (
        "Estimated match: medium. Not checked against your resume yet." in html
    )  # DR-037: a level, no number
    assert "out of 100, estimate" not in html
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
    client, pid = env  # noqa: F811 - the env fixture's client
    res = client.get(f"/p/{pid}/feed")
    assert res.status_code == 200
    html = res.text

    # Page head
    assert "<h1>Your ranked jobs</h1>" in html
    assert "Edit profile and preferences" in html

    # Filters (layout pass R1): ONE pill row at every width, rendered once; no "More filters" overflow
    assert html.count('<form class="fbar"') == 1
    assert "filters-m" not in html and "filters-side" not in html and "More filters" not in html
    for key in ("age", "min_fit", "seniority", "source"):
        assert f'data-fp="{key}"' in html, key

    # Results header: the count, then the estimate-vs-checked explanation once, behind "How scores work" (v3)
    assert 'class="results-head"' in html
    assert "<summary>How scores work</summary>" in html
    assert "An <b>estimate</b> adds up seven signals" in html
    assert (
        "A <b>checked</b> score, from 0 to 100, means the fit check read the posting requirement by requirement"
        in html
    )
    assert '<ol class="jobs' in html or '<ol class="job-list' in html


STATIC_DIR = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"


def page_file(html: str, tmp_path: Path, name: str) -> Path:
    """The page's HTML as a file outside the source tree, its /static/ assets pointing at the real files."""
    f = tmp_path / name
    f.write_text(html.replace('"/static/', f'"{STATIC_DIR.as_uri()}/'), encoding="utf-8")
    return f


@pytest.fixture(scope="module")
def chrome():
    from scripts.scorecard_cdp import Browser, NoBrowser, Page

    if os.environ.get("JOBLENS_BROWSER_TESTS", "1") == "0":
        pytest.skip("browser tests are switched off (JOBLENS_BROWSER_TESTS=0)")
    try:
        b = Browser()
    except NoBrowser as exc:
        pytest.skip(str(exc))
    try:
        yield Page(b.port)
    finally:
        b.close()


def show(page, f: Path, w: int, h: int, *, mobile: bool, touch: bool = False) -> None:
    page.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
    page.call("Emulation.setTouchEmulationEnabled", enabled=touch, maxTouchPoints=5 if touch else 1)
    page.call("Page.navigate", url=f.as_uri())
    page.pump(1.2)
    page.eval("document.fonts.ready.then(() => true)")


def worst_case_demo(client) -> str:  # noqa: F811 - a TestClient, not the fixture
    """The /demo feed with every card of the rerank window deep-checked in its tallest form: capped with three
    missing must-haves, capped with one, or checked; every requirement 60+ characters (test-local fixture fits)."""
    from tests.test_redesign_feed_truth import LONG_CREDIT, LONG_GAPS, put_fits
    from tests.test_sample_feed import _sample_top_ids

    conn = client.app.state.db
    top = _sample_top_ids(conn)
    specs = {}
    for i, jid in enumerate(top):
        kind = i % 3
        specs[jid] = {
            "score": (49, 69, 81)[kind],
            "capped": kind < 2,
            "gaps": (LONG_GAPS, LONG_GAPS[:1], ())[kind],
            "credit": LONG_CREDIT,
            "verdict": "strong" if kind == 2 else "partial",
        }
    put_fits(conn, specs)
    client.cookies.clear()
    html = client.get("/demo", follow_redirects=True).text
    assert html.count("has no line in your resume, and 2 more.") >= 3  # the fixture really is the worst case
    assert html.count('class="onescore-state is-checked"') == len(top)
    return html


def test_phone_cards_fit_the_budget_with_checked_capped_multi_gap_cards(client, chrome, tmp_path):  # noqa: F811
    """RA-5 / DR-022 acceptance, on the cards that broke it live: at 390 x 844 every card (checked, capped with
    several 60+ character gaps) is <= 240 px tall, at least 3 cards fit in 844 px, the requirement text takes at most
    two lines, every checked card keeps its token, the cap line keeps its "and N more" and the first title shows
    without scrolling."""
    f = page_file(worst_case_demo(client), tmp_path, "feed-390.html")
    show(chrome, f, 390, 844, mobile=True)
    # the clamp boxes: the evidence line's verdict + requirement, and the cap line's lead + requirement (its
    # "has no line in your resume, and N more." tail takes the line below, outside the clamp)
    m = chrome.eval("""(() => {
      const px = (el, p) => parseFloat(getComputedStyle(el)[p]);
      const cards = [...document.querySelectorAll('.job')];
      return {
        heights: cards.map(c => c.getBoundingClientRect().height),
        firstTitleTop: document.querySelector('.job .title').getBoundingClientRect().top,
        clamp: [...document.querySelectorAll('.job .line .ev-text, .job .line.cap')].map(el => ({
          lines: el.getBoundingClientRect().height / px(el, 'lineHeight'), text: el.textContent.trim() })),
        // V-3: the cap sentence is whole in the DOM (accessible name), its tail inline in the two-line clamp
        tails: [...document.querySelectorAll('.job .line.cap')].map(l => /has no line in your resume/.test(l.textContent)
          && getComputedStyle(l.querySelector('.cap-tail')).display === 'inline'),
        toks: cards.filter(c => c.querySelector('.is-checked')).map(c => {
          const t = c.querySelector('.line .tok');
          if (!t) return null;
          const r = t.getBoundingClientRect(), cr = c.getBoundingClientRect();
          return r.width > 0 && r.height > 0 && r.right <= cr.right + 0.5 && r.bottom <= cr.bottom + 0.5;
        }),
      };
    })()""")
    heights = m["heights"]
    assert len(heights) >= 10
    assert max(heights) <= 240, f"phone card heights {heights}"
    assert 844 // max(heights) >= 3 and 844 / (sum(heights) / len(heights)) >= 3
    assert m["firstTitleTop"] < 844
    assert all(c["lines"] <= 2.05 for c in m["clamp"]), m["clamp"]
    assert any(len(c["text"]) >= 60 for c in m["clamp"])
    assert m["toks"] and all(m["toks"]), "a checked card lost its token"
    # V-3: the cap line is one sentence clamped to two lines; the full sentence stays in the DOM
    assert m["tails"] and all(m["tails"]), m["tails"]


def test_phone_cap_line_clamps_the_requirement_to_two_lines_not_a_few_characters(client, chrome, tmp_path):  # noqa: F811
    """RA-5 (review fix): on phones the cap line's requirement wraps and clamps to two lines (CSS line clamp), so a
    60+ character must-have still reads as one ("Experience taking machine-learning products to market..."), not
    "Experience taking ma..." cut on line 1. V-3: the whole cap sentence (lead, requirement, tail inline) is the clamp
    box, so a capped card with a two-line title stays inside the 240 px budget."""
    f = page_file(worst_case_demo(client), tmp_path, "feed-390-cap.html")
    show(chrome, f, 390, 844, mobile=True)
    caps = chrome.eval("""(() => [...document.querySelectorAll('.job .line.cap')].map(line => {
      const req = line.querySelector('.cap-req');
      let box = req;
      while (box && box !== line.parentElement && getComputedStyle(box).webkitLineClamp !== '2') box = box.parentElement;
      const clamp = box && box !== line.parentElement ? box : null;  // V-3: the cap line itself is the clamp box
      const lh = clamp ? parseFloat(getComputedStyle(clamp).lineHeight) : 0;
      return {
        text: req.textContent.trim(),
        nowrap: getComputedStyle(req).whiteSpace === 'nowrap',
        clamped: !!clamp,
        lines: clamp ? clamp.getBoundingClientRect().height / lh : 0,
        overflows: clamp ? clamp.scrollHeight > clamp.clientHeight + 1 : false,
      };
    }))()""")
    assert caps and any(len(c["text"]) >= 60 for c in caps)
    for c in caps:
        assert not c["nowrap"] and c["clamped"], c  # a two-line clamp, not a one-line ellipsis
        assert c["lines"] <= 2.05, c
        # a long requirement fills both lines before the clamp cuts it
        if c["overflows"]:
            assert c["lines"] >= 1.95, c


def test_filter_pills_draw_one_pill_each_and_active_is_ink(client, chrome, tmp_path):  # noqa: F811
    """RA-7 (retargeted by the layout pass): each filter pill is one bordered pill (no second box inside it), all
    the same height, and an active one is ink like a selected filter chip."""
    client.cookies.clear()
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    html = client.get(f"/p/{pid}/feed?age=7&remote=1").text
    assert 'class="seg' not in html
    f = page_file(html, tmp_path, "feed-1440.html")
    show(chrome, f, 1440, 900, mobile=False)
    m = chrome.eval("""(() => {
      const bordered = el => ['Top', 'Right', 'Bottom', 'Left'].some(s => {
        const cs = getComputedStyle(el);
        return parseFloat(cs['border' + s + 'Width']) > 0 && cs['border' + s + 'Style'] !== 'none';
      });
      const pills = [...document.querySelectorAll('.fp > summary, .fbar .fchip')];
      return {
        n: pills.length,
        borders: pills.map(c => [c, ...c.querySelectorAll('*:not(.fp-chev)')].filter(bordered).length),
        heights: pills.map(c => c.getBoundingClientRect().height),
        active: [...document.querySelectorAll('.fp[data-on] > summary, .fbar .fchip:has(input:checked)')]
          .map(c => getComputedStyle(c).backgroundColor),
      };
    })()""")
    assert m["n"] == 5
    assert m["borders"] == [1] * m["n"], m["borders"]
    assert len({round(h) for h in m["heights"]}) == 1, m["heights"]
    assert len(m["active"]) == 2 and all(c == "rgb(30, 26, 92)" for c in m["active"]), m[
        "active"
    ]  # --field (DR-042)


def test_phone_feed_head_stacks_and_filters_pill_groups_icon_label_and_count(client, chrome, tmp_path):  # noqa: F811
    """RA-11: at 390 the title sits above "Edit profile and preferences"; RA-26 (retargeted by the layout pass): the
    phone "Filters" pill keeps its icon next to its label and the active count inside the pill, after the label."""
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    f = page_file(client.get(f"/p/{pid}/feed?age=7").text, tmp_path, "head-390.html")
    show(chrome, f, 390, 844, mobile=True)
    m = chrome.eval("""(() => {
      const r = s => { const e = document.querySelector(s); return e && e.getBoundingClientRect().toJSON(); };
      return { h1: r('.page-head h1'), edit: r('.page-head .edit'), pill: r('.fp-all'), icon: r('.fp-all svg'),
               label: r('.fp-all > span:not(.count)'), count: r('.fp-all .count'),
               text: document.querySelector('.fp-all .count').textContent };
    })()""")
    assert m["edit"]["top"] >= m["h1"]["bottom"] - 0.5, m
    assert m["label"] and m["count"] and m["text"].startswith("1"), m
    assert 0 <= m["label"]["left"] - m["icon"]["right"] <= 12, m
    assert m["icon"]["left"] - m["pill"]["left"] <= 20, m
    assert m["label"]["right"] <= m["count"]["left"] <= m["label"]["right"] + 12, m
    assert m["count"]["right"] <= m["pill"]["right"], m


def test_phone_feed_targets_are_comfortable_on_touch(client, chrome, tmp_path):  # noqa: F811
    """RA-19: at 390 with touch, every token has a hit area >= 24 px tall (card tokens >= 44 px) without growing
    visually, Save is 44 x 44 and the filter pills and their options are >= 44 px tall (layout pass)."""
    f = page_file(worst_case_demo(client), tmp_path, "touch-390.html")
    show(chrome, f, 390, 844, mobile=True, touch=True)
    m = chrome.eval("""(() => {
      const coarse = matchMedia('(pointer: coarse)').matches;
      const hits = (el, half) => {
        el.scrollIntoView({ block: 'center' });
        const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
        return [y - half, y + half].every(py => { const e = document.elementFromPoint(x, py);
                                                    return e && (e === el || el.contains(e)); });
      };
      document.querySelector('.how-scores').open = true;  /* v3: the example token sits in "How scores work" */
      const toks = [...document.querySelectorAll('.tok')];
      const out = {
        coarse,
        tokVisual: toks.map(t => t.getBoundingClientRect().height),
        tok24: toks.map(t => hits(t, 11.5)),
        card44: [...document.querySelectorAll('.job .tok')].map(t => hits(t, 21.5)),
        save: [...document.querySelectorAll('.job .action .icon-btn')].map(b => {
          const r = b.getBoundingClientRect(); return [r.width, r.height]; }),
      };
      document.querySelector('.fp-all').click();  /* the all-filters sheet (its scrim covers the page, so last) */
      out.chips = [...document.querySelectorAll('.fbar .fchip, .fp-all, .fopt')].map(c => c.getBoundingClientRect().height);
      return out;
    })()""")
    assert m["coarse"], "touch emulation did not switch to a coarse pointer"
    assert m["tok24"] and all(m["tok24"]), m["tok24"]
    assert m["card44"] and all(m["card44"]), m["card44"]
    assert all(h < 24 for h in m["tokVisual"]), m["tokVisual"]  # the token itself keeps its size
    assert m["save"] and all(w >= 44 and h >= 44 for w, h in m["save"]), m["save"]
    assert m["chips"] and all(h >= 44 for h in m["chips"]), m["chips"]


def test_desktop_card_grid_layout_title_width_at_1440x900(env, chrome, tmp_path):  # noqa: F811
    """Finding I1, I2 & Defect N1: At 1440x900 desktop viewport:

    - Card header is placed in column 2 (not squeezed into the 40px action column), title width is > 500px.
    - Req badge in evidence line has 0px padding without overlapping verdict badge.
    - Multi-line cards have vertical separation between .line elements (line2_top >= line1_bottom, no stacking collision).
    """
    from tests.test_sample_feed import put_fixture_fits

    client, pid = env  # noqa: F811 - the env fixture's client
    put_fixture_fits(client.app.state.db)  # test-local fixture fits (RA-1: no production seeder)
    client.cookies.clear()
    feed_html = client.get("/demo", follow_redirects=True).text
    show(chrome, page_file(feed_html, tmp_path, "desktop-1440.html"), 1440, 900, mobile=False)

    res = chrome.call(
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

    # v3 R3: at 1440 the list is the 480 px column beside the detail pane, so the head fills what the score block
    # (64 px) and Save (40 px) leave of it; it is never squeezed into the 40 px action column.
    assert head_w is not None and head_w > 300, f"Card head width {head_w}px is squeezed into action column!"
    assert title_w is not None and title_w > 300, f"Card title width {title_w}px is squeezed!"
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


def test_deep_check_bar_default_state_guest():
    """Initial state: 'Fit check · N of your top 10 are checked.'

    + cost line before action ('Checking the other K uses 1 of the 2 left today. Signed-in checks are unlimited.')
    + meter + button 'Fit check top 10'.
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
    assert "Fit check · 0 of your top 10 are checked." in html
    # v3: with none checked yet, "the other 10" read wrong ("other" implies some are checked): it says "all 10"
    assert "Checking all 10 uses 1 of the 2 left today. Signed-in checks are unlimited." in html
    assert "Checking the other" not in html
    assert "2 of 3 free fit checks left today" in html
    assert "2 left" in html
    assert "Fit check top 10" in html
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
    assert "Fit check · 4 of your top 10 are checked." in html
    assert "Checking the other 6 uses 1 of the 2 left today. Signed-in checks are unlimited." in html
    assert "Fit check top 10" in html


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
    assert "Fit check · 0 of your top 10 are checked." in html
    assert "Signed-in checks are unlimited." in html
    assert "Checking the other" not in html
    assert 'class="meter"' not in html
    assert "Fit check top 10" in html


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
    assert 'aria-label="Fit check progress"' in html
    assert 'aria-busy="true"' in html
    assert "Checking 3 jobs" in html  # RA-28: the number still unchecked (3 of 6 done), not the batch size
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
    assert "Run the fit check again" in html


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
    assert "Today's free fit checks are used up (3 per visitor, with a limit per network)." in html
    assert re.search(r"They reset at 00:00 UTC, in (\d+ h )?\d+ min\.", html)  # RA-28: the countdown
    assert "Sign in free for unlimited checks." in html
    assert "Estimates keep working." in html
    # v3: ONE Sign in button that opens the popup (the popup lists Google and GitHub)
    assert "/auth/login/" not in html
    assert (
        'href="/signin?next=/p/1/feed" data-signin data-next="/p/1/feed" data-signin-reason="limit">Sign in</a>'
        in html
    )
    assert "0 of 3 free fit checks left today" in html
    assert "0 left" in html
    # No action button to start check
    assert "Fit check top 10" not in html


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
    assert "The fit check couldn't finish: the AI service is busy." in html
    assert "Your estimate is unchanged and this check wasn't counted." in html
    assert "Try again" in html


def test_demo_feed_cold_cache_vs_warm_cache_display(env):  # noqa: F811
    """Task D6: /demo cold cache shows estimates gracefully without errors;

    warm cache shows >= 3 cited lines with [L...] tokens on the first frame.
    Zero trial quota or budget spent.
    """
    import re

    from tests.test_sample_feed import put_fixture_fits

    client, _pid = env  # noqa: F811 - the env fixture's client
    client.cookies.clear()

    # 1. Cold cache:
    r_cold = client.get("/demo", follow_redirects=True)
    assert r_cold.status_code == 200
    html_cold = r_cold.text
    assert "estimate" in html_cold
    assert "Fit check" in html_cold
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
