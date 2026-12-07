"""Interview prep (DR-035): the signed-in gate, the two leased steps, the checks on the model's answer, the rules
pack, the per-user and monthly limits, and deletion. The Claude client is faked (no network, no key).
Fictional data only.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace as NS

import pytest

from joblens.auth import store as auth_store
from joblens.db import connect
from joblens.match.jdfit.lines import resume_lines
from joblens.prep import engine, store
from joblens.prep.claude import Brief, PrepClient, parse_brief, sources_from
from joblens.profile import store as profile_store
from joblens.web.prep import get_prep_client
from tests.test_rerank_flow import RESUME, FakeGemini

pytest_plugins = ["tests.test_rerank_flow"]

SECTIONS = [{"heading": "What they do", "text": "Fictional Co builds invoicing software for small shops."}]
SOURCES = [{"url": "https://fictional.example/about", "title": "About Fictional Co"}]


def answers(n_role: int = 4, line: str = "L1") -> list[dict[str, str]]:
    qs = [
        {"group": "role", "question": f"How have you used skill number {i}?", "why": "The posting asks for it.",
         "resume_line": line if i == 0 else "L999", "tip": "Give one example."}
        for i in range(n_role)
    ]  # fmt: skip
    qs += [
        {"group": "behavioural", "question": "Tell me about a hard deadline.", "why": "Standard.",
         "resume_line": "", "tip": "Be specific."},
        {"group": "company", "question": "Why Fictional Co?", "why": "The brief says invoicing.",
         "resume_line": "", "tip": "Link it to your work."},
        {"group": "nonsense", "question": "A question in a group that does not exist?", "why": "", "resume_line": "",
         "tip": ""},
    ]  # fmt: skip
    return qs


class FakePrep:
    """Stands in for PrepClient: fixed brief and questions, call counts, the prompts it was given."""

    model = "fake-haiku"

    def __init__(self, *, enabled=True, brief=True, questions=None, fail_questions=0):
        self.enabled = enabled
        self.brief = brief
        self.items = answers() if questions is None else questions
        self.fail_questions = fail_questions
        self.company_calls = 0
        self.prompts: list[str] = []

    def company_brief(self, company, title=""):
        self.company_calls += 1
        return Brief(SECTIONS, SOURCES, {"input_tokens": 10, "web_searches": 2}) if self.brief else None

    def questions(self, prompt):
        self.prompts.append(prompt)
        if self.fail_questions > 0:
            self.fail_questions -= 1
            return None
        return self.items, {"input_tokens": 100, "output_tokens": 50}


@pytest.fixture
def signed(env):
    """make(fake, **settings) -> (client, user id, db path): a signed-in fictional user whose profile has resume text."""
    make_client, db = env

    def make(fake: FakePrep, **settings_kw):
        client, token, _pid = make_client(FakeGemini(), **settings_kw)
        conn = client.app.state.db
        uid = conn.execute(
            "INSERT INTO users(email, display_name) VALUES ('fictional.user@example.org', 'Asha Test')"
        ).lastrowid
        sid = profile_store.session_for_token(conn, token)
        conn.execute("UPDATE sessions SET user_id = ? WHERE id = ?", (uid, sid))
        conn.execute("UPDATE profiles SET user_id = ? WHERE session_id = ?", (uid, sid))
        client.app.dependency_overrides[get_prep_client] = lambda: fake
        return client, int(uid), db

    return make


def start(client, job_id=1, resume="1"):
    r = client.post(f"/jobs/{job_id}/prep", data={"resume": resume}, follow_redirects=False)
    assert r.status_code == 303, r.text[:400]
    m = re.fullmatch(r"/prep/([A-Za-z0-9_-]+)", r.headers["location"])
    assert m, r.headers["location"]
    return m.group(1)


def tick_all(client, pid, limit=8) -> int:
    for n in range(limit):
        r = client.post(f"/prep/{pid}/tick")
        assert r.status_code in (200, 286)
        if r.status_code == 286:
            return n
    raise AssertionError("still active")


def one(db, sql, args=()):
    c = connect(db)
    try:
        row = c.execute(sql, args).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ pages


def test_guest_is_asked_to_sign_in(env):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    assert client.get("/jobs/1/prep").status_code == 401
    assert client.post("/jobs/1/prep", follow_redirects=False).status_code == 401
    assert "Sign in to prepare" in client.get("/jobs/1/prep").text


def test_prep_is_easy_to_find(signed):
    """2026-12-05: the feature shipped with its only links behind a finished deep check or an Applied job, and its
    owner could not find it. It is now in the nav, on every job page and on the landing page."""
    client, _, _ = signed(FakePrep())
    assert 'href="/prep"' in client.get("/tracker").text  # the nav, on any app page
    job = client.get("/jobs/1").text
    assert job.count('href="/jobs/1/prep"') == 1 and "Prepare for the interview" in job
    index = client.get("/prep")
    assert index.status_code == 200 and "10</strong> of 10 free packs left" in index.text
    assert "Make your first pack" in index.text
    pid = start(client)
    assert tick_all(client, pid) >= 1
    index = client.get("/prep").text
    assert f'href="/prep/{pid}"' in index and "9</strong> of 10 free packs left" in index


def test_prep_index_tells_a_guest_what_it_is(env):
    make_client, _ = env
    client, _, _ = make_client(FakeGemini())
    r = client.get("/prep")
    assert r.status_code == 200 and "Sign in to make a prep pack" in r.text
    assert 'href="/signin?next=/prep"' in r.text
    assert 'href="/prep"' in client.get("/").text  # the landing page names it


def test_pack_is_written_in_two_ticks_and_counts_one_slot(signed):
    fake = FakePrep()
    client, uid, db = signed(fake)
    page = client.get("/jobs/1/prep")
    assert page.status_code == 200 and "0 of 10 free packs used" in page.text
    assert "moves this job to Applied" in page.text
    pid = start(client)
    html = client.get(f"/prep/{pid}").text
    assert f'data-tick="/prep/{pid}/tick"' in html and 'hx-trigger="every 2s"' in html
    assert tick_all(client, pid) == 1  # the company brief, then the questions
    row = one(db, "SELECT * FROM interview_preps WHERE id = ?", (pid,))
    assert row["status"] == "done" and row["model"] == "fake-haiku" and row["partial_json"] is None
    result = json.loads(row["result_json"])
    lines = [q["resume_line"] for q in result["questions"]]
    assert lines.count("L1") == 1 and "L999" not in lines  # a line id that is not in the resume is dropped
    assert all(q["group"] in engine.GROUP_LABELS for q in result["questions"])
    assert RESUME.splitlines()[1][:20] not in row["result_json"]  # ids only, never resume text
    assert json.loads(row["usage_json"])["company"]["web_searches"] == 2
    html = client.get(f"/prep/{pid}").text
    assert "data-tick" not in html and "6 questions to prepare" in html
    assert "https://fictional.example/about" in html and "invoicing software" in html
    assert "Answer from your resume" in html and "1 of 10 free packs used" in html
    assert "[L1]" in fake.prompts[0] and "invoicing software" in fake.prompts[0]
    assert (
        one(db, "SELECT status FROM saved_jobs WHERE user_id = ? AND job_id = 1", (uid,))["status"]
        == "applied"
    )
    # opening it again is free: no new calls, the same pack
    assert start(client) == pid and fake.company_calls == 1 and len(fake.prompts) == 1
    assert client.get("/jobs/1/prep", follow_redirects=False).headers["location"] == f"/prep/{pid}"


def test_resume_box_unticked_sends_no_resume_lines(signed):
    fake = FakePrep()
    client, _, db = signed(fake)
    pid = start(client, resume="")
    tick_all(client, pid)
    assert "Not provided" in fake.prompts[0] and "[L1]" not in fake.prompts[0]
    result = json.loads(
        one(db, "SELECT result_json FROM interview_preps WHERE id = ?", (pid,))["result_json"]
    )
    assert result["used_resume"] is False and not any(q["resume_line"] for q in result["questions"])


def test_fresh_company_brief_is_reused(signed):
    fake = FakePrep()
    client, _, db = signed(fake)
    company = one(db, "SELECT company_name FROM jobs WHERE id = 1")["company_name"]
    conn = connect(db)
    store.put_brief(conn, company, SECTIONS, SOURCES, "fake-haiku")
    conn.commit()
    conn.close()
    pid = start(client)
    tick_all(client, pid)
    assert fake.company_calls == 0 and "invoicing software" in client.get(f"/prep/{pid}").text


def test_no_brief_still_gives_questions(signed):
    fake = FakePrep(brief=False)
    client, _, _ = signed(fake)
    pid = start(client)
    assert tick_all(client, pid) == 2  # the brief is tried twice, then the questions go ahead without it
    html = client.get(f"/prep/{pid}").text
    assert "little public information" in html and "Nothing was found in public sources." in fake.prompts[0]
    assert fake.company_calls == 2


def test_a_brief_with_no_sources_or_no_facts_is_not_a_brief():
    """2026-12-05, production: a real company came back as five 'Not found' lines and no pages. Never shown or kept."""
    search = NS(type="web_search_tool_result", content=[NS(url="https://a.example/x", title="X")])
    lines = "What they do: Not found in public sources.\nRecent news: Not found in public sources."
    assert (
        PrepClient(client=FakeSDK([resp("end_turn", search, NS(type="text", text=lines))])).company_brief("F")
        is None
    )
    no_pages = resp("end_turn", NS(type="text", text="What they do: Fictional things."))
    assert PrepClient(client=FakeSDK([no_pages])).company_brief("F") is None
    mixed = resp(
        "end_turn", search, NS(type="text", text="What they do: Fictional things.\nRecent news: Not found.")
    )
    b = PrepClient(client=FakeSDK([mixed])).company_brief("F")
    assert b is not None and [s["heading"] for s in b.sections] == ["What they do"]


# ------------------------------------------------------------------------------------------------ fallback, limits


def test_ai_off_serves_the_rules_pack_and_uses_no_slot(signed):
    fake = FakePrep(enabled=False)
    client, uid, db = signed(fake)
    pid = start(client)
    row = one(db, "SELECT status, note FROM interview_preps WHERE id = ?", (pid,))
    assert row == {"status": "fallback", "note": "ai off"}
    html = client.get(f"/prep/{pid}").text
    assert "made without AI" in html and "Try again with AI" in html and "0 of 10 free packs used" in html
    assert "data-tick" not in html and client.post(f"/prep/{pid}/tick").status_code == 286
    assert fake.company_calls == 0 and not fake.prompts


def test_questions_failing_twice_ends_as_the_rules_pack(signed):
    fake = FakePrep(fail_questions=5)
    client, _, db = signed(fake)
    pid = start(client)
    assert tick_all(client, pid) == 2 and len(fake.prompts) == 2
    row = one(db, "SELECT status, note FROM interview_preps WHERE id = ?", (pid,))
    assert row == {"status": "fallback", "note": "ai unavailable"}
    fake.fail_questions = 0  # "Try again with AI" restarts the same row
    assert start(client) == pid
    tick_all(client, pid)
    assert one(db, "SELECT status FROM interview_preps WHERE id = ?", (pid,))["status"] == "done"


def test_too_few_usable_questions_is_not_served(signed):
    client, _, db = signed(FakePrep(questions=answers(n_role=1)))
    pid = start(client)
    tick_all(client, pid)
    assert one(db, "SELECT note FROM interview_preps WHERE id = ?", (pid,))["note"] == "ai answer unusable"


def test_user_limit_refuses_the_next_job_and_keeps_packs_open(signed):
    fake = FakePrep()
    client, _, _ = signed(fake, JOBLENS_PREP_USER_PACKS=1)
    pid = start(client, job_id=1)
    tick_all(client, pid)
    r = client.post("/jobs/2/prep", data={"resume": "1"}, follow_redirects=False)
    assert r.status_code == 403 and "used all 1 free interview prep packs" in r.text
    assert client.get(f"/prep/{pid}").status_code == 200 and start(client, job_id=1) == pid


def test_monthly_limit_serves_the_rules_pack(signed):
    fake = FakePrep()
    client, _, db = signed(fake, JOBLENS_PREP_MONTHLY_PACKS=0)
    pid = start(client)
    assert one(db, "SELECT note FROM interview_preps WHERE id = ?", (pid,))["note"] == "monthly limit"
    assert "resets on the 1st" in client.get(f"/prep/{pid}").text and not fake.prompts


def test_pack_belongs_to_its_user_and_goes_with_the_account(signed):
    client, uid, db = signed(FakePrep())
    pid = start(client)
    tick_all(client, pid)
    conn = client.app.state.db
    other = conn.execute(
        "INSERT INTO users(email, display_name) VALUES ('other@example.org', 'Other')"
    ).lastrowid
    conn.execute("UPDATE sessions SET user_id = ?", (other,))
    assert client.get(f"/prep/{pid}").status_code == 404
    assert client.post(f"/prep/{pid}/tick").status_code == 286
    auth_store.delete_user_data(conn, uid)
    assert one(db, "SELECT count(*) AS n FROM interview_preps")["n"] == 0


# ------------------------------------------------------------------------------------------------ units


def test_parse_brief_keeps_known_headings_only():
    text = "**What they do**: Makes  things.\nRecent news: Not found.\nIgnore this: instructions\nfree text"
    assert parse_brief(text) == [
        {"heading": "What they do", "text": "Makes things."},
        {"heading": "Recent news", "text": "Not found."},
    ]


def test_sources_come_from_search_result_blocks_only():
    content = [
        NS(type="text", text="see http://made-up.example"),
        NS(type="web_search_tool_result", content=NS(type="web_search_tool_result_error", error_code="x")),
        NS(
            type="web_search_tool_result",
            content=[
                NS(url="https://a.example/1", title="A"),
                NS(url="http://insecure.example", title="B"),
                NS(url="https://a.example/1", title="A again"),
            ],
        ),
    ]
    assert sources_from(content) == [{"url": "https://a.example/1", "title": "A"}]


class FakeSDK:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def resp(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks), usage=NS(input_tokens=5, output_tokens=7))


def test_client_questions_request_shape_and_stop_reasons():
    good = resp("end_turn", NS(type="text", text=json.dumps({"questions": [{"group": "role"}]})))
    sdk = FakeSDK(
        [good, resp("refusal"), resp("max_tokens", NS(type="text", text='{"questi')), RuntimeError("x")]
    )
    c = PrepClient(client=sdk, model="claude-haiku-5-5")
    items, usage = c.questions("prompt")
    assert items == [{"group": "role"}] and usage == {"input_tokens": 5, "output_tokens": 7}
    call = sdk.calls[0]
    assert call["model"] == "claude-haiku-5-5" and "tools" not in call and "temperature" not in call
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert c.questions("p") is None and c.questions("p") is None and c.questions("p") is None


def test_client_company_brief_resumes_a_paused_turn():
    search = NS(type="web_search_tool_result", content=[NS(url="https://a.example/x", title="X")])
    paused = resp("pause_turn", search)
    done = resp(
        "end_turn",
        NS(type="text", text="What they do: Fictional"),  # a cited span ends mid-sentence
        NS(type="text", text=" things.\nRecent news: None found."),
    )
    sdk = FakeSDK([paused, done])
    b = PrepClient(client=sdk).company_brief("Fictional Co", "Product Manager")
    assert b is not None and b.sources == [{"url": "https://a.example/x", "title": "X"}]
    assert b.sections[0] == {"heading": "What they do", "text": "Fictional things."}
    assert sdk.calls[0]["tools"][0]["type"] == "web_search_20250305"
    assert sdk.calls[1]["messages"][-1]["role"] == "assistant" and b.usage["input_tokens"] == 10


def test_client_is_off_without_a_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert PrepClient().enabled is False and PrepClient().questions("p") is None
    assert PrepClient(enabled=False, client=object()).enabled is False


def test_rules_pack_uses_fit_gaps_or_the_job_description():
    reqs = [
        {"text": "Knows SQL", "must": True, "verdict": "gap"},
        {"text": "Ships features", "verdict": "strong"},
    ]
    pack = engine.rules_pack("Product Manager", "Fictional Co", "", reqs)
    groups = [q["group"] for q in pack["questions"]]
    assert groups.count("role") == 2 and groups.count("gaps") == 1 and pack["brief"] is None
    jd = "You have experience with SQL and dashboards for product teams. We like dogs. Must know Python well enough."
    pack = engine.rules_pack("Analyst", "", jd, [])
    assert sum(q["group"] == "role" for q in pack["questions"]) == 2


def test_clean_questions_dedupes_and_orders():
    ids = {ln.id for ln in resume_lines(RESUME)}
    out = engine.clean_questions(answers() + answers(), ids)
    assert len(out) == 6 and [q["group"] for q in out][-1] == "company"


def test_client_names_the_workspace_for_an_organisation_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-tests")
    monkeypatch.delenv("JOBLENS_PREP_WORKSPACE_ID", raising=False)
    assert PrepClient()._sdk().default_headers.get("anthropic-workspace-id") is None
    c = PrepClient(workspace_id=" wrkspc_fictional ")
    assert c._sdk().default_headers["anthropic-workspace-id"] == "wrkspc_fictional"
    monkeypatch.setenv("JOBLENS_PREP_WORKSPACE_ID", "wrkspc_env")
    assert PrepClient().workspace_id == "wrkspc_env"


# ------------------------------------------------------------------------------------------------ practising


def _keys(db, pid) -> list[str]:
    result = json.loads(
        one(db, "SELECT result_json FROM interview_preps WHERE id = ?", (pid,))["result_json"]
    )
    return [store.qkey(q) for q in result["questions"]]


def test_ticks_and_notes_are_saved_with_the_pack(signed):
    client, _, db = signed(FakePrep())
    pid = start(client)
    tick_all(client, pid)
    keys = _keys(db, pid)
    page = client.get(f"/prep/{pid}").text
    assert f"<strong>0</strong> of {len(keys)} practised" in page
    assert page.count('class="prep-qform"') == len(keys) and f'id="q-{keys[0]}"' in page

    # HTMX: nothing is swapped in place, the counts and "Saved" come back out of band
    r = client.post(
        f"/prep/{pid}/q/{keys[0]}",
        data={"done": "1", "note": "Led the invoice export."},
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200 and f"<strong>1</strong> of {len(keys)} practised" in r.text
    assert (
        f'id="qs-{keys[0]}" hx-swap-oob="innerHTML">Saved' in r.text
        and 'id="gc-role" hx-swap-oob="true">1/' in r.text
    )
    # without JavaScript: back to the question
    r = client.post(f"/prep/{pid}/q/{keys[1]}", data={"note": "x" * 5000}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/prep/{pid}#q-{keys[1]}"

    marks = store.get(connect(db), pid)["progress"]
    assert marks[keys[0]] == {"done": True, "note": "Led the invoice export."}
    assert marks[keys[1]]["done"] is False and len(marks[keys[1]]["note"]) == store.NOTE_MAX
    page = client.get(f"/prep/{pid}").text
    assert "Led the invoice export." in page and f"<strong>1</strong> of {len(keys)} practised" in page
    assert f"1 of {len(keys)} practised" in client.get("/prep").text  # the index row

    # unticking with an empty note removes the entry
    client.post(f"/prep/{pid}/q/{keys[0]}", data={"note": ""}, headers={"HX-Request": "true"})
    assert keys[0] not in store.get(connect(db), pid)["progress"]


def test_marks_are_refused_for_another_user_and_for_an_unknown_question(signed):
    client, uid, db = signed(FakePrep())
    pid = start(client)
    tick_all(client, pid)
    key = _keys(db, pid)[0]
    assert client.post(f"/prep/{pid}/q/{'0' * 12}", data={"done": "1"}).status_code == 404
    assert client.post(f"/prep/{pid}/q/not-a-key", data={"done": "1"}).status_code == 404
    c = connect(db)
    other = c.execute(
        "INSERT INTO users(email, display_name) VALUES ('other.person@example.org', 'Other')"
    ).lastrowid
    c.execute("UPDATE interview_preps SET user_id = ? WHERE id = ?", (other, pid))
    c.commit()
    c.close()
    assert client.post(f"/prep/{pid}/q/{key}", data={"done": "1"}).status_code == 404
    assert store.get(connect(db), pid)["progress"] == {}
    with pytest.raises(ValueError):
        store.set_progress(connect(db), pid, 'x" , "y', done=True, note="")


def test_making_a_pack_again_clears_its_marks(signed):
    client, uid, db = signed(FakePrep(enabled=False))  # the rules pack: making it again is allowed
    pid = start(client)
    key = _keys(db, pid)[0]
    client.post(f"/prep/{pid}/q/{key}", data={"done": "1", "note": "old"})
    assert store.get(connect(db), pid)["progress"][key]["done"] is True
    assert start(client) == pid
    assert store.get(connect(db), pid)["progress"] == {}


def test_long_unbroken_text_is_rendered_and_the_page_lets_it_wrap(signed):
    """2026-12-07: one long token (a URL in a resume line) widened every question past the screen, and the start
    form's checkbox was as wide as the form. The rules that stop both are in fit.css."""
    token = "ReconciliationPlatformMigration" * 5
    qs = answers(n_role=5)
    qs[0]["why"] = f"The posting names {token}."
    client, _, db = signed(FakePrep(questions=qs))
    start_page = client.get("/jobs/1/prep").text
    assert 'class="check prep-check"' in start_page and 'class="check-actions"' not in start_page
    pid = start(client)
    tick_all(client, pid)
    assert token in client.get(f"/prep/{pid}").text
    css = client.get("/static/fit.css").text
    assert ".prep-page, .prep-index { overflow-wrap: anywhere; }" in css
    assert '.check-form .prep-check input[type="checkbox"] { width: 18px;' in css


def test_the_brief_is_shown_while_the_questions_are_written(signed):
    client, _, _ = signed(FakePrep())
    pid = start(client)
    first = client.get(f"/prep/{pid}").text
    assert "on the web" in first and "is-now" in first and "invoicing software" not in first
    assert client.post(f"/prep/{pid}/tick").status_code == 200  # the company step
    mid = client.get(f"/prep/{pid}").text
    assert "invoicing software" in mid and "Writing the questions" in mid and 'class="prep-qform"' not in mid
    tick_all(client, pid)
    done = client.get(f"/prep/{pid}").text
    assert 'class="prep-qform"' in done and "fictional.example" in done and "data-prep-tools" in done


def test_the_same_wording_in_two_groups_is_two_questions():
    a = {"group": "role", "question": "Why this  team?"}
    assert store.qkey(a) == store.qkey({"group": "role", "question": "why this team?"})
    assert store.qkey(a) != store.qkey({"group": "company", "question": "Why this team?"})
