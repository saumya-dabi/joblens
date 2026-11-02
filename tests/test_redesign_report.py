"""Redesign wave 2a: the job detail page, the JD Fit report and Check any JD keep the wire-map class contract
(REDESIGN_PLAN step 9), render the inline citation server-side, and style every report state. Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from joblens.match.jdfit import report as fit_report
from joblens.match.jdfit.lines import resume_lines
from joblens.web import view
from joblens.web.router import templates

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "joblens" / "web" / "templates"

RESUME = """FICTIONAL synthetic test resume, not a real person
Product Manager - Fictional Payments Co | Jan 2021 - Present
- Shipped a fictional RAG support assistant to 2,000 customers.
- Led a fictional pod of 9 engineers and designers.
- Ran fictional SQL funnel analysis and A/B tests on onboarding.
"""
REQS = [
    {"text": "Fictional SQL and analytics", "must": False, "verdict": "partial", "evidence_line_id": "L3"},
    {
        "text": "Fictional LLM feature in production",
        "must": True,
        "verdict": "strong",
        "evidence_line_id": "L1",
    },
    {"text": "Fictional Swift on iOS", "must": True, "verdict": "gap", "evidence_line_id": None},
]
FIT = {
    "score": 69,
    "band": "Medium",
    "capped": True,
    "must_gaps": ["Fictional Swift on iOS"],
    "requirements": REQS,
}
TAILOR = {
    "raw_rewrites": 2,
    "bullets": [
        {"line_id": "L1", "source": "Shipped a fictional RAG support assistant to 2,000 customers.", "status": "ok",
         "rewrite": "Shipped a fictional LLM assistant to 2,000 customers.", "section": None, "targets": []},
        {"line_id": "L3", "source": "Ran fictional SQL funnel analysis.", "status": "rejected", "reason": "adds 45",
         "raw_rewrite": "Ran SQL lifting conversion 45%.", "section": None, "targets": []},
    ],
    "gap_points": [{"requirement": "Fictional Swift on iOS", "must": True, "point": "Say iOS isn't on the resume."}],
}  # fmt: skip


def _body(**ctx) -> str:
    base = {
        "rep": {"id": "r1", "job_id": 7, "note": ""},
        "st": "done",
        "active": False,
        "fit": None,
        "mv": None,
        "tailoring": None,
        "stage2": {},
        "trial_blocked": False,
        "trial_note": "",
        "providers": [],
        "fallback_note": "",
        "resume_label": "your resume",
        "next_url": "/fit/r1",
    }
    base.update(ctx)
    return templates.env.get_template("partials/fit_report_body.html").render(**base)


def _done() -> str:
    return _body(fit=FIT, mv=fit_report.map_view(FIT, resume_lines(RESUME)), tailoring=TAILOR)


def test_report_emits_the_wire_map_class_contract():
    html = _done()
    assert re.search(r'<div class="wiremap" id="wiremap"', html)
    assert '<svg class="wires" aria-hidden="true"' in html
    cards = re.findall(
        r'<li class="reqcard v-(strong|partial|gap)[^"]*" tabindex="0" data-id="(R\d+)" data-ev="([^"]*)"',
        html,
    )
    assert sorted(v for v, _, _ in cards) == ["gap", "partial", "strong"]
    assert ("gap", "R3", "") in cards and ("strong", "R2", "L1") in cards
    assert re.search(r'<li class="rline" id="line-L1" data-id="L1">', html)
    assert html.count('<button type="button" aria-pressed=') == 3 and 'class="mapfilters"' in html
    # posting order within each group (must-haves first), not verdict order
    assert [i for _, i, _ in cards] == ["R2", "R3", "R1"]


def test_inline_citation_is_always_server_rendered():
    html = _done()
    assert '<p class="cite-inline"><strong>L1</strong> Shipped a fictional RAG support assistant' in html
    assert '<p class="cite-inline cite-none">No line in the resume supports this.</p>' in html
    assert html.count('class="cite-inline') == len(REQS)


def test_summary_uses_the_cap_gauge_and_tallies():
    html = _done()
    assert 'class="gauge g-partial gauge-big"' in html and "capline" in html and "cap 69" in html
    assert (
        'aria-label="Fit score 69 out of 100, medium fit, capped at 69 because one must-have is missing"'
        in html
    )
    assert 'class="tally"' in html and 'class="capnote"' in html


def test_tailored_bullets_and_talking_points_markup():
    html = _done()
    assert '<ol class="tailor">' in html and 'class="from"' in html and 'class="to"' in html
    assert 'class="guard ok"' in html and 'class="guard flag"' in html and "Rewrite rejected: adds 45" in html
    assert "1 of 2 pass the guard" in html
    assert re.search(r'<div class="talk">\s*<article class="v-gap is-must">', html) and 'class="say"' in html
    assert 'class="dont"' in html


def test_states_generating_fallback_error_and_limit():
    gen = _body(st="running", active=True)
    assert 'hx-get="/fit/r1/status"' in gen and 'hx-trigger="every 2s"' in gen and 'class="skel-map"' in gen
    assert "spinner" not in gen
    fb = _body(st="fallback", fallback_note="The AI step was busy.")
    assert "No resume citations this time" in fb and "The AI step was busy." in fb and "wiremap" not in fb
    err = _body(st="error", rep={"id": "r1", "job_id": 7, "note": "timeout"})
    assert "The report stopped early" in err and 'href="/jobs/7/fit"' in err
    lim = _body(
        st="fallback", trial_blocked=True, trial_note="You've used today's 3 free AI checks.",
        providers=[{"id": "google", "name": "Google"}],
    )  # fmt: skip
    assert (
        "You&#39;ve used today&#39;s 3 free AI checks." in lim
        and 'class="panel state limit fit-trial"' in lim
    )
    assert 'href="/auth/login/google?next=/fit/r1"' in lim and "We never ask for a job-board password." in lim


def _job_page(**job) -> str:
    settings = SimpleNamespace(absolute_url=lambda p: "https://getjoblens.vercel.app" + p)
    base = {
        "id": 7, "title": "Fictional PM", "company_name": "Fictional Co", "location_raw": "Pune", "workplace": "remote",
        "sources": [], "visible": True, "closed_at": None, "description_text": "FICTIONAL posting.",
        "apply_url": "https://example.com/apply", "score": None, "fit": None,
    }  # fmt: skip
    base.update(job)
    return templates.env.get_template("job.html").render(
        job=base, profile_id=None, saved_status=None, saved_note=None, use_llm=True, view=view, page="job",
        settings=settings, canonical="", og_image="",
    )  # fmt: skip


def test_job_detail_renders_the_report_grid_wire_map_and_side_rail():
    fit = {
        **FIT,
        "requirements": [
            {**r, "evidence_text": "Fictional line." if r["evidence_line_id"] else None} for r in REQS
        ],
    }
    html = _job_page(fit=fit)
    assert 'class="jobhead"' in html and '<p class="co">' in html and '<p class="crumbs">' in html
    assert 'class="report-grid"' in html and '<aside class="rail"' in html and 'id="track-box"' in html
    assert "Evidence map" in html and 'id="wiremap"' in html and html.count('class="cite-inline') == 3
    assert re.search(r'<li class="rline" data-id="L1">', html) and 'data-ev="L3"' in html
    assert 'href="/jobs/7/fit"' in html and "Full fit report" in html and "Deep checks" in html
    assert static_link(html, "fit.css") and static_link(html, "fitmap.js")

    with_sources = _job_page(
        sources=[{"source_id": "greenhouse", "source_url": "https://boards.example.com", "gone": False}]
    )
    assert "Seen on" in with_sources and "Greenhouse" in with_sources and "Where it was seen" in with_sources


def test_job_detail_banners_and_no_fit_state():
    closed = _job_page(closed_at="2026-10-01")
    assert 'class="banner banner-gap job-banner"' in closed and "This posting has closed." in closed
    hidden = _job_page(visible=False)
    assert 'class="banner banner-muted job-banner"' in hidden
    assert "Upload a resume to see how you fit this job" in hidden and "wiremap" not in hidden


def static_link(html: str, name: str) -> bool:
    return re.search(rf'/static/{re.escape(name)}(\?v=\w+)?"', html) is not None


def test_report_assets_are_csp_safe():
    js = (STATIC / "fitmap.js").read_text()
    assert ".wiremap" not in js or "data-fitmap" in js
    assert (
        "innerHTML" not in js
        and "eval(" not in js
        and "http" not in js.replace("http://www.w3.org/2000/svg", "")
    )
    for name in ("job.html", "fit_report.html", "check.html", "partials/fit_report_body.html"):
        src = (TEMPLATES / name).read_text()
        assert "<script>" not in src and not re.search(r"\son[a-z]+=", src), name
    css = (STATIC / "fit.css").read_text()
    for cls in (
        ".wiremap",
        ".wires",
        ".reqcard",
        ".rline",
        ".tailor",
        ".talk",
        ".mapfilters",
        ".cite-inline",
        ".skel",
    ):
        assert cls in css, cls
    assert "@media (max-width: 860px)" in css and "prefers-reduced-motion" in css
