"""Run-11 dogfood fixes (evals/QA.md, QA-18 to QA-25): each test pins one finding from the Product Hunt-visitor
pass so it can't come back. Fictional data only: the synthetic index, profile and resume of tests.test_rerank_flow
and tests.test_jdfit_report (FakeTailorGemini answers every AI call)."""

from __future__ import annotations

import re

import pytest

from joblens.llm import reset_cooldowns
from joblens.match.jdfit import report as fit_report
from joblens.trial import IP_DAILY_LIMIT, record_guest_trial
from joblens.web import demo as web_demo
from joblens.web.router import templates
from tests.test_jdfit_report import JD, FakeTailorGemini, poll_report, report_id

pytest_plugins = ["tests.test_rerank_flow"]


@pytest.fixture(autouse=True)
def _idle_reports():
    yield
    assert fit_report.wait_idle(30)
    reset_cooldowns()


def _spend_free_checks(client) -> None:
    conn = client.app.state.db
    for i in range(IP_DAILY_LIMIT):  # DR-038: other guests on this IP used up its backstop
        record_guest_trial(conn, "deep_check", f"sid_other_{i}", "testclient")


def _as_demo(client, pid: int) -> None:
    """Turn the client's profile into the /demo one (the fictional sample resume)."""
    client.app.state.db.execute(
        "UPDATE profiles SET resume_sha256 = ? WHERE id = ?", (web_demo.demo_sha256(), pid)
    )


def _choices(html: str) -> list[str]:
    """The resumes offered: one radio label each, or the single statement when there is only one (/check redesign)."""
    box = html.split('class="field resume-choice"', 1)[1].split("</fieldset>", 1)[0]
    found = re.findall(r'<label class="radio">(.*?)</label>', box, re.S) or re.findall(
        r'<p class="resume-one-name">(.*?)</p>', box, re.S
    )
    return [re.sub(r"<[^>]+>", "", m).strip() for m in found]


# ------------------------------------------------------------------------------------------- QA-18 resume choice


def test_demo_visitor_is_offered_the_sample_resume_once(env):
    make_client, _ = env
    client, _, pid = make_client(FakeTailorGemini())
    _as_demo(client, pid)
    for page in ("/check", "/jobs/1/fit"):
        choices = _choices(client.get(page).text)
        assert choices == [f"The fictional sample resume ({web_demo.SAMPLE_NAME}, a product manager)"], (
            choices
        )
        assert web_demo.SAMPLE_NAME.lower() not in client.get(page).text  # no lower-cased "alex rivera"
    html = client.get("/check").text
    assert (
        '<input type="hidden" name="resume" value="profile">' in html
    )  # the demo profile (and its edited preferences)


def test_own_resume_and_the_sample_stay_two_choices(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    choices = _choices(client.get("/check").text)
    assert len(choices) == 2 and choices[0] == "Your resume" and "fictional sample" in choices[1]


# ------------------------------------------------------------------------------------------- QA-19 spent checks


def test_spent_free_checks_are_announced_before_the_report_is_made(env):
    make_client, _ = env
    client, _, _ = make_client(
        FakeTailorGemini(), JOBLENS_GOOGLE_CLIENT_ID="gid", JOBLENS_GOOGLE_CLIENT_SECRET="gsecret"
    )
    _spend_free_checks(client)
    check = client.get("/check").text
    assert "Check the fit without AI" in check and "Uses 1 of your" not in check
    assert "0 of 3 deep checks left today, so this report shows the estimate" in check
    assert (
        "Takes about a minute with the AI step" not in check and "Nothing is sent to an AI provider" in check
    )
    assert '/auth/login/google?next=/check"' in check
    start = client.get("/jobs/1/fit").text
    assert "Make the report without AI" in start and '/auth/login/google?next=/jobs/1/fit"' in start


def test_free_checks_left_keep_the_normal_cost_line(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    check = client.get("/check").text
    # RA-10: the count appears once (the old line repeated it in parentheses)
    assert (
        "Uses 1 of your 3 deep checks left today.</span>" in check
        and "(3 deep checks left today)" not in check
    )
    assert "without AI" not in check and "fit-spent" not in check


# ------------------------------------------------------------------------------------------- QA-20 job page loop


def test_job_page_without_a_deep_check_offers_this_jobs_check_first(env):
    make_client, _ = env
    client, _, pid = make_client(FakeTailorGemini())
    ev = client.get("/jobs/1", params={"p": pid}).text.split('id="evidence"', 1)[1].split("</section>", 1)[0]
    assert "Run the deep check from your feed" not in ev
    # v3 (audit J2): Apply is the page's one primary, so this action is a secondary; it still comes first
    first_btn = re.search(r'<a class="btn btn-[a-z]+[^"]*" href="([^"]+)"', ev)
    assert first_btn and first_btn.group(1) == "/jobs/1/fit"  # the card's "Deep check" lands on a real check
    assert (
        f'href="/p/{pid}/feed#deep-check"' in ev
        and "free deep checks" not in ev
        and "free AI checks" not in ev
    )
    _spend_free_checks(client)
    ev = client.get("/jobs/1", params={"p": pid}).text.split('id="evidence"', 1)[1].split("</section>", 1)[0]
    assert "You've used today's 3 deep checks" in ev and "midnight UTC" in ev


# ------------------------------------------------------------------------------------------- QA-21 report label


def test_report_on_the_demo_profile_is_not_called_your_resume(env):
    make_client, _ = env
    client, _, pid = make_client(FakeTailorGemini())
    _as_demo(client, pid)
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert f"against the fictional sample resume ({web_demo.SAMPLE_NAME})" in html
    assert "against your resume" not in html


def test_report_on_an_own_resume_still_says_your_resume(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    assert "against your resume" in poll_report(client, f"/fit/{rid}")


# ------------------------------------------------------------------------------------------- QA-22 empty filters


def _empty_state(**filters) -> str:
    f = {"age": "", "remote": False, "seniority": [], "source": "", "min_fit": "0", **filters}
    deep = {"status": "none", "n_done": 0, "n_total": 10, "fits": {}, "counts": {}}
    html = templates.env.get_template("partials/feed_results.html").render(
        total=0, items=[], filter_query="x", filters=f, profile_id=1, deep=deep, ids="", use_llm=True,
        message=None, offset=0,
    )  # fmt: skip
    return html.split("No jobs pass these filters", 1)[1].split("</p>", 1)[0]


def test_empty_filter_state_blames_one_filter_only_when_it_is_the_only_one():
    assert "No job reaches a match of 80" in _empty_state(min_fit="80")
    assert "Nothing was posted inside that window" in _empty_state(age="1")
    combined = _empty_state(min_fit="80", remote=True, seniority=["intern"])
    assert "No job passes all 3 filters at once" in combined and "reaches a match" not in combined
    assert "The filter you picked leaves nothing" in _empty_state(seniority=["intern", "junior"])


# ------------------------------------------------------------------------------------------- QA-23 privacy copy


def test_privacy_and_delete_pages_name_fit_reports(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    privacy = client.get("/privacy").text
    assert "Fit reports you make" in privacy and "fit reports, cached AI results" in privacy
    assert "Fit reports, with any job descriptions you pasted" in client.get("/delete").text


# ------------------------------------------------------------------------------------------- QA-25 touch copy


def test_no_pointer_only_hint_survives_the_wire_map():
    """The "point at a requirement to trace its line" hints described fitmap.js's hover tracing. The v2 evidence-map
    rows (RA-13) draw each requirement's wire beside its line with no script, so no template may still promise a
    pointer interaction (this test used to count the two hints and check they were hidden on touch screens)."""
    src = "".join(
        templates.env.loader.get_source(templates.env, name)[0]
        for name in ("job.html", "partials/fit_report_body.html", "partials/evidence_map.html")
    )
    assert not re.search(r"[Pp]oint at a requirement", src)
