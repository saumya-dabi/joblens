"""Redesign fix Batch 2 (audit RA-3, RA-4): the feed tells the truth.

- RA-3: page 1 of every feed (guest/signed-in feed, /demo, /jobs/sample) is ordered by the one score each card shows
  (the checked score when a deep check exists, else the estimate; Stage 2 order breaks ties). Later pages keep Stage 2.
- RA-4: demo and sample fits attach only to the rerank window (the deep-checked set), and the deep-check bar counts
  exactly the cards that render as checked.

Fictional data only: the synthetic index from test_match_retrieve, the fictional sample resume and test-local fixture
fits in the real engine's match_cache format (model id 'fixture-model').
"""

from __future__ import annotations

import json
import re

from joblens.match import rerank_jobs
from joblens.web import demo as D
from joblens.web import sample as S
from tests.test_sample_feed import _sample_top_ids, client  # noqa: F401 - pytest fixture
from tests.test_web_pages import env  # noqa: F401 - pytest fixture

# 60+ character requirement texts, as real postings write them (trailing periods included).
LONG_GAPS = (
    "Experience taking machine-learning products to market at enterprise scale.",
    "Ability to travel to client sites across the region for up to a week a month.",
    "Hands-on ownership of card-present payment compliance audits and their evidence.",
)
LONG_CREDIT = "Data-informed roadmap ownership across several cross-functional product squads."


def fit_payload(
    score: int,
    line_id: str,
    *,
    capped: bool = False,
    gaps: tuple[str, ...] = (),
    credit: str = "Fixture requirement for the card",
    verdict: str = "strong",
) -> dict:
    """One match_cache payload (stage 'rerank') in the real engine's format; test-local, model 'fixture-model'."""
    from joblens.match.jdfit.engine import PROMPT_VERSION, band_for

    reqs = [
        {
            "text": credit,
            "must": True,
            "category": "experience",
            "verdict": verdict,
            "evidence_line_id": line_id,
            "reason": "fixture",
        }
    ]
    reqs += [
        {
            "text": g,
            "must": True,
            "category": "experience",
            "verdict": "gap",
            "evidence_line_id": None,
            "reason": "fixture",
        }
        for g in gaps
    ]
    return {
        "v": PROMPT_VERSION,
        "score": score,
        "band": band_for(score),
        "capped": capped,
        "must_gaps": list(gaps),
        "models": ["fixture-model"],
        "requirements": reqs,
    }


def put_fits(conn, specs: dict[int, dict]) -> list[int]:
    """Write test-local fixture fits for the sample resume: job id -> fit_payload kwargs (score required)."""
    from joblens.match.jdfit.lines import resume_lines, resume_sha256
    from joblens.profile import api as profile_api

    s = D.sample(profile_api._as_of())
    rsha = resume_sha256(s.text)
    line_ids = [ln.id for ln in resume_lines(s.text)]
    for i, (jid, spec) in enumerate(specs.items()):
        spec = dict(spec)
        payload = fit_payload(spec.pop("score"), line_ids[i % len(line_ids)], **spec)
        conn.execute(
            "INSERT OR REPLACE INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
            (rsha, jid, json.dumps(payload)),
        )
    return list(specs)


def cards(html: str) -> list[tuple[int, int | str, str]]:
    """(job id, shown score, state) for every job card, in page order. DR-037: a checked card shows its number, an
    estimate card its level word (High, Medium, Low)."""
    out = []
    for jid, body in re.findall(r'<li class="job[^"]*" id="job-(\d+)">(.*?)</li>', html, re.S):
        raw = re.search(r'class="onescore-num[^"]*" aria-hidden="true">(\w+)<', body).group(1)
        num = int(raw) if raw.isdigit() else raw
        state = re.search(r'class="onescore-state is-(\w+)"', body).group(1)
        out.append((int(jid), num, state))
    return out


def bar(html: str) -> tuple[int | None, list[int], str]:
    """(the bar's "Checked N", its band tallies, the bar's text) from the deep-check section."""
    sec = re.search(r'<section id="deep-check".*?</section>', html, re.S).group(0)
    m = re.search(r"Checked (\d+) jobs", sec)
    tallies = [
        int(x)
        for x in re.findall(r"<b>(\d+)</b> (?:strong fits? \(80\+\)|good \(60-79\)|weak \(&lt;60\))", sec)
    ]
    return (int(m.group(1)) if m else None), tallies, sec


def assert_bar_matches_cards(html: str) -> int:
    checked = [c for c in cards(html) if c[2] == "checked"]
    n, tallies, sec = bar(html)
    if not checked:
        assert n is None and "Deep check · 0 of" in sec, sec
        return 0
    assert n == len(checked), f"bar says Checked {n}, {len(checked)} cards render as checked"
    assert sum(tallies) == n, f"band tallies {tallies} do not sum to {n}"
    return n


def assert_shown_scores_descend(html: str) -> list[int]:
    """DR-037: page 1 is the checked group, best checked score first, then the estimates (never interleaved)."""
    cs = cards(html)
    assert cs, "no cards"
    states = [c[2] for c in cs]
    n = states.count("checked")
    assert states == ["checked"] * n + ["estimate"] * (len(cs) - n), (
        f"checked and estimates interleave: {states}"
    )
    shown = [c[1] for c in cs[:n]]
    assert shown == sorted(shown, reverse=True), f"the checked group is not best first: {shown}"
    return shown


# ------------------------------------------------------------------------------------------ RA-3 order


def _item(jid: int, title: str, score: float) -> dict:
    return {
        "job_id": jid,
        "title": title,
        "company_name": "Fictional Co",
        "location": "Remote",
        "workplace": "remote",
        "fresh_at": "2026-11-01T08:00:00Z",
        "score": score,
        "sources": [],
        "fit": None,
    }


def _checked_fit(score: int, *, capped: bool = False, gaps: tuple[str, ...] = ()) -> dict:
    reqs = [
        {
            "text": "Fictional SQL analysis",
            "must": True,
            "verdict": "strong",
            "evidence_line_id": "L3",
            "evidence_text": "Wrote fictional SQL.",
        }
    ] + [{"text": g, "must": True, "verdict": "gap", "evidence_line_id": None} for g in gaps]
    return {
        "source": "llm",
        "score": score,
        "band": "High" if score >= 70 else "Low",
        "capped": capped,
        "must_gaps": list(gaps),
        "requirements": reqs,
    }


def _fake_api(monkeypatch, *, total: int = 24):
    """The JSON API as the feed page sees it: Stage 2 order A, B, C, D where A and B carry deep checks (49 capped,
    84) and C, D are estimates (90, 88)."""
    from joblens.web import router as web_router

    fits = {
        1: _checked_fit(49, capped=True, gaps=("Fictional gap one.", "Fictional gap two.")),
        2: _checked_fit(84),
    }
    stage2 = [
        _item(1, "Job A", 92.0),
        _item(2, "Job B", 91.0),
        _item(3, "Job C", 90.0),
        _item(4, "Job D", 88.0),
    ]

    def get_feed(profile_id, request, **kw):
        items = []
        for it in stage2:
            d = dict(it)
            d["fit"] = fits.get(d["job_id"])
            items.append(d)
        return {"items": items, "total": total, "your_jobs": [], "your_jobs_total": 0, "timing_ms": {}}

    def get_rerank(profile_id, request):
        return {
            "status": "done",
            "n_done": 2,
            "n_total": 2,
            "items": [{"job_id": j, "fit": f} for j, f in fits.items()],
        }

    monkeypatch.setattr(web_router.match_api, "get_feed", get_feed)
    monkeypatch.setattr(web_router.match_api, "get_rerank", get_rerank)


def test_feed_page_one_puts_checked_jobs_first_without_mixing_scales(env, monkeypatch):  # noqa: F811
    """DR-037 (was RA-3): fits 49 (capped) and 84 plus estimates 90 and 88 render as the checked group 84, 49, then
    the estimates as levels in Stage 2 order; a checked score is never sorted against an estimate."""
    client, pid = env  # noqa: F811 - the env fixture's client
    _fake_api(monkeypatch)
    html = client.get(f"/p/{pid}/feed").text
    assert [(c[1], c[2]) for c in cards(html)] == [
        (84, "checked"),
        (49, "checked"),
        ("High", "estimate"),
        ("High", "estimate"),
    ]
    assert "checked jobs first, then the rest by estimate" in html and "Checked against your resume" in html
    assert assert_bar_matches_cards(html) == 2
    frag = client.get(f"/p/{pid}/feed", headers={"HX-Request": "true", "HX-Target": "results"}).text
    assert [c[0] for c in cards(frag)] == [2, 1, 3, 4]


def test_feed_pages_after_the_first_keep_stage2_order(env, monkeypatch):  # noqa: F811
    """RA-3: only page 1 is re-ordered (the rerank window sits inside it); "Show 20 more" keeps Stage 2 order."""
    client, pid = env  # noqa: F811 - the env fixture's client
    _fake_api(monkeypatch, total=60)
    more = client.get(f"/p/{pid}/feed?offset=20&fragment=more", headers={"HX-Request": "true"}).text
    assert [c[0] for c in cards(more)] == [1, 2, 3, 4]


def test_poll_that_sees_the_check_finish_offers_a_regroup_instead_of_reloading(env, monkeypatch):  # noqa: F811
    """RA-3: fits land on the cards out of band while a deep check runs; the poll that sees it finish asks for the
    results once more, so page 1 is re-ordered by the new checked scores (filters kept). A poll while it runs and
    the full page itself carry no reload hook (no loop)."""
    from joblens.web import router as web_router

    client, pid = env  # noqa: F811 - the env fixture's client
    _fake_api(monkeypatch)
    hx = {"HX-Request": "true"}
    done = client.get(f"/p/{pid}/deep-check?ids=1,2,3,4&age=7", headers=hx).text
    # DR-037: nothing reloads the list by itself; the finished bar offers the regroup, filters kept
    assert 'hx-trigger="load"' not in done, done
    btn = re.search(r"<button[^>]*data-regroup[^>]*>", done).group(0)
    assert (
        f'hx-get="/p/{pid}/feed?age=7"' in btn
        and 'hx-target="#results"' in btn
        and 'hx-swap="outerHTML"' in btn
    )
    assert ">Show checked jobs first</button>" in done
    assert 'hx-trigger="load"' not in client.get(f"/p/{pid}/feed").text
    monkeypatch.setattr(
        web_router.match_api,
        "get_rerank",
        lambda profile_id, request: {"status": "running", "n_done": 1, "n_total": 4, "items": []},
    )
    running = client.get(f"/p/{pid}/deep-check?ids=1,2,3,4", headers=hx).text
    assert 'hx-trigger="load"' not in running and 'hx-trigger="every 2s"' in running


def _low_window_fits(conn) -> list[int]:
    """Deep checks inside the window that score below the estimates around them (23 capped, 84, 45 capped)."""
    top = _sample_top_ids(conn)
    put_fits(
        conn,
        {
            top[0]: {"score": 23, "capped": True, "gaps": LONG_GAPS},
            top[1]: {"score": 84},
            top[2]: {"score": 45, "capped": True, "gaps": LONG_GAPS[:1]},
        },
    )
    return top


def test_demo_page_one_is_ordered_by_the_shown_score(client):  # noqa: F811
    _low_window_fits(client.app.state.db)
    html = client.get("/demo", follow_redirects=True).text
    shown = assert_shown_scores_descend(html)
    assert 84 in shown and 23 in shown
    assert "checked jobs first" in html


def test_sample_feed_is_ordered_by_the_shown_score(client):  # noqa: F811
    _low_window_fits(client.app.state.db)
    S.clear_cache()
    html = client.get(S.PATH).text
    shown = assert_shown_scores_descend(html)
    assert shown[0] == 84 and shown[-1] == 23
    # the structured data lists the jobs in the order the page shows them
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert [int(e["url"].rsplit("/", 1)[1]) for e in ld["itemListElement"]] == [c[0] for c in cards(html)]


# ------------------------------------------------------------------------------------------ RA-4 bar = cards


def _fits_for_every_job(conn) -> list[int]:
    """A cached deep check for every job the sample matches (more than the 10-job window)."""
    top = _sample_top_ids(conn, 50)
    assert len(top) > rerank_jobs.top_n_setting(), "the synthetic index must outgrow the rerank window"
    put_fits(conn, {jid: {"score": 90 - 3 * i, "capped": i % 4 == 3} for i, jid in enumerate(top)})
    return top


def test_demo_bar_counts_the_checked_cards_when_seeded_at_creation(client):  # noqa: F811
    """RA-4: the demo profile created with warm fits gets the window seeded; only those 10 cards are checked."""
    top = _fits_for_every_job(client.app.state.db)
    html = client.get("/demo", follow_redirects=True).text
    n = assert_bar_matches_cards(html)
    window = top[: rerank_jobs.top_n_setting()]
    assert n == len(window)
    assert {c[0] for c in cards(html) if c[2] == "checked"} == set(window)


def test_demo_bar_counts_the_checked_cards_when_fits_arrive_later(client):  # noqa: F811
    """RA-4: a demo profile created on a cold cache shows later real fits only for its top-10 window, and the bar
    (page and poll fragment) counts exactly those cards. No GET writes a rerank row (RA-27)."""
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    conn = client.app.state.db
    top = _fits_for_every_job(conn)
    html = client.get(f"/p/{pid}/feed").text
    n = assert_bar_matches_cards(html)
    window = top[: rerank_jobs.top_n_setting()]
    assert n == len(window)
    assert {c[0] for c in cards(html) if c[2] == "checked"} == set(window)
    ids = re.search(r'hx-post="/p/\d+/deep-check\?ids=([\d,]+)', html).group(1)
    poll = client.get(f"/p/{pid}/deep-check?ids={ids}", headers={"HX-Request": "true"}).text
    assert bar(poll)[0] == n
    assert poll.count('hx-swap-oob="true"') == n  # the cards the poll refreshes are the counted ones
    assert conn.execute("SELECT COUNT(*) FROM rerank_jobs").fetchone()[0] == 0


def test_sample_bar_counts_the_checked_cards_inside_the_window(client):  # noqa: F811
    """RA-4: /jobs/sample attaches fits only to the top-10 window and the bar counts exactly those cards."""
    top = _fits_for_every_job(client.app.state.db)
    S.clear_cache()
    html = client.get(S.PATH).text
    n = assert_bar_matches_cards(html)
    window = top[: rerank_jobs.top_n_setting()]
    assert n == len(window)
    assert {c[0] for c in cards(html) if c[2] == "checked"} == set(window)


def test_no_real_fits_means_a_not_checked_bar_and_no_checked_cards(client):  # noqa: F811
    for html in (client.get("/demo", follow_redirects=True).text, client.get(S.PATH).text):
        assert [c for c in cards(html) if c[2] == "checked"] == []
        assert assert_bar_matches_cards(html) == 0


# ------------------------------------------------------------------------------------------ startup warm-up


def test_startup_runs_the_demo_pre_check_as_a_sequential_warm_up_step_not_a_second_thread(
    tmp_path, monkeypatch
):
    """Batch-1 follow-up, fix round 1: the startup warm-up runs the demo's budget-bounded real pre-check as its own
    step after its ranking (same thread, behind its memory guard), for the configured database. The sample hook
    starts no thread of its own, and the month is claimed so the landing page doesn't start a second ranking next to
    the warm-up. Fakes only: the background warm-up itself never starts under pytest."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from joblens.config import Settings
    from joblens.main import create_app
    from joblens.match import warmup
    from joblens.profile.api import _as_of

    hooks: dict = {}

    def fake_start(db_path, sample=None, precheck=None):
        hooks.update(db_path=db_path, sample=sample, precheck=precheck)

    monkeypatch.setattr(warmup, "enabled", lambda db_path: True)
    monkeypatch.setattr(warmup, "start_if_enabled", fake_start)
    monkeypatch.setattr(D, "_warm_started", set())
    threads: list = []
    monkeypatch.setattr(D, "_warm", lambda *a: threads.append(a))  # the landing page's demo-warm thread body
    monkeypatch.setattr(D, "sample", lambda as_of: SimpleNamespace(profile="P", prefs="Q"))
    prechecked: list = []
    monkeypatch.setattr(
        D, "warm_sample_deep_check", lambda conn, db_path=None: prechecked.append((conn, db_path)) or 0
    )
    db = tmp_path / "warm.db"
    with TestClient(create_app(Settings(JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False))):
        pass
    assert hooks["sample"] is not None and hooks["precheck"] is not None
    assert hooks["sample"]() == ("P", "Q")
    assert prechecked == [] and threads == []  # the ranking step's hook only parses: no pre-check, no thread
    hooks["precheck"]("CONN")  # the warm-up's own step, on its own (read-only) connection
    assert prechecked == [("CONN", str(db))]
    # the landing page finds the month taken: no demo-warm ranking next to the warm-up's
    assert D.warm(_as_of(), str(db)) is False and threads == []
