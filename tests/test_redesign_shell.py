"""Redesign: the v2 landing (Plan D, D3), the one-score macro, the feed card's fit block and the brand assets.
Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path

from joblens.match.jdfit.engine import CAP_MULTI_GAP, CAP_ONE_GAP
from joblens.trial import GUEST_DAILY_LIMIT
from joblens.web.router import templates

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"


def _macro(name: str):
    return getattr(templates.env.get_template("_macros.html").module, name)


def test_score_bar_fills_to_the_score_and_marks_the_cap():
    plain = str(_macro("score")(81, "checked"))
    assert 'class="onescore"' in plain
    assert 'class="onescore-num" aria-hidden="true">81<' in plain
    assert 'class="onescore-state is-checked" aria-hidden="true">checked<' in plain
    assert 'class="sbar-fill" style="width: 81%"' in plain
    assert "sbar-cap" not in plain and "sbar-capzone" not in plain
    capped = str(_macro("score")(69, "checked", cap=CAP_ONE_GAP))
    assert 'class="onescore-capped" aria-hidden="true">capped<' in capped
    assert 'class="sbar-cap" style="left: 69%"' in capped
    assert 'class="sbar-capzone" style="left: 69%"' in capped
    clamped = str(_macro("score")(140, "checked"))
    assert 'class="sbar-fill" style="width: 100%"' in clamped


def test_verdict_mark_carries_shape_and_word():
    """v2 contract (D11: the duplicate vmark() macro is gone; verdict() is the one mark): shape (an aria-hidden SVG)
    plus the word, on class="v v-<kind>"."""
    for verdict, word in (("strong", "Strong"), ("partial", "Partial"), ("gap", "Gap")):
        html = str(_macro("verdict")(verdict))
        assert f'class="v v-{verdict}"' in html and 'aria-hidden="true"' in html
        assert word in html


def _fit(score: int, gaps: list[str], *, capped: bool = True, line_id: str | None = "L4") -> dict:
    return {
        "source": "llm",
        "score": score,
        "band": "Medium",
        "capped": capped,
        "must_gaps": gaps,
        "requirements": [
            {
                "text": "Fictional payments",
                "must": True,
                "verdict": "strong",
                "evidence_line_id": line_id,
                "evidence_text": "Led a fictional checkout.",
            },
            *({"text": g, "must": True, "verdict": "gap"} for g in gaps),
        ],
    }


def _badge(fit: dict, **ctx) -> str:
    ctx.setdefault("jid", 7)
    return templates.env.get_template("partials/fit_badge.html").render(fit=fit, profile_id=1, **ctx)


def _lines(html: str, cls: str) -> list[str]:
    """The visible text of each `p.line.<cls>` (tags stripped, whitespace collapsed)."""
    found = re.findall(rf'<p class="line {cls}">(.*?)</p>', html, re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", f).split()) for f in found]


def test_fit_block_quotes_the_credited_line_and_names_the_cap():
    """RA-6: one cap line in DESIGN.md's form, its requirement's own trailing period trimmed."""
    html = _badge(_fit(69, ["Fictional PCI DSS compliance."]))
    assert 'class="onescore"' in html
    assert 'class="onescore-num" aria-hidden="true">69<' in html
    assert "sbar-cap" in html and "capped" in html
    assert "<q>Led a fictional checkout.</q>" in html
    assert "Fictional payments" in html
    assert 'href="/jobs/7?p=1#L4"' in html and ">[L4]</a>" in html  # RA-8: the token keeps the profile
    assert _lines(html, "cap") == [
        "Gap Capped at 69: Fictional PCI DSS compliance has no line in your resume."
    ]
    assert html.count("Capped") == 1
    first_pass = templates.env.get_template("partials/fit_badge.html").render(
        fit=None, jid=1, profile_id=1, match_score=74.4, skills=["Jira", "SQL"]
    )
    assert 'class="onescore"' in first_pass
    assert "estimate" in first_pass
    assert "Closest overlap" in first_pass
    assert "Not deep-checked yet" not in first_pass
    assert "skillchips" not in first_pass


def test_cap_line_names_the_first_gap_and_counts_the_rest():
    """RA-6: with several missing must-haves the cap line names the first and counts the rest (singular, plural)."""
    three = _badge(
        _fit(49, ["Fictional market launch experience.", "Fictional travel.", "Fictional audits."])
    )
    assert _lines(three, "cap") == [
        "Gap Capped at 49: Fictional market launch experience has no line in your resume, and 2 more."
    ]
    two = _badge(_fit(49, ["Fictional market launch experience..", "Fictional travel."]))
    assert _lines(two, "cap") == [
        "Gap Capped at 49: Fictional market launch experience has no line in your resume, and 1 more."
    ]
    for html in (three, two):
        assert html.count("Capped") == 1 and "must-haves missing" not in html
        assert html.count('class="line') == 2  # the cited line and the one cap line


def test_no_gap_line_on_a_card_that_is_not_capped():
    """RA-5: DESIGN.md allows a second line only when the score is capped."""
    html = _badge(_fit(74, ["Fictional nice-to-have."], capped=False))
    assert _lines(html, "cap") == []
    assert "must-have" not in html.replace("must-haves backed", "")
    assert html.count('class="line') == 1


def test_no_invented_token_without_a_line_id_and_no_job_1_fallback():
    """RA-20: a credited requirement with a quote but no line id shows no token (never a made-up [L4]); without a
    job id the token never points at job 1."""
    no_lid = _badge(_fit(81, [], capped=False, line_id=None))
    assert "<q>Led a fictional checkout.</q>" in no_lid
    assert 'class="tok"' not in no_lid and "[L4]" not in no_lid
    no_job = templates.env.get_template("partials/fit_badge.html").render(fit=_fit(81, [], capped=False))
    assert ">[L4]</a>" in no_job
    assert "/jobs/1#" not in no_job and "pop-j1-" not in no_job


STATS_A = {  # fictional index sizes
    "open_jobs": 712408,
    "week_jobs": 201377,
    "countries": 234,
    "sources": ["ashby", "greenhouse", "lever"],
    "updated_at": None,
}
STATS_B = {
    "open_jobs": 9031,
    "week_jobs": 1288,
    "countries": 57,
    "sources": ["greenhouse"],
    "updated_at": None,
}


def _section(page: str, marker: str) -> str:
    return page.split(marker, 1)[1].split("</section>", 1)[0]


def test_landing_is_the_cited_hero_with_an_annotated_fictional_specimen(client):
    """v2 contract (Plan D, D3, DR-024): one visible sentence-case headline, the intro, both actions (the real upload
    form and the sample link) and the fine print; the hero object is a fictional, labelled example result built from the
    D2 macros: a checked score with the cap tick on the same bar, a cited line with an [L4] token (link + popover) and a
    gap. Then the six sections of the prototype, ink close band, no v1 chart/lens/room."""
    page = client.get("/").text
    assert re.search(r'<h1 id="hero-h">Every job board, ranked by the lines in your resume\.</h1>', page)
    assert 'action="/start"' in page and 'enctype="multipart/form-data"' in page and 'name="file"' in page
    assert "data-autosubmit" in page and "Upload your resume" in page and "Try with a sample resume" in page
    assert "No account needed. PDF, DOCX or TXT up to 5 MB. Guest data is deleted after 24 hours." in page
    # v3 (plan Task B): the annotated specimen became the product window, three fictional ranked rows; its own
    # contract lives in tests/test_v3_landing.py
    spec = page.split('<div class="hero-window" role="group"', 1)[1].split('<p class="hw-caption">', 1)[0]
    assert 'aria-label="Example ranked feed, fictional"' in page
    assert (
        "Example: the ranked feed for Alex Rivera, product manager. Fictional resume, fictional jobs." in page
    )
    assert re.search(r'<a class="tok" href="#how" aria-describedby="pop-L4">\[L4\]</a>', spec)
    assert '<span class="pop" role="tooltip" id="pop-L4">' in spec
    assert f'class="sbar-cap" style="left: {CAP_ONE_GAP}%"' in spec  # the cap tick on the score's bar
    assert f"Score {CAP_ONE_GAP} out of 100, checked, capped at {CAP_ONE_GAP}." in spec
    assert '<span class="v v-strong">' in spec and '<span class="v v-gap">' in spec
    assert f"Capped at {CAP_ONE_GAP}:" in spec and "has no line in your resume." in spec
    clearer = _section(page, 'aria-labelledby="clearer-h"')
    assert (
        "Which is clearer, 1 or 2?" in clearer
        and "Illustration of the usual pattern, not a real product." in clearer
    )
    assert clearer.count('class="tok"') == 2 and '<span class="v v-partial">' in clearer
    how = _section(page, '<section class="band" id="how"')
    assert "How the 100 points split" in how and how.count('<th scope="row">') == 7
    assert f"caps the score at {CAP_ONE_GAP}" in how and f"cap it at {CAP_MULTI_GAP}" in how
    promises = _section(page, 'aria-labelledby="priv-h"')
    assert promises.count("<li>") == 6 and 'href="/delete"' in promises and 'href="/privacy"' in promises
    close = _section(page, '<section class="close"')
    assert "See your ranked jobs in under a minute." in close and 'href="/demo"' in close
    assert f"Your first fit check is free, then {GUEST_DAILY_LIMIT} a day" in close  # DR-044
    for gone in (
        "chart-rows",
        'class="lens"',
        'class="hero room"',
        'visually-hidden">Every job board',
        "duo-red",
        "slip",
    ):
        assert gone not in page, gone
    assert '<header class="topbar">' in page and '<details class="menu-m">' in page  # v2 paper bar (D2)
    assert '<meta name="theme-color" content="#0f1419">' in page
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", page) and not re.search(r"\son[a-z]+=", page)


def test_landing_privacy_line_says_only_what_the_privacy_page_says(client):
    """RD17: the trial counters keep the client IP for 7 days, so the landing may not claim the counts carry no personal
    data; the promise line restates what /privacy says (no ad pixels; never sold or shared). DR-027 dropped the "no
    third-party analytics" promise: /privacy names PostHog in its own Product analytics section instead."""
    promises = _section(client.get("/").text, 'aria-labelledby="priv-h"')
    assert "carry no personal data" not in promises
    assert (
        "<strong>No ads, no resale</strong> <span>No ad pixels, and your data is never sold or shared.</span>"
        in promises
    )
    assert "third-party analytics" not in promises and "trackers" not in promises
    privacy = client.get("/privacy").text
    assert "Sell or share your data" in privacy and "<li>Use ad pixels.</li>" in privacy
    assert "third-party analytics" not in privacy and "trackers" not in privacy
    analytics = privacy.split('<h2 id="analytics">Product analytics</h2>', 1)[1].split("<h2", 1)[0]
    assert "PostHog, in the United States" in analytics and "Delete my data also removes" in analytics
    assert privacy.index('id="analytics"') < privacy.index("What we never do")


def test_landing_counts_come_from_the_stats_context(client, monkeypatch):
    """RD12: the sources band shows the index's own numbers, never copy: two stats dicts, two sets of numbers; the
    sync phrase appears only when the context has a sync time; no stats at all says so."""
    from datetime import UTC, datetime, timedelta

    from joblens.web import stats as web_stats

    synced = (datetime.now(UTC) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setattr(
        web_stats, "index_stats", lambda conn, key="default": {**STATS_A, "updated_at": synced}
    )
    a = _section(client.get("/").text, 'aria-labelledby="src-h"')
    assert "712,408" in a and "201,377" in a and "234" in a and "Synced 3 h ago" in a
    assert re.search(r'<span class="big">3</span><span class="lbl">live sources</span>', a)
    assert re.findall(r"<li>([^<]+)</li>", a.split('class="src-chips"', 1)[1]) == [
        "Ashby",
        "Greenhouse",
        "Lever",
    ]
    monkeypatch.setattr(web_stats, "index_stats", lambda conn, key="default": STATS_B)
    b = _section(client.get("/").text, 'aria-labelledby="src-h"')
    assert "9,031" in b and "1,288" in b and '<span class="big">57</span>' in b and "712,408" not in b
    assert re.search(r'<span class="big">1</span><span class="lbl">live source</span>', b)
    assert "Synced" not in b  # no sync time in the context: the phrase is omitted, not invented
    monkeypatch.setattr(web_stats, "index_stats", lambda conn, key="default": None)
    none = _section(client.get("/").text, 'aria-labelledby="src-h"')
    assert "Index counts are unavailable right now." in none and 'class="counts"' not in none


def test_brand_favicon_is_the_j_loupe():
    """Logo 3 (J-loupe, picked 2026-10-31): ink tile, white J, lamp evidence dot; red and green never appear."""
    svg = (STATIC / "favicon.svg").read_text()
    assert "#0f1419" in svg and "#ffb000" in svg and 'stroke="#fff"' in svg
    assert "#f05a4f" not in svg and "#46b873" not in svg
    macros = (STATIC.parent / "templates" / "_macros.html").read_text()
    assert "#f05a4f" not in macros and "#46b873" not in macros
    assert not (STATIC / "fonts" / "optician-sans.woff2").exists()  # the v1 face is deleted (D11, RD-D11-1)
    assert (STATIC / "fonts" / "OFL-atkinson-next.txt").exists() and (
        STATIC / "fonts" / "OFL-atkinson-mono.txt"
    ).exists()


def test_stylesheet_requests_nothing_external():
    css = (STATIC / "app.css").read_text()
    assert not re.search(r"https?://", css)
    assert "bricolage" not in css.lower()
