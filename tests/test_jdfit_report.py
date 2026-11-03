"""JD Fit report (INBOX 2026-10-30 item A): tailored bullets with the rule-based fabrication guard, honest gap talking
points, the report page for a job and for a pasted JD or job link (/check), and the DR-016 AI trial rules on it.

The LLM is faked over httpx.MockTransport (FakeTailorGemini, built on tests.test_rerank_flow.FakeGemini and its
`env` fixture); links go through the paste fetcher with a fake internet (tests.test_paste). Fictional data only.
"""

from __future__ import annotations

import json
import re
import threading
import time

import httpx
import pytest

from joblens.auth import store as auth_store
from joblens.db import connect, migrate
from joblens.llm import LLMResult, _cool, reset_cooldowns
from joblens.match.jdfit import report as fit_report
from joblens.match.jdfit.lines import resume_lines
from joblens.match.jdfit.tailor import CLAIM, guard_gap_point, guard_rewrite, select_lines, tailor
from joblens.paste import api as paste_api
from joblens.trial import record_global_ai_call, record_guest_trial
from tests.test_paste import Site, make_fetcher
from tests.test_rerank_flow import FakeGemini

pytest_plugins = ["tests.test_rerank_flow"]

JD = (
    "FICTIONAL posting. Senior Product Manager, AI. You have shipped an LLM feature to production, you have 5+"
    " years building iOS apps in Swift, and you know SQL and product analytics. Nice to have: payments."
)
# What the fake model answers for the tailoring prompt: one rewrite invents a number (45%), one is honest, one
# names a line id that wasn't asked for; one gap point is honest, one targets a gap id that doesn't exist.
TAILOR_ANSWER = {
    "bullets": [
        {
            "line_id": "L1",
            "rewrite": "Shipped an LLM support assistant to 2,000 customers, cutting tickets by 45%.",
        },
        {"line_id": "L3", "rewrite": "Drove SQL funnel analytics and A/B experiments on onboarding."},
        {"line_id": "L9", "rewrite": "Invented line that is not in the resume."},
    ],
    "gap_points": [
        {
            "gap_id": "G1",
            "point": "Say plainly that iOS work isn't on your resume; offer a plan to learn Swift.",
        },
        {"gap_id": "G7", "point": "A point for a gap that does not exist."},
    ],
}
REWRITE_OK = "Drove SQL funnel analytics and A/B experiments on onboarding."
REWRITE_BAD = "cutting tickets by 45%"
GAP_POINT = "Say plainly that iOS work isn&#39;t on your resume; offer a plan to learn Swift."


class FakeTailorGemini(FakeGemini):
    """FakeGemini plus the tailoring prompt; `fail=True` answers every call with HTTP 500 (chain exhausted)."""

    def __init__(self, *, fail: bool = False, gate: threading.Event | None = None):
        super().__init__(gate)
        self.fail = fail
        self.prompts: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        with self.lock:
            self.prompts.append(prompt)
        if self.fail:
            with self.lock:
                self.calls += 1
            return httpx.Response(500, json={"error": "fake outage"})
        if "tailor their OWN resume" in prompt:
            with self.lock:
                self.calls += 1
            return httpx.Response(
                200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(TAILOR_ANSWER)}]}}]}
            )
        return super().__call__(request)


@pytest.fixture(autouse=True)
def _idle_reports():
    yield
    assert fit_report.wait_idle(30)
    reset_cooldowns()


def poll_report(client, url: str, timeout: float = 20.0) -> str:
    """GET the report page until it stops polling; returns the final HTML."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = client.get(url)
        assert r.status_code == 200, r.text[:500]
        if 'hx-trigger="every 2s"' not in r.text:
            return r.text
        time.sleep(0.05)
    raise AssertionError("report did not finish")


def report_id(resp) -> str:
    assert resp.status_code == 303, resp.text[:500]
    m = re.fullmatch(r"/fit/([A-Za-z0-9_-]+)", resp.headers["location"])
    assert m, resp.headers["location"]
    return m.group(1)


# ------------------------------------------------------------------------------------------------ unit: guard


class FakeLLM:
    """complete_json stub: returns `data` (or None) and records the prompt."""

    enabled = True

    def __init__(self, data):
        self.data = data
        self.prompts: list[str] = []

    def complete_json(self, prompt, **kw):
        self.prompts.append(prompt)
        assert kw.get("kind") == "profile"  # the prompt holds resume text: purged with guest data
        if self.data is None:
            return None
        assert kw["validate"](self.data)
        return LLMResult(self.data, "fake:model", False, 1, "k")


RESUME = """FICTIONAL synthetic test resume, not a real person
Product Manager - Fictional Payments Co | Jan 2021 - Present
- Shipped a RAG support assistant to 2,000 customers, cutting tickets by 30%.
- Led a cross-functional pod of 9 engineers and designers.
- Ran SQL funnel analysis and A/B tests on onboarding.
"""
FIT_REQS = [
    {
        "text": "Shipped an LLM feature to production",
        "must": True,
        "verdict": "strong",
        "evidence_line_id": "L1",
    },
    {"text": "5+ years building iOS apps in Swift", "must": True, "verdict": "gap", "evidence_line_id": None},
    {"text": "SQL and product analytics", "must": False, "verdict": "strong", "evidence_line_id": "L3"},
    {"text": "Payments domain experience", "must": False, "verdict": "gap", "evidence_line_id": None},
]


def test_guard_rejects_invented_numbers_and_keeps_honest_rewrites():
    src = "Shipped a RAG support assistant to 2,000 customers, cutting tickets by 30%."
    ok, why, new = guard_rewrite("Shipped an LLM assistant to 2000 customers, cutting tickets 30%.", src)
    assert ok and not new  # same numbers (2,000 == 2000) are fine
    ok, why, new = guard_rewrite("Shipped an LLM assistant to 2,000 customers, cutting tickets by 45%.", src)
    assert not ok and new == ["45"] and "45" in why
    ok, _, new = guard_rewrite("Shipped it to 3 regions.", src)
    assert not ok and new == ["3"]


def test_tailor_rejects_invented_numbers_and_shows_the_original():
    lines = resume_lines(RESUME)
    llm = FakeLLM(TAILOR_ANSWER)
    t = tailor(llm, "AI PM", FIT_REQS, lines)
    by_id = {b.line_id: b for b in t.bullets}
    bad = by_id["L1"]
    assert bad.status == "rejected" and bad.rewrite is None and bad.new_numbers == ["45"]
    assert bad.source == lines[0].text  # the report shows the original line instead
    assert by_id["L3"].status == "ok" and by_id["L3"].rewrite == REWRITE_OK
    assert "L9" not in by_id  # rewrites for lines outside the selection are ignored
    assert t.raw_invented == 1 and t.source == "llm"
    # the selection is deterministic and puts must-have evidence first; the model only rewrites it
    assert t.bullets[0].line_id == "L1" and t.bullets[0].targets == ["Shipped an LLM feature to production"]
    assert len(t.bullets) <= 5
    assert "[L1]" in llm.prompts[0] and "do not rewrite" in llm.prompts[0]


def test_select_lines_top5_prefers_must_have_evidence():
    text = "Experience\n" + "\n".join(f"- Ran SQL report number {i} for finance." for i in range(8))
    text += "\n- Shipped an LLM chatbot to production.\n"
    lines = resume_lines(text)
    llm_line = lines[-1].id
    reqs = [
        {"text": "Shipped an LLM feature", "must": True, "verdict": "strong", "evidence_line_id": llm_line},
        {"text": "SQL reporting", "must": False, "verdict": "partial", "evidence_line_id": lines[0].id},
    ]
    picks = select_lines(reqs, lines)
    assert len(picks) == 5
    assert picks[0][0].id == llm_line and picks[1][0].id == lines[0].id
    assert select_lines([], lines, jd_text="LLM chatbot production")[0][0].id == llm_line  # no-AI fallback


def test_gap_points_only_for_gaps_one_each_and_honest():
    lines = resume_lines(RESUME)
    answer = {
        "bullets": [],
        "gap_points": [
            {
                "gap_id": "G1",
                "point": "Say plainly that iOS isn't on your resume, and share a plan to learn Swift.",
            },
            {
                "gap_id": "G2",
                "point": "Tell them I have led payments teams for 7 years.",
            },  # claim + invented number
            {"gap_id": "G3", "point": "A point for a requirement that is not a gap."},
        ],
    }
    t = tailor(FakeLLM(answer), "AI PM", FIT_REQS, lines)
    gaps = [r["text"] for r in FIT_REQS if r["verdict"] == "gap"]
    assert [g.requirement for g in t.gap_points] == gaps  # exactly one per gap, must-haves first, no others
    swift, payments = t.gap_points
    assert swift.source == "llm" and swift.must
    assert payments.source == "rule" and payments.replaced  # the claim was replaced by the template
    assert "Payments domain experience" in payments.point and "7" not in payments.point
    # no gaps -> no points
    no_gap = [r for r in FIT_REQS if r["verdict"] != "gap"]
    assert tailor(FakeLLM(answer), "AI PM", no_gap, lines).gap_points == []


def test_gap_point_guard_rules():
    assert guard_gap_point("Acknowledge the gap and describe a plan to learn Swift.", "Swift") == ""
    assert guard_gap_point("Say: I haven't shipped iOS apps, but I'm learning.", "iOS") == ""
    assert "first person" in guard_gap_point("Explain that I've built iOS apps before.", "iOS apps")
    assert "first person" in guard_gap_point("Mention my experience in fintech.", "fintech")
    assert "numbers" in guard_gap_point("Claim 3 years of Swift.", "Swift")
    assert guard_gap_point("Point to the 5+ years ask directly.", "5+ years of Swift") == ""
    assert (
        guard_gap_point("Point to your 0 to 1 product work (L2).", "Startup founding-team experience") == ""
    )
    assert guard_gap_point("Mention the 9-person pod you led.", "People management", "Led a pod of 9.") == ""
    assert "numbers" in guard_gap_point("Mention the 12-person pod.", "People management", "Led a pod of 9.")
    assert CLAIM.search("I\u2019ve led a team")


def test_tailor_without_llm_keeps_originals_and_template_points():
    lines = resume_lines(RESUME)
    t = tailor(FakeLLM(None), "AI PM", FIT_REQS, lines)
    assert t.source == "rules" and t.note == "llm unavailable"
    assert all(b.status == "missing" and b.rewrite is None for b in t.bullets)
    assert [g.source for g in t.gap_points] == ["rule", "rule"]


def test_report_rows_cascade_with_the_session_and_drop_their_llm_cache():
    conn = connect(":memory:")
    migrate(conn)
    conn.execute("INSERT INTO sessions(id, expires_at) VALUES ('s1', '2999-01-01T00:00:00Z')")
    conn.execute("INSERT INTO llm_cache(key, model, response, kind) VALUES ('k1', 'm', '{}', 'profile')")
    rid = fit_report.create(
        conn, session_id="s1", resume_source="sample", jd_text=JD, status="fallback", note="x"
    )
    conn.execute("UPDATE fit_reports SET llm_keys_json = '[\"k1\"]' WHERE id = ?", (rid,))
    assert fit_report.get(conn, rid)["status"] == "fallback"
    conn.execute("DELETE FROM sessions WHERE id = 's1'")
    assert fit_report.get(conn, rid) is None
    assert conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] == 0


def test_map_view_never_shows_credit_without_a_line_and_reports_the_cap():
    lines = resume_lines(RESUME)
    fit = {
        "score": 69,
        "band": "Medium",
        "capped": True,
        "must_gaps": ["5+ years building iOS apps in Swift"],
        "requirements": [*FIT_REQS[:3], {**FIT_REQS[3], "verdict": "partial", "evidence_line_id": "L77"}],
    }
    mv = fit_report.map_view(fit, lines)
    assert mv["cap"] == 69
    payments = next(r for r in mv["reqs"] if r["text"] == "Payments domain experience")
    assert payments["verdict"] == "gap" and payments["evidence_line_id"] is None
    assert [c["line"].id for c in mv["cited_lines"]] == ["L1", "L3"]
    assert "gauge" not in mv  # the v1 ring geometry is gone with the gauge (RA-13)


# ------------------------------------------------------------------------------------------------ pages


def test_job_report_renders_map_cap_bullets_and_gap_points(env):
    make_client, db = env
    c = connect(db)
    c.execute("INSERT OR IGNORE INTO sources(id, kind) VALUES ('linkedin', 'api')")
    c.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, source_url) VALUES (1, 'linkedin', 'ext1', 'https://linkedin.com/jobs/1')"
    )
    c.commit()
    c.close()
    fake = FakeTailorGemini()
    client, _, pid = make_client(fake)
    page = client.get("/jobs/1")
    assert page.status_code == 200 and 'href="/jobs/1/fit"' in page.text and "Full fit report" in page.text
    start = client.get("/jobs/1/fit")
    assert start.status_code == 200 and 'action="/jobs/1/fit"' in start.text
    assert "Uses 1 of your 3 deep checks left today." in start.text
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert "Where it was seen" in html
    assert "Linkedin" in html
    assert "Requirement to evidence map" in html
    # one must-have gap (the revoked Swift credit) sets a cap of 69 above the score of 60, so the cap doesn't lower it
    # (RA-21: this used to pin "capped at 69" from "The cap of 69 applies (capped at 69).", a sentence that wasn't true)
    assert "1 must-have is missing; the cap of 69 doesn't lower this score." in html
    assert "Shipped a RAG support assistant to 2,000 customers" in html  # the cited line, verbatim
    assert REWRITE_OK in html  # honest rewrite shown next to its source line
    assert "Rewrite rejected: adds 45" in html  # invented number: flagged, original kept
    assert GAP_POINT in html and "A point for a gap that does not exist" not in html
    assert 'data-ev="L77"' not in html  # the hallucinated line id never earns credit
    assert "Fit receipt" in html  # v2 fit receipt
    row = (
        connect(db)
        .execute("SELECT status, job_id, profile_id FROM fit_reports WHERE id = ?", (rid,))
        .fetchone()
    )
    assert tuple(row) == ("done", 1, pid)
    # the fit was cached for the job page's own evidence map, and a new report for the job reuses it
    calls = fake.calls
    rid2 = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    poll_report(client, f"/fit/{rid2}")
    assert fake.calls == calls  # fit from match_cache, tailoring from llm_cache: a repeat costs no AI call
    assert f'href="/fit/{rid2}"' in client.get("/jobs/1/fit").text  # start page links the latest report


def test_report_status_partial_polls_and_others_get_404(env):
    make_client, _ = env
    gate = threading.Event()
    client, _, _ = make_client(FakeTailorGemini(gate=gate))
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    r = client.get(f"/fit/{rid}/status", headers={"HX-Request": "true"})
    assert (
        r.status_code == 200 and f'hx-get="/fit/{rid}/status"' in r.text and 'hx-trigger="every 2s"' in r.text
    )
    gate.set()
    poll_report(client, f"/fit/{rid}")
    other, _, _ = make_client(FakeTailorGemini())
    assert other.get(f"/fit/{rid}").status_code == 404
    assert (
        client.get(f"/fit/{rid}/status", follow_redirects=False).status_code == 303
    )  # no-JS: back to the page


def test_check_with_pasted_text(env):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    page = client.get("/check")
    assert page.status_code == 200 and 'action="/check"' in page.text and "Your resume" in page.text
    data = {"jd_text": JD, "title": "Senior PM, AI", "company": "Fictional Co", "resume": "profile"}
    rid = report_id(client.post("/check", data=data, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert "Senior PM, AI" in html and "Fictional Co" in html and REWRITE_OK in html
    row = (
        connect(db).execute("SELECT job_id, jd_text, status FROM fit_reports WHERE id = ?", (rid,)).fetchone()
    )
    assert row[0] is None and row[1].startswith("FICTIONAL posting") and row[2] == "done"


def test_check_validates_input(env):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    assert client.post("/check", data={"jd_text": ""}).status_code == 422
    r = client.post("/check", data={"jd_text": "Too short."})
    assert r.status_code == 422 and "too short" in r.text
    assert connect(db).execute("SELECT COUNT(*) FROM fit_reports").fetchone()[0] == 0


def test_check_with_url_goes_through_the_paste_fetcher(env):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    site = Site()
    client.app.dependency_overrides[paste_api.get_fetcher] = lambda: make_fetcher(site)
    url = "https://careers.fernbrook.example/jobs/senior-data-engineer/"
    rid = report_id(client.post("/check", data={"url": url, "resume": "profile"}, follow_redirects=False))
    assert [str(r.url) for r in site.seen] == [url]  # fetched once, by the guarded fetcher
    html = poll_report(client, f"/fit/{rid}")
    assert "Senior Data Engineer" in html and "Fernbrook Analytics" in html
    row = connect(db).execute("SELECT source_url, jd_text FROM fit_reports WHERE id = ?", (rid,)).fetchone()
    assert row[0] == url and "Spark and Airflow" in row[1]
    # private addresses are refused by the SSRF guard before anything is fetched
    r = client.post("/check", data={"url": "http://127.0.0.1/admin", "resume": "profile"})
    assert r.status_code == 422 and "couldn&#39;t read that link" in r.text
    assert len(site.seen) == 1


def test_check_without_profile_offers_upload_and_sample(env):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    client.cookies.clear()  # a first-time visitor: no session, no profile
    page = client.get("/check")
    # one resume to offer: a statement + an "Upload your resume" button, the value in a hidden field (no lone radio)
    assert 'href="/start"' in page.text and '<input type="hidden" name="resume" value="sample">' in page.text
    r = client.post("/check", data={"jd_text": JD, "resume": "profile"})
    assert r.status_code == 422 and "Upload your resume first" in r.text
    resp = client.post("/check", data={"jd_text": JD, "resume": "sample"}, follow_redirects=False)
    rid = report_id(resp)
    assert "jl_sid=" in resp.headers["set-cookie"]  # a guest session owns the report
    html = poll_report(client, f"/fit/{rid}")
    assert "fictional sample resume" in html
    row = (
        connect(db)
        .execute("SELECT resume_source, profile_id FROM fit_reports WHERE id = ?", (rid,))
        .fetchone()
    )
    assert tuple(row) == ("sample", None)


def test_guest_gets_three_ai_reports_then_the_limit_note_and_the_non_ai_match(env):
    make_client, db = env
    fake = FakeTailorGemini()
    client, _, _ = make_client(
        fake,
        JOBLENS_GOOGLE_CLIENT_ID="gid",
        JOBLENS_GOOGLE_CLIENT_SECRET="gsecret",
    )
    for left in (3, 2, 1):
        cost = (
            "Uses your last deep check today."
            if left == 1
            else f"Uses 1 of your {left} deep checks left today."
        )
        assert cost in client.get("/check").text  # RA-10: one count, the last check named as such
        rid = report_id(
            client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False)
        )
        assert "Requirement to evidence map" in poll_report(client, f"/fit/{rid}")
    calls = fake.calls
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert (
        "You&#39;ve used today&#39;s 3 free deep checks. Sign in (free) for unlimited, or come back tomorrow."
        " The estimate below still works." in html
    )
    assert (
        "/auth/login/google?next=/fit/" in html and "/auth/login/linkedin" not in html
    )  # enabled providers only
    assert "Estimate" in html and "Fit receipt" not in html
    assert fake.calls == calls  # no AI call after the limit
    row = connect(db).execute("SELECT status, note FROM fit_reports WHERE id = ?", (rid,)).fetchone()
    assert tuple(row) == ("fallback", "guest limit reached")


def test_report_counts_against_the_same_guest_counter_as_the_deep_check(env):
    make_client, _ = env
    client, token, _ = make_client(FakeTailorGemini())
    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, token)
    for _ in range(3):
        record_guest_trial(conn, "deep_check", sid, "testclient")  # three feed deep checks used today
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    assert "used today&#39;s 3 free deep checks" in poll_report(client, f"/fit/{rid}")


def test_signed_in_users_bypass_the_guest_limit(env):
    make_client, _ = env
    client, token, _ = make_client(FakeTailorGemini())
    conn = client.app.state.db
    for _ in range(3):
        record_guest_trial(conn, "deep_check", "sid_other", "testclient")  # this IP is used up
    sid = auth_store.session_for_token(conn, token)
    conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (42, 'fictional@example.com')")
    conn.execute("UPDATE sessions SET user_id = 42 WHERE id = ?", (sid,))
    assert "deep check" not in client.get("/check").text
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert "Evidence map" in html and "free deep checks" not in html


def test_site_budget_spent_falls_back_without_ai(env):
    make_client, db = env
    fake = FakeTailorGemini()
    client, _, _ = make_client(fake, JOBLENS_LLM_DAILY_CALLS=2)
    record_global_ai_call(client.app.state.db, count=2)
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert "free AI budget for the whole site is spent" in html and "Estimate" in html
    assert "Lines to lead with" in html  # rules evidence: resume lines overlapping the job, no AI
    assert fake.calls == 0
    assert "Uses 1 of your 3 deep checks left today." in client.get("/check").text  # no trial charged w/o AI
    assert connect(db).execute("SELECT note FROM fit_reports WHERE id = ?", (rid,)).fetchone()[0] == (
        "daily budget reached"
    )


def test_all_models_cooling_falls_back(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    _cool("gemini:fake-model", 3600.0, time.monotonic())
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    assert "free AI models are rate-limited" in poll_report(client, f"/fit/{rid}")


def test_llm_returning_none_never_500s(env):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini(fail=True))
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    assert "didn&#39;t answer in time" in html and "Estimate" in html
    assert (
        connect(db).execute("SELECT status FROM fit_reports WHERE id = ?", (rid,)).fetchone()[0] == "fallback"
    )


def test_kill_switch_and_missing_job(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini(), JOBLENS_LLM_ENABLED=False)
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    assert "AI step is switched off" in poll_report(client, f"/fit/{rid}")
    assert client.get("/jobs/999999/fit").status_code == 404
    assert client.post("/jobs/999999/fit", data={"resume": "profile"}).status_code == 404
    assert client.get("/fit/does-not-exist").status_code == 404


def test_nav_landing_and_sitemap_link_the_check_page(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    assert 'href="/check"' in client.get("/").text
    assert "https://getjoblens.vercel.app/check" in client.get("/sitemap.xml").text


def test_report_page_shows_the_free_check_meter(env):
    make_client, _ = env
    client, _, _ = make_client(FakeTailorGemini())
    rid = report_id(client.post("/check", data={"jd_text": JD, "resume": "profile"}, follow_redirects=False))
    html = poll_report(client, f"/fit/{rid}")
    bar = html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert '<p class="meter">' in bar and "2 of 3 free deep checks left today" in bar  # the report used one
