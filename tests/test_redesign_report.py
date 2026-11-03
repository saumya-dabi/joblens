"""Redesign: the job detail page, the JD Fit report and Check any JD keep the v2 class contract (DESIGN.md v2: the
one-score macro, the shared evidence-map rows with line ids, the receipt), render the citation server-side, and style
every report state. Fictional data only."""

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
    assert '<table class="receipt">' in html
    assert "Must-haves (count double)" in html and "Nice to have" in html
    assert '<div class="emap">' in html and '<div class="emap-head">' in html
    assert '<div class="erow">' in html and '<div class="wire">' in html
    assert 'class="tok"' in html and 'aria-describedby="pop-L1"' in html
    assert re.search(r'<div class="erow">\s*<div class="ask">', html)
    # receipt table groups must-haves first, then nice-to-have
    receipt_reqs = re.findall(r'<td class="req">([^<]+)</td>', html)
    assert receipt_reqs == [
        "Fictional LLM feature in production",
        "Fictional Swift on iOS",
        "Fictional SQL and analytics",
    ]
    # evidence map displays requirements in posting order (R1, R2, R3)
    emap_reqs = re.findall(r'<div class="ask">\s*<span class="r">([^<]+)</span>', html)
    assert emap_reqs == [
        "Fictional SQL and analytics",
        "Fictional LLM feature in production",
        "Fictional Swift on iOS",
    ]


def test_inline_citation_is_always_server_rendered():
    """Each evidence row quotes its line server-side; the first row citing a line carries the line's id (the anchor
    the [L1] tokens link to, RA-9), and the uncited lines listed under the map carry theirs."""
    html = _done()
    assert (
        '<p class="has" id="L1"><span class="lid">L1</span><q>Shipped a fictional RAG support assistant to 2,000'
        " customers.</q></p>" in html
    )
    assert '<span class="lid" id="L2">L2</span>' in html  # an uncited line, still addressable
    assert html.count('href="#L1"') >= 1 and html.count('id="L1"') == 1
    assert '<p class="has none">No line in the resume supports this.</p>' in html
    assert html.count('class="has') == len(REQS)


def test_summary_uses_the_cap_gauge_and_tallies():
    html = _done()
    assert 'class="summary"' in html
    assert '<span class="bignum">69</span>' in html
    assert "checked · <span>capped</span>" in html
    assert 'class="bar"' in html and 'class="capzone"' in html and 'class="cap"' in html
    assert 'class="scale"' in html and "cap 69" in html
    assert 'class="tallies"' in html and 'class="v v-strong"' in html
    assert 'class="capnote"' in html and "Capped at 69." in html


def test_tailored_bullets_and_talking_points_markup():
    html = _done()
    assert '<ul class="bullets">' in html and 'class="from"' in html and 'class="text"' in html
    assert 'class="guard pass"' in html and "No new numbers or skills" in html
    assert 'class="guard fail"' in html and "Rewrite rejected: adds 45" in html
    assert "<b>1 of 2</b> pass the guard" in html
    assert (
        '<button class="btn btn-quiet" type="button" data-copy-bullets hidden>Copy the 1 passing bullet</button>'
        in html
    )  # RA-30: hidden until the script can copy; the result is said in #copy-status
    assert '<p class="visually-hidden" id="copy-status" role="status" aria-live="polite"></p>' in html
    assert '<div class="talk">' in html and 'class="say"' in html
    assert 'class="dont"' in html and "Don't claim experience with this" in html


def test_states_generating_fallback_error_and_limit():
    gen = _body(st="running", active=True)
    assert 'hx-get="/fit/r1/status"' in gen and 'hx-trigger="every 2s"' in gen and 'class="skel-map"' in gen
    assert "spinner" not in gen
    fb = _body(st="fallback", fallback_note="The AI step was busy.")
    assert "No resume citations this time" in fb and "The AI step was busy." in fb and "wiremap" not in fb
    err = _body(st="error", rep={"id": "r1", "job_id": 7, "note": "timeout"})
    assert "The report stopped early" in err and 'href="/jobs/7/fit"' in err
    lim = _body(
        st="fallback",
        trial_blocked=True,
        trial_note="You've used today's 3 free deep checks.",
        providers=[{"id": "google", "name": "Google"}],
    )  # fmt: skip
    assert (
        "You&#39;ve used today&#39;s 3 free deep checks." in lim
        and 'class="panel state limit fit-trial"' in lim
    )
    assert (
        'href="/signin?next=/fit/r1" data-signin' in lim and "We never ask for a job-board password." in lim
    )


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


def test_job_detail_renders_the_report_grid_evidence_rows_and_side_rail():
    """v2 job page (RA-13): the one-score macro (no gauge, no band words) and the report's evidence-map rows, each
    cited line with its id; fit.css only (fitmap.js is gone)."""
    fit = {
        **FIT,
        "requirements": [
            {**r, "evidence_text": "Fictional line." if r["evidence_line_id"] else None} for r in REQS
        ],
    }
    html = _job_page(fit=fit)
    assert 'class="jobhead"' in html and '<p class="co">' in html and '<p class="crumbs">' in html
    assert 'class="report-grid"' in html and '<aside class="rail"' in html and 'id="track-box"' in html
    assert html.count('class="onescore"') == 1 and "Score 69 out of 100, checked, capped at 69." in html
    assert "gauge" not in html and "Low fit" not in html and "Medium fit" not in html
    assert "Evidence map" in html and '<div class="emap">' in html and html.count('<div class="erow">') == 3
    assert '<p class="has" id="L1">' in html and '<p class="has" id="L3">' in html
    assert html.count('<p class="has none">') == 1
    assert 'href="/jobs/7/fit"' in html and "Full fit report" in html and "Deep checks" in html
    assert static_link(html, "fit.css") and "fitmap" not in html

    with_sources = _job_page(
        sources=[{"source_id": "greenhouse", "source_url": "https://boards.example.com", "gone": False}]
    )
    assert "Seen on" in with_sources and "Greenhouse" in with_sources and "Where it was seen" in with_sources
    assert "(opens in a new tab)" in with_sources


def test_job_detail_single_score_invariant():
    sc = {"score": 82, "components": {}, "evidence": {}}
    fit = {
        **FIT,
        "requirements": [
            {**r, "evidence_text": "Fictional line." if r["evidence_line_id"] else None} for r in REQS
        ],
    }
    # When a deep check exists (fit with requirements), the rail hides the first-pass estimate breakdown
    with_fit = _job_page(fit=fit, score=sc)
    assert 'class="panel side-score"' not in with_fit
    assert "Estimate" not in with_fit

    # When no deep check exists, the rail renders the Estimate breakdown
    without_fit = _job_page(fit=None, score=sc)
    assert 'class="panel side-score"' in without_fit
    assert "Estimate" in without_fit
    assert "The first-pass estimate that ranks your feed" in without_fit


def test_job_detail_banners_and_no_fit_state():
    closed = _job_page(closed_at="2026-10-01")
    # RA-23: closed is a fact, not a verdict: the neutral banner, never the gap colour
    assert 'class="banner banner-closed job-banner"' in closed and "This posting has closed." in closed
    assert "banner-gap" not in closed
    hidden = _job_page(visible=False)
    assert 'class="banner banner-muted job-banner"' in hidden
    assert "Upload a resume to see how you fit this job" in hidden and "emap" not in hidden


def static_link(html: str, name: str) -> bool:
    return re.search(rf'/static/{re.escape(name)}(\?v=\w+)?"', html) is not None


def test_report_assets_are_csp_safe():
    """No inline script or handler on the job page, the report or Check a JD (they ship no page script at all since
    fitmap.js went, RA-13), no inline style the CSP would block, and fit.css carries the v2 report classes."""
    assert not (STATIC / "fitmap.js").exists()
    for name in ("job.html", "fit_report.html", "check.html", "partials/fit_report_body.html"):
        src = (TEMPLATES / name).read_text()
        assert "<script>" not in src and not re.search(r"\son[a-z]+=", src), name
    body_src = (TEMPLATES / "partials/fit_report_body.html").read_text()
    assert 'style="margin-top:0"' not in body_src
    assert 'style="margin-top:14px"' not in body_src
    assert 'style="color:var(--ink-3)' not in body_src
    css = (STATIC / "fit.css").read_text()
    assert "#8f300a" not in css
    assert "var(--gap-ink)" in css
    assert ".bullet-actions" in css
    assert ".talk .kind" in css
    for cls in (".summary", ".jsum", ".capnote", ".receipt", ".emap", ".erow", ".bullets", ".talk", ".skel"):
        assert cls in css, cls
    for dead in (".wiremap", ".wires", ".reqcard", ".rline", ".tailor", ".mapfilters", ".cite-inline"):
        assert dead not in css, dead
    assert "@media (max-width: 860px)" in css and "prefers-reduced-motion" in css


def test_fit_report_side_rail_renders_where_it_was_seen():
    job = {
        "id": 7,
        "title": "Fictional PM",
        "company_name": "Fictional Co",
        "sources": [{"source_id": "linkedin", "source_url": "https://example.com/job/7", "gone": False}],
    }
    html = _body(job=job, fit=FIT, mv=fit_report.map_view(FIT, resume_lines(RESUME)))
    assert "Where it was seen" in html
    assert "Linkedin" in html
    assert 'href="https://example.com/job/7"' in html


def test_job_row_populates_sources(tmp_path):
    from starlette.requests import Request

    from joblens.db import connect, migrate
    from joblens.web.fit import _job_row

    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    migrate(conn)
    conn.execute(
        "INSERT INTO jobs(id, fingerprint, title, company_name, description_text) VALUES (1, 'fp1', 'Dev', 'Co', 'desc')"
    )
    conn.execute("INSERT OR IGNORE INTO sources(id, kind) VALUES ('linkedin', 'api')")
    conn.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, source_url) VALUES (1, 'linkedin', 'ext1', 'https://linkedin.com/jobs/1')"
    )
    conn.commit()

    class DummyApp:
        state = type("State", (), {"db": conn})()

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/fit/1",
        "headers": [],
        "app": DummyApp(),
    }
    req = Request(scope)
    job = _job_row(req, 1)
    assert job is not None
    assert "sources" in job
    assert len(job["sources"]) == 1
    assert job["sources"][0]["source_id"] == "linkedin"
    assert job["sources"][0]["source_url"] == "https://linkedin.com/jobs/1"
    conn.close()


def test_fit_report_full_page_renders_with_sources():
    job = {
        "id": 7,
        "title": "Fictional PM",
        "company_name": "Fictional Co",
        "sources": [{"source_id": "linkedin", "source_url": "https://example.com/job/7", "gone": False}],
    }
    rep = {
        "id": "r1",
        "job_id": 7,
        "note": "",
        "title": "Fictional PM",
        "company": "Fictional Co",
        "status": "done",
    }
    settings = SimpleNamespace(absolute_url=lambda p: "https://getjoblens.vercel.app" + p)
    html = templates.env.get_template("fit_report.html").render(
        start=False,
        rep=rep,
        job=job,
        st="done",
        active=False,
        fit=None,
        mv=None,
        tailoring=None,
        stage2={},
        trial_blocked=False,
        trial_note="",
        providers=[],
        fallback_note="",
        resume_label="your resume",
        next_url="/fit/r1",
        saved_status=None,
        saved_note=None,
        trial={"is_guest": True, "remaining": 3},
        settings=settings,
        canonical="",
        og_image="",
        view=view,
        page="fit",
    )
    assert "Where it was seen" in html
    assert "Linkedin" in html
