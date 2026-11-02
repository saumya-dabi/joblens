"""Redesign fix Batch 3 (audit RA-8, RA-9, RA-10, RA-11, RA-12, RA-13, RA-17, RA-18, RA-21, RA-29): the job page, the
fit page and the full fit report.

- RA-8: card tokens and every "Back to the job" link keep the profile (`?p=`); the job page falls back to the session's
  own profile when `?p` is absent (never another session's).
- RA-9: every citation token's href resolves to an element on its target page (the v2 anchor contract).
- RA-13 / RA-18: the job page uses the one-score macro and the report's evidence-map rows; no gauge, band words or
  fitmap.js anywhere in the templates.
- RA-10: one count in the deep-check cost line, with correct plurals.
- RA-11 / RA-12: phone heads stack; "Back to the job" points left.
- RA-21: the cap note never says "applies" when the cap doesn't lower the score.
- RA-29: visitors without a profile see "Sample feed" in the breadcrumb.

Fictional data only: the synthetic index, the fictional sample resume and test-local fixture fits.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from joblens.match.jdfit import report as fit_report
from joblens.match.jdfit.lines import resume_lines
from joblens.web import view
from joblens.web.router import reset_pop_ids, templates
from tests.test_redesign_feed_cards import chrome, page_file, show  # noqa: F401 - pytest fixture
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "joblens" / "web" / "templates"
STATIC = ROOT / "joblens" / "web" / "static"
SETTINGS = SimpleNamespace(absolute_url=lambda p: "https://getjoblens.vercel.app" + p)

RESUME = """FICTIONAL synthetic test resume, not a real person
Product Manager - Fictional Payments Co | Jan 2021 - Present
- Shipped a fictional RAG support assistant to 2,000 customers.
- Led a fictional pod of 9 engineers and designers.
- Ran fictional SQL funnel analysis and A/B tests on onboarding.
"""
LINES = {ln.id: ln.text for ln in resume_lines(RESUME)}
REQS = [
    {"text": "Fictional SQL and analytics.", "must": False, "verdict": "partial", "evidence_line_id": "L3"},
    {
        "text": "Fictional LLM feature in production.",
        "must": True,
        "verdict": "strong",
        "evidence_line_id": "L1",
    },
    {"text": "Fictional team leadership.", "must": True, "verdict": "strong", "evidence_line_id": "L1"},
    {"text": "Fictional Swift on iOS.", "must": True, "verdict": "gap", "evidence_line_id": None},
]
FIT = {
    "source": "llm",
    "score": 69,
    "band": "Medium",
    "capped": True,
    "must_gaps": ["Fictional Swift on iOS."],
    "requirements": [
        {**r, "evidence_text": LINES.get(r["evidence_line_id"]) if r["evidence_line_id"] else None}
        for r in REQS
    ],
}


@pytest.fixture(autouse=True)
def _fresh_pop_ids():
    """Popover ids count per render; leave the counter clean so later modules' direct renders start at pop-L1."""
    reset_pop_ids()
    yield
    reset_pop_ids()


def _job(**over) -> dict:
    base = {
        "id": 7, "title": "Fictional PM", "company_name": "Fictional Co", "location_raw": "Pune",
        "workplace": "remote", "sources": [], "visible": True, "closed_at": None,
        "description_text": "FICTIONAL posting.", "apply_url": "https://example.com/apply", "score": None, "fit": None,
    }  # fmt: skip
    base.update(over)
    return base


def job_page(profile_id=None, **job) -> str:
    reset_pop_ids()
    return templates.env.get_template("job.html").render(
        job=_job(**job), profile_id=profile_id, saved_status=None, saved_note=None, use_llm=True, view=view,
        page="job", settings=SETTINGS, canonical="", og_image="",
    )  # fmt: skip


def card(profile_id=None, fit=FIT) -> str:
    reset_pop_ids()
    item = {"job_id": 7, "title": "Fictional PM", "company_name": "Fictional Co", "score": 74, "fit": fit,
            "fresh_at": "2026-11-01T02:00:00Z", "sources": []}  # fmt: skip
    return templates.env.get_template("partials/job_card.html").render(it=item, profile_id=profile_id)


def _report_ctx(fit=FIT, **over) -> dict:
    ctx = {
        "rep": {"id": "r1", "job_id": 7, "note": "", "title": "Fictional PM", "company": "Fictional Co"},
        "st": "done", "active": False, "fit": fit, "mv": fit_report.map_view(fit, resume_lines(RESUME)) if fit else None,
        "tailoring": None, "stage2": {}, "trial_blocked": False, "trial_note": "", "providers": [],
        "fallback_note": "", "resume_label": "your resume", "next_url": "/fit/r1", "saved_status": None,
        "saved_note": None, "trial": {"is_guest": True, "remaining": 3}, "profile_id": None,
    }  # fmt: skip
    ctx.update(over)
    return ctx


def report_page(job=True, **over) -> str:
    reset_pop_ids()
    return templates.env.get_template("fit_report.html").render(
        start=False, job=_job() if job else None, settings=SETTINGS, canonical="", og_image="", view=view,
        page="fit", **_report_ctx(**over),
    )  # fmt: skip


def report_body(**over) -> str:
    reset_pop_ids()
    return templates.env.get_template("partials/fit_report_body.html").render(**_report_ctx(**over))


def tok_hrefs(html: str) -> list[str]:
    return re.findall(r'<a class="tok[^"]*" href="([^"]*)"', html)


def ids(html: str) -> list[str]:
    return re.findall(r'\sid="([^"]+)"', html)


# ------------------------------------------------------------------------------------------------ RA-8 profile


def test_card_token_href_keeps_the_profile():
    hrefs = tok_hrefs(card(profile_id=5))
    assert hrefs == ["/jobs/7?p=5#L1"], hrefs
    # the public sample feed has no profile: the token still links the job page, without ?p
    assert tok_hrefs(card(profile_id=None)) == ["/jobs/7#L1"]


def test_back_to_the_job_links_keep_the_profile():
    rep = report_page(profile_id=5)
    assert 'href="/jobs/7?p=5">' in rep and "Back to the job" in rep
    blocked = report_body(profile_id=5, trial_blocked=True, st="fallback")
    assert 'href="/jobs/7?p=5">Back to the job</a>' in blocked
    # without a profile (the sample resume) the link is the plain job page
    assert 'href="/jobs/7">' in report_page(profile_id=None)


def test_fit_page_and_report_pass_the_owned_profile(client):  # noqa: F811
    """/jobs/{id}/fit and /fit/{id} hand the session's own profile to their back links."""
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    start = client.get("/jobs/1/fit").text
    assert f'href="/jobs/1?p={pid}"' in start
    made = client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False)
    rid = re.search(r"/fit/([\w-]+)", made.headers["location"]).group(1)
    rep = client.get(f"/fit/{rid}").text
    assert f'href="/jobs/1?p={pid}"' in rep


def _demo_with_fits(client):  # noqa: F811 - a TestClient, not the fixture
    from tests.test_redesign_feed_truth import put_fits
    from tests.test_sample_feed import _sample_top_ids

    top = _sample_top_ids(client.app.state.db)
    put_fits(
        client.app.state.db,
        {
            jid: {"score": 81 - i, "gaps": ("Fictional Swift on iOS.",) if i % 2 else ()}
            for i, jid in enumerate(top)
        },
    )
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    return pid, top, client.get(f"/p/{pid}/feed").text


def test_job_page_without_p_shows_the_evidence_map_to_its_owner_and_upload_to_a_stranger(client):  # noqa: F811
    pid, top, _ = _demo_with_fits(client)
    owner = client.get(f"/jobs/{top[0]}").text
    assert 'class="emap"' in owner and "Upload a resume to see how you fit" not in owner
    assert '<meta name="robots" content="noindex">' in owner  # a page scored for a profile stays noindex
    assert f'href="/p/{pid}/feed">Your ranked jobs</a>' in owner
    client.cookies.clear()
    stranger = client.get(f"/jobs/{top[0]}").text
    assert 'class="emap"' not in stranger and "Upload a resume to see how you fit" in stranger
    # ?p of somebody else's profile never shows their fit
    assert 'class="emap"' not in client.get(f"/jobs/{top[0]}?p={pid}").text


# ------------------------------------------------------------------------------------------------ RA-9 anchors


def test_every_token_resolves_on_its_target_page_fixture_fit():
    """The v2 anchor contract: render a feed card, the job page and the report from one fixture fit; every .tok href
    names an element id that exists on the page it points at."""
    pages = {"/jobs/7": job_page(profile_id=5, fit=FIT), "/fit/r1": report_page(profile_id=5)}
    sources = {"card": card(profile_id=5), "job": pages["/jobs/7"], "report": pages["/fit/r1"]}
    checked = 0
    for name, html in sources.items():
        for href in tok_hrefs(html):
            parts = urlsplit(href)
            assert parts.fragment, f"{name}: token {href} has no fragment"
            target = pages[parts.path] if parts.path else html
            assert parts.fragment in ids(target), (
                f"{name}: {href} has no #{parts.fragment} on {parts.path or name}"
            )
            checked += 1
    assert checked >= 4  # the card's token plus the report's receipt tokens
    for html in sources.values():
        dup = [i for i in set(ids(html)) if ids(html).count(i) > 1]
        assert not dup, dup  # ids are unique per page


def test_every_cited_line_and_unused_line_has_an_id_on_job_page_and_report():
    job = job_page(fit=FIT)
    rep = report_page()
    for lid in ("L1", "L3"):
        assert f'id="{lid}"' in job and f'id="{lid}"' in rep
    assert 'id="L2"' in rep and 'id="L4"' not in job  # unused lines are listed (with ids) on the report only
    assert "#L4" not in "".join(tok_hrefs(rep))  # no default [L4]


def test_every_demo_feed_token_resolves_on_the_live_job_page(client):  # noqa: F811
    pid, _, feed = _demo_with_fits(client)
    hrefs = tok_hrefs(feed)
    assert len(hrefs) >= 5
    for href in hrefs:
        parts = urlsplit(href)
        if (
            parts.path == "/"
        ):  # the results header's example token explains itself on the landing's "how" section
            assert f'id="{parts.fragment}"' in client.get("/").text, href
            continue
        assert parts.query == f"p={pid}", href
        page = client.get(f"{parts.path}?{parts.query}").text
        assert f'id="{parts.fragment}"' in page, href


# ------------------------------------------------------------------------------------------------ RA-13 / RA-18


def test_job_page_uses_the_one_score_and_the_report_rows():
    html = job_page(fit=FIT, score={"score": 82, "components": {}, "evidence": {}})
    assert html.count('class="onescore"') == 1
    assert "Score 69 out of 100, checked, capped at 69." in html
    assert 'class="emap"' in html and html.count('<div class="erow"') == len(REQS)
    for bad in (
        "gauge",
        "biggauge",
        "bigband",
        "Low fit",
        "Medium fit",
        "wiremap",
        "reqcard",
        "fitmap",
        " band",
    ):
        assert bad not in html, bad
    assert "estimate" not in html.split('id="evidence"', 1)[1].split("</section>", 1)[0].lower()


def test_job_page_without_ai_citations_says_estimate_not_band():
    html = job_page(profile_id=3, fit={"source": "fallback", "score": 45, "band": "Low", "requirements": []})
    ev = html.split('id="evidence"', 1)[1].split("</section>", 1)[0]
    assert "band" not in ev.lower() and "first-pass" not in ev
    assert "estimate" in ev


def test_no_template_carries_v1_gauge_band_or_fitmap():
    """Grep guard (RA-13, RA-18): no template under joblens/web/templates says "band" as a fit label, "Low fit",
    "gauge" or "fitmap" (comments included, so a comment can't keep a dead name alive); fitmap.js is gone. Layout
    names ("band" sections, "connect-band", "out-of-band" swaps, comments about paper bands) aren't fit labels."""
    assert not (STATIC / "fitmap.js").exists()
    bad = []
    for f in sorted(TEMPLATES.rglob("*.html")):
        src = f.read_text()
        for word in ("Low fit", "gauge", "fitmap", "BAND_CLASS"):
            if word.lower() in src.lower():
                bad.append(f"{f.name}: {word}")
        # anywhere, comments included: a band as a fit label or a field
        for m in re.finditer(r"(?:\b(?:low|medium|high|first-pass|fit)\s+bands?\b|\.band\b)", src, re.I):
            bad.append(f"{f.name}: {m.group(0)}")
        # in markup and expressions (class names and layout comments about page bands aside): no word "band" at all
        text = re.sub(r'class="[^"]*"', "", re.sub(r"\{#.*?#\}", "", src, flags=re.S))
        for m in re.finditer(r"(?<![\w-])bands?(?![\w-])", text, re.I):
            bad.append(f"{f.name}: …{text[max(0, m.start() - 30) : m.end() + 10]}…")
    assert not bad, bad


def test_deep_check_bar_copy_says_estimate_not_band():
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {"status": "none", "n_done": 0, "n_total": 10, "fits": {}, "counts": {}}
    idle = tpl.render(deep=deep, profile_id=1, ids="", use_llm=False, message=None)
    assert "first-pass bands" not in idle and "estimates without citations" in idle
    counts = {"High": 0, "Medium": 10, "Low": 0, "capped": 0, "fallback": 10}
    done = tpl.render(
        deep={**deep, "status": "fallback", "fits": {i: {} for i in range(10)}, "counts": counts},
        profile_id=1, ids="", use_llm=False, message=None,
    )  # fmt: skip
    assert "these bands" not in done and "these scores stay estimates, without resume citations" in done


# ------------------------------------------------------------------------------------------------ RA-10 cost line


@pytest.mark.parametrize(
    ("left", "sentence"),
    [
        (3, "Uses 1 of your 3 deep checks left today."),
        (2, "Uses 1 of your 2 deep checks left today."),
        (1, "Uses your last deep check today."),
    ],
)
def test_trial_cost_line_counts_once(left, sentence):
    html = templates.env.get_template("partials/fit_trial_cost.html").render(
        trial={"is_guest": True, "remaining": left}
    )
    text = re.sub(r"<[^>]+>", "", html).strip()
    assert text == sentence, text
    assert "cost-left" not in html and "1 of your 1" not in html


# ------------------------------------------------------------------------------------------------ RA-21 cap copy


def test_report_cap_note_when_the_cap_does_not_lower_the_score():
    two = {**FIT, "score": 40, "capped": False, "must_gaps": ["Fictional Swift on iOS.", "Fictional Kotlin."]}
    two["requirements"] = [
        *FIT["requirements"],
        {"text": "Fictional Kotlin.", "must": True, "verdict": "gap"},
    ]
    html = report_body(fit=two)
    assert "2 must-haves are missing; the cap of 49 doesn't lower this score." in html
    assert "applies" not in html and "capped at 49" not in html.lower()  # incl. the screen-reader sentence
    one = {**FIT, "score": 60, "capped": False}
    html1 = report_body(fit=one)
    assert "1 must-have is missing; the cap of 69 doesn't lower this score." in html1
    assert "applies" not in html1


def test_report_cap_note_when_capped_keeps_the_capped_sentence():
    html = report_body()
    assert "<b>Capped at 69.</b>" in html and "doesn't lower" not in html


def test_job_page_cap_note_matches_the_report():
    html = job_page(fit={**FIT, "score": 60, "capped": False})
    assert "1 must-have is missing; the cap of 69 doesn't lower this score." in html
    assert "<b>Capped at 69.</b>" in job_page(fit=FIT)


# ------------------------------------------------------------------------------------------------ RA-29 crumbs


def test_breadcrumb_without_a_profile_is_the_sample_feed():
    html = job_page(profile_id=None)
    assert '<a href="/jobs/sample">Sample feed</a>' in html and "Your ranked jobs" not in html
    assert '<a href="/p/4/feed">Your ranked jobs</a>' in job_page(profile_id=4)


# ------------------------------------------------------------------------------------------------ RA-11 / RA-12


def test_back_arrow_points_left_by_rule():
    css = (STATIC / "app.css").read_text()
    assert re.search(r"\.flip\s*\{[^}]*transform:\s*scaleX\(-1\)", css)


def test_phone_fit_heads_stack_and_back_arrow_points_left(client, chrome, tmp_path):  # noqa: F811
    """RA-11 + RA-12 at 390 x 844: on the fit page and on the report the title and the job line never share a row,
    and the "Back to the job" arrow is mirrored (points left)."""
    client.get("/demo", follow_redirects=False)
    pages = {
        "start": (client.get("/jobs/1/fit").text, ".page-head h1", ".page-head .lead"),
        "report": (report_page(), ".jobhead h1", ".jobhead .co"),
        "pasted": (report_page(job=False, rep={"id": "r1", "job_id": None, "note": "", "title": "Fictional PM"}),
                   ".page-head h1", ".page-head .lead"),
    }  # fmt: skip
    for name, (html, title, line) in pages.items():
        f = page_file(html, tmp_path, f"{name}-390.html")
        show(chrome, f, 390, 844, mobile=True)
        m = chrome.eval(f"""(() => {{
          const r = s => document.querySelector(s).getBoundingClientRect().toJSON();
          const icon = document.querySelector('.crumbs a .icon');
          return {{ t: r({title!r}), l: r({line!r}), flip: icon ? getComputedStyle(icon).transform : null }};
        }})()""")
        assert m["l"]["top"] >= m["t"]["bottom"] - 0.5, (name, m)
        assert m["flip"] and m["flip"].startswith("matrix(-1"), (name, m)


# ------------------------------------------------------------------------------------------------ RA-17


def test_fit_css_carries_v2_classes_only():
    """fit.css keeps the v2 report classes and drops the v1 wire map, request cards, resume-line cards, map filters,
    inline cites and gauge rules (nothing renders them any more)."""
    css = (STATIC / "fit.css").read_text()
    for cls in (".receipt", ".emap", ".erow", ".summary", ".bullets", ".talk", ".skel", ".capnote"):
        assert cls in css, cls
    for dead in (".wiremap", ".wires", ".reqcard", ".rline", ".mapfilters", ".cite-inline", ".biggauge", ".gutter",
                 ".col-lines", ".tailor"):  # fmt: skip
        assert dead not in css, dead
    app = (STATIC / "app.css").read_text()
    assert ".gauge" not in app
