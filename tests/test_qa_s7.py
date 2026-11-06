"""S7 browser-QA fixes (evals/QA.md): each test pins one finding so it can't come back. Fictional data only: the
synthetic index and made-up resume from tests/test_web_pages.py, and invented requirement texts."""

from __future__ import annotations

import re

from joblens.web import view
from joblens.web.router import templates
from tests.test_web_pages import HX, env, plain  # noqa: F401 - pytest fixtures

# A deep-check result shaped like jdfit's FitResult.to_dict(): two must-have gaps, but the score is NOT capped
# (the gaps already pull the raw score under the cap), which is the case the evidence summary got wrong (QA-01).
UNCAPPED_GAPS_FIT = {
    "source": "llm",
    "score": 40,
    "band": "Low",
    "capped": False,
    "must_gaps": ["Fictional must-have one", "Fictional must-have two"],
    "requirements": [
        {"text": "Fictional must-have one", "must": True, "verdict": "gap", "reason": "not assessed"},
        {
            "text": "Fictional must-have two",
            "must": True,
            "verdict": "gap",
            "reason": "credit revoked (no overlap): Shipped a fictional product end to end.",
        },
        {
            "text": "Fictional nice-to-have",
            "must": False,
            "verdict": "strong",
            "evidence_line_id": "L3",
            "evidence_text": "Built fictional dashboards.",
            "reason": "The resume names dashboards.",
        },
    ],
}


def _job_page_with_fit(client, pid, monkeypatch, fit):
    import joblens.jobs.detail as detail

    real = detail.job_detail

    def with_fit(*args, **kwargs):
        out = real(*args, **kwargs)
        if out is not None:
            out["fit"] = fit
        return out

    monkeypatch.setattr(detail, "job_detail", with_fit)
    feed = client.get(f"/p/{pid}/feed").text
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))
    return client.get(f"/jobs/{job_id}", params={"p": pid}).text


# ------------------------------------------------------------------------------------------- QA-01 evidence summary


def test_evidence_summary_names_must_have_gaps_even_when_not_capped(env, monkeypatch):  # noqa: F811
    client, pid = env
    page = _job_page_with_fit(client, pid, monkeypatch, UNCAPPED_GAPS_FIT)
    assert "No must-have is missing" not in page
    # RA-21 wording (shared with the report): the gaps are named even though the cap doesn't lower the score
    assert "2 must-haves are missing; the cap of 49 doesn't lower this score." in page
    assert "Fictional must-have one" in page


def test_evidence_summary_still_says_no_gap_when_there_is_none(env, monkeypatch):  # noqa: F811
    client, pid = env
    fit = {**UNCAPPED_GAPS_FIT, "score": 85, "band": "High", "must_gaps": [], "requirements": []}
    fit["requirements"] = [UNCAPPED_GAPS_FIT["requirements"][2]]
    page = _job_page_with_fit(client, pid, monkeypatch, fit)
    assert "No must-have is missing" in page


def test_feed_fit_badge_never_claims_backed_must_haves_when_some_are_missing():
    """QA-01 under the v2 card contract (audit RA-5/RA-6, DESIGN.md "a second line only if capped"): an uncapped
    card with missing must-haves shows no second line and never claims they are backed; a capped card shows the one
    DESIGN.md cap line. (This test used to pin the "2 must-haves missing" line and "Capped: 1 must-have missing",
    the copy the audit named as defective.)"""
    html = templates.env.get_template("partials/fit_badge.html").render(
        fit=UNCAPPED_GAPS_FIT, jid=1, profile_id=1
    )
    assert "backed by your resume" not in html and "Capped" not in html
    assert "must-haves missing" not in html and html.count('class="line') == 1
    capped = templates.env.get_template("partials/fit_badge.html").render(
        fit={**UNCAPPED_GAPS_FIT, "capped": True, "must_gaps": ["Fictional must-have one."]},
        jid=1,
        profile_id=1,
    )
    text = " ".join(re.sub(r"<[^>]+>", " ", capped).split())
    assert "Gap Capped at 69: Fictional must-have one has no line in your resume." in text


# ------------------------------------------------------------------------------------------- QA-02 reason jargon


def test_fit_reason_translates_pipeline_notes():
    assert view.fit_reason("credit revoked (no overlap): Shipped X.") == (
        "No credit: the resume line the AI cited doesn't mention this requirement. The AI's note: Shipped X."
    )
    assert view.fit_reason("credit revoked (no valid id): Y") == (
        "No credit: the AI didn't cite a real line of your resume. The AI's note: Y"
    )
    assert view.fit_reason("not assessed") == "The AI didn't assess this requirement, so it counts as a gap."
    assert view.fit_reason("The resume names dashboards.") == "The resume names dashboards."
    assert view.fit_reason(None) == "" and view.fit_reason("") == ""


def test_job_page_shows_no_pipeline_jargon(env, monkeypatch):  # noqa: F811
    client, pid = env
    page = _job_page_with_fit(client, pid, monkeypatch, UNCAPPED_GAPS_FIT)
    assert "credit revoked" not in page and "not assessed" not in page
    assert "the resume line the AI cited doesn&#39;t mention this requirement" in page


# ------------------------------------------------------------------------------------------- QA-03 busy feedback


def test_htmx_forms_and_links_show_a_busy_state(plain):  # noqa: F811
    js = plain.get("/static/app.js").text
    css = plain.get("/static/app.css").text
    assert "htmx:beforeRequest" in js and "is-busy" in js and "aria-busy" in js
    assert "HX-Redirect" in js  # stays busy while the browser follows the redirect
    assert ".is-busy" in css


# ------------------------------------------------------------------------------------------- QA-04 connect, no session


def test_connect_page_tells_the_script_whether_a_session_exists(plain, env):  # noqa: F811
    assert 'data-has-session="0"' in plain.get("/connect").text
    client, _pid = env
    assert 'data-has-session="1"' in client.get("/connect").text
    js = plain.get("/static/app.js").text
    assert "data-has-session" in js and "NO_SESSION" in js


# ------------------------------------------------------------------------------------------- QA-05 Remote Remote


def test_remote_location_is_not_repeated_next_to_the_remote_tag():
    item = {
        "job_id": 7, "title": "Fictional PM", "company_name": "Example Co", "location": "Remote",
        "workplace": "remote", "score": 80, "components": {}, "evidence": {}, "sources": [], "url": None,
    }  # fmt: skip
    html = templates.env.get_template("partials/job_card.html").render(it=item, profile_id=1)
    co = re.search(r'<p class="job-co">(.*?)</p>', html, re.S).group(1)
    assert len(re.findall(r"Remote", co)) == 1
    item["location"] = "Austin, TX"
    html = templates.env.get_template("partials/job_card.html").render(it=item, profile_id=1)
    co = re.search(r'<p class="job-co">(.*?)</p>', html, re.S).group(1)
    assert "Austin, TX" in co and "Remote" in co


# ------------------------------------------------------------------------------------------- QA-07 deep check copy


def test_deep_check_copy_when_the_ai_step_is_off():
    tpl = templates.env.get_template("partials/deep_check.html")
    deep = {"status": "none", "n_done": 0, "n_total": 10, "fits": {}, "counts": {}}
    idle = tpl.render(deep=deep, profile_id=1, ids="", use_llm=False, message=None)
    assert "Takes a few seconds" in idle and "about a minute" not in idle
    counts = {"High": 0, "Medium": 10, "Low": 0, "capped": 0, "fallback": 10}
    done = tpl.render(
        deep={**deep, "status": "fallback", "fits": {i: {} for i in range(10)}, "counts": counts},
        profile_id=1, ids="", use_llm=False, message=None,
    )  # fmt: skip
    assert "unavailable (you turned it off)" not in done
    assert (
        "The AI step is off for this upload, so these scores stay estimates" in done
    )  # RA-18: no band words


# ------------------------------------------------------------------------------------------- QA-08 404 links


def test_error_page_has_links_and_no_dead_end(plain):  # noqa: F811
    """QA-08, v2 contract (D11, DESIGN.md states: the 404 is a heading and links, no buttons): the page offers the
    sample, the upload and how the score works, and the top bar and footer lockups still lead home."""
    page = plain.get("/no-such-page").text
    main = page.split('<main id="main"', 1)[1].split("</main>", 1)[0]
    hrefs = re.findall(r'<a href="([^"]+)"', main.split('class="state-links"', 1)[1])
    assert hrefs == ["/demo", "/start", "/check", "/#how"] and 'class="btn' not in main
    assert page.count('<a class="lockup" href="/"') == 2  # home from the top bar and the footer


# ------------------------------------------------------------------------------------------- QA-09/10 demo entry points


def test_demo_banner_is_not_on_the_landing_page(plain):  # noqa: F811
    r = plain.get("/demo", follow_redirects=True)
    assert r.status_code == 200 and "demo-banner" in r.text
    assert "demo-banner" not in plain.get("/").text
    assert "demo-banner" in plain.get("/saved").text


def test_start_and_empty_states_offer_the_sample_resume(plain):  # noqa: F811
    # activation R4: /saved and /tracker without a session ask to sign in (tests/test_activation_save.py)
    for path in ("/start",):
        assert 'href="/demo"' in plain.get(path).text, path
