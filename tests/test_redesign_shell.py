"""Redesign (optician chart): the landing hero, the cap gauge macro, the feed card's fit block and the brand assets.
Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path

from joblens.match.jdfit.engine import CAP_MULTI_GAP, CAP_ONE_GAP
from joblens.web.router import templates

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"


def _macro(name: str):
    return getattr(templates.env.get_template("_macros.html").module, name)


def test_gauge_fills_to_the_score_and_marks_the_cap():
    plain = str(_macro("gauge")(81, "strong"))
    assert 'class="gauge g-strong"' in plain and 'aria-hidden="true"' in plain
    assert 'stroke-dasharray="127.23 999"' in plain  # 157.08 * 0.81
    assert "capzone" not in plain and "capline" not in plain
    assert 'href="#gauge-ticks"' in plain
    capped = str(_macro("gauge")(69, "partial", cap=CAP_ONE_GAP))
    assert 'stroke-dasharray="0 108.39 48.69 999"' in capped  # cap zone from 69 to 100
    assert 'transform="rotate(34.2 60 60)"' in capped  # cap line at 69 on the 0-100 arc
    assert "capline" in str(_macro("gauge")(30, "gap", cap=CAP_MULTI_GAP))
    clamped = str(_macro("gauge")(140, "match"))
    assert 'stroke-dasharray="157.08 999"' in clamped


def test_vmark_carries_shape_and_word():
    for verdict, word in (("strong", "Strong"), ("partial", "Partial"), ("gap", "Gap")):
        html = str(_macro("vmark")(verdict))
        assert 'class="vmark" aria-hidden="true"' in html and f'<span class="vword">{word}</span>' in html


def test_fit_block_quotes_the_credited_line_and_names_the_cap():
    fit = {
        "source": "llm",
        "score": 69,
        "band": "Medium",
        "capped": True,
        "must_gaps": ["Fictional PCI DSS compliance"],
        "requirements": [
            {
                "text": "Fictional payments",
                "must": True,
                "verdict": "strong",
                "evidence_text": "Led a fictional checkout.",
            },
            {"text": "Fictional PCI DSS compliance", "must": True, "verdict": "gap"},
        ],
    }
    html = templates.env.get_template("partials/fit_badge.html").render(fit=fit, jid=1, profile_id=1)
    assert "g-partial" in html and "capline" in html
    assert "<q>Led a fictional checkout.</q>" in html
    assert "Capped: 1 must-have missing (Fictional PCI DSS compliance)" in html
    assert f"capped at {CAP_ONE_GAP}" in html
    first_pass = templates.env.get_template("partials/fit_badge.html").render(
        fit=None, jid=1, profile_id=1, match_score=74.4, skills=["Jira", "SQL"]
    )
    assert "g-match" in first_pass and "first pass" in first_pass and "Not deep-checked yet" in first_pass
    assert '<span class="chip">Jira</span>' in first_pass


def test_landing_renders_the_chart_hero(client):
    page = client.get("/").text
    assert '<section class="hero room"' in page and 'class="chart-rows" aria-hidden="true"' in page
    assert re.search(r'<h1 id="hero-h" class="visually-hidden">Every job board, one lens\.', page)
    assert 'action="/start"' in page and 'enctype="multipart/form-data"' in page and 'name="file"' in page
    assert 'class="lens" aria-hidden="true"' in page
    assert f"capped at {CAP_ONE_GAP}" in page and f"capped at {CAP_MULTI_GAP}" in page
    assert (
        '<header class="topbar">' in page and '<details class="menu-m">' in page
    )  # v2 paper bar (Plan D, D2)
    assert '<meta name="theme-color" content="#0f1419">' in page


def test_brand_favicon_is_the_j_loupe():
    """Logo 3 (J-loupe, picked 2026-10-31): ink tile, white J, lamp evidence dot; red and green never appear."""
    svg = (STATIC / "favicon.svg").read_text()
    assert "#0f1419" in svg and "#ffb000" in svg and 'stroke="#fff"' in svg
    assert "#f05a4f" not in svg and "#46b873" not in svg
    macros = (STATIC.parent / "templates" / "_macros.html").read_text()
    assert "#f05a4f" not in macros and "#46b873" not in macros
    assert (STATIC / "fonts" / "optician-sans.woff2").stat().st_size < 20_000
    assert (STATIC / "fonts" / "OPTICIAN-SANS-LICENSE.md").exists()


def test_stylesheet_requests_nothing_external():
    css = (STATIC / "app.css").read_text()
    assert not re.search(r"https?://", css)
    assert "bricolage" not in css.lower()
