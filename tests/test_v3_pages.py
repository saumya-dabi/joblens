"""v3 lane D (page polish): markup and CSS contracts for the audit fixes in .superpowers/v3/pages/audit.md.
Fictional data only (the synthetic index from test_match_retrieve)."""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

from tests.test_redesign_report import FIT, REQS, _job_page
from tests.test_web_pages import env, plain  # noqa: F401 - pytest fixtures

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"
CSS = (STATIC / "app.css").read_text()
FIT_CSS = (STATIC / "fit.css").read_text()
V3 = CSS.split("/* ===== v3 pages:", 1)[1].split("/* ===== end v3 pages ===== */", 1)[0]


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _first_job_id(client, pid: int) -> int:
    feed = client.get(f"/p/{pid}/feed").text
    return int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))


def _head(html: str) -> str:
    return html.split('<div class="jobhead">', 1)[1].split('<div class="report-grid">', 1)[0]


# ---------------------------------------------------------------------------------------- group 1: P0 targets/contrast


def test_p0_targets_reach_44px_on_narrow_screens_without_a_coarse_pointer():
    """J6, S3, V2, V3, T2, P1: the small links and controls get a 44 px box at <= 600 px, not only on coarse pointers;
    the tracker link in the rail and the card title clear 24 px on desktop."""
    narrow = V3.split("@media (max-width: 600px) {", 1)[1].split("}", 1)[0]
    for sel in (
        ".rail-link",
        ".quiet-link",
        ".tabs a",
        ".btn-link",
        ".scard-note summary",
        ".pagehead-side .btn",
    ):
        assert sel in narrow, sel
    assert "min-height: 44px" in narrow
    assert re.search(r"\.rail-link[^{]*\{[^}]*min-height: 24px", V3)
    assert re.search(r"\.tcard-title \{[^}]*min-height: 24px", V3)
    assert re.search(r"\.chip button::after \{[^}]*inset: -8px", V3)  # P1: chip remove hit area


def test_job_page_tracker_link_has_its_target_class(env):  # noqa: F811
    client, pid = env
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    page = _main(client.get(f"/jobs/{job_id}?p={pid}").text)
    assert '<a class="rail-link" href="/tracker">Open the tracker</a>' in page


def test_privacy_promise_icons_are_ink_not_a_verdict_colour():
    """R2: the strong (teal) colour is for verdicts only."""
    assert re.search(r"\.prose \.promises \.icon \{ color: var\(--ink\); \}", V3)


def test_404_links_each_say_where_they_go(plain):  # noqa: F811
    """E1: one heading, one sentence, then links with a line each (the page is no longer a near-blank box)."""
    main = unescape(_main(plain.get("/no-such-page").text))
    nav = re.search(
        r'<nav class="state-links" aria-label="Places to go instead">(.*?)</nav>', main, re.S
    ).group(1)
    items = re.findall(r"<li>(.*?)</li>", nav, re.S)
    assert len(items) == 3 and all("<p>" in li for li in items)
    assert 'class="btn' not in main


# ---------------------------------------------------------------------------------------- group 2: job page header


def _checked_fit():
    return {
        **FIT,
        "requirements": [
            {**r, "evidence_text": "Fictional line." if r["evidence_line_id"] else None} for r in REQS
        ],
    }


def test_job_header_has_one_primary_and_no_fit_report_button():
    """J1/J2: Apply on the original site is the one primary; the header carries Save (secondary) only; the fit report
    has one name ("Full fit report") and one place on the page."""
    html = _job_page(fit=_checked_fit())
    head = _head(html)
    assert head.count("btn-primary") == 1 and "Apply on the original site" in head
    assert "fit-report-link" not in head and "Full fit report" not in head
    main = html.split('<div class="report-grid">', 1)[1]
    assert main.count("fit-report-link") == 1 and "Make the full fit report" not in html
    assert html.count("btn-primary") == 1


def test_saved_state_in_the_header_is_secondary_not_an_ink_fill():
    assert re.search(r"\.jobhead \.btn-saved, \.jobhead \.btn-saved:hover \{ background: var\(--paper\)", V3)


def test_estimate_state_has_no_second_primary_and_shows_the_score_up_top(env):  # noqa: F811
    """J2/J5: an unchecked job: the evidence-map prompt carries the one estimate score and a secondary "Full fit
    report"; Apply stays the only primary."""
    client, pid = env
    job_id = _first_job_id(client, pid)
    page = _main(client.get(f"/jobs/{job_id}?p={pid}").text)
    ev = page.split('id="evidence"', 1)[1].split("</section>", 1)[0]
    assert "Check this job" not in page and page.count("btn-primary") <= 1
    assert "fit-report-link" in ev and "Full fit report" in ev
    assert 'class="est-score"' in ev and "estimate" in ev


def test_job_title_keeps_its_hyphen_with_the_word_before_and_meta_has_separators():
    """J3: " - " in a title becomes a no-break space + hyphen; the meta row gets a dot between items (CSS)."""
    html = _job_page(title="Product Manager - Clinician Workflow")
    assert "Product Manager\u00a0- Clinician Workflow" in html
    assert re.search(r'\.jobhead \.meta > span:not\(:last-child\)::after \{ content: "\\00b7"', V3)


def test_rail_estimate_tag_and_swatches_are_styled():
    """J5: "No AI" is a tag and the breakdown swatches have a size (they rendered 0 px)."""
    html = _job_page(score={"score": 72, "components": {}, "evidence": {}})
    assert '<span class="fit-rules-tag">No AI</span>' in html
    assert re.search(r"\.fit-rules-tag \{[^}]*border:", V3) and re.search(r"\.swatch \{[^}]*width: 10px", V3)


def test_one_panel_rhythm_on_the_job_page():
    """J4: the grid gap is the only space between panels."""
    assert ".job-page .report-main > .panel + .panel" in V3 and "margin-top: 0" in V3


# ---------------------------------------------------------------------------------------- group 5: saved, tracker


def test_saved_cards_drop_absence_facts_and_the_lede_does_not_repeat_the_sort(env):  # noqa: F811
    """V1 (R6: cards drop absence facts) and V2."""
    client, pid = env
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    page = _main(client.get("/saved").text)
    assert "Pay not stated" not in page and "Date not stated" not in page
    assert page.count("newest activity first") == 1


def test_tracker_counts_are_quiet_and_card_controls_share_a_row(env):  # noqa: F811
    """T1/T2/T3: zero counts are muted, the stage select and Remove sit in one .tcard-bar, empty columns are dashed."""
    client, pid = env
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/tracker"})
    page = _main(client.get("/tracker").text)
    assert page.count('class="col-count is-zero"') == 4
    bar = page.split('<div class="tcard-bar">', 1)[1]
    assert bar.index('class="tcard-move"') < bar.index('class="tcard-remove"')
    assert re.search(r"\.col-empty \{[^}]*dashed", V3)
    assert re.search(r"\.col-count \{[^}]*font-size: 0\.8125rem", V3)


def test_read_pages_have_a_real_type_scale():
    """R1: the h2 under a read page's display title is 1.375rem, not up to 1.75rem."""
    assert re.search(r"\.prose h2 \{ font-size: 1\.375rem", V3)
