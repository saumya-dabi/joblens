"""v3 pane = card (DR-022 one score per job): the desktop feed's detail pane shows exactly the score and state of the
card that opened it. Production bug (2026-11-03): /demo card "90 estimate" opened a pane "62 checked", because the pane
(job_detail) also served an out-of-window cached deep check that the card (the rerank window only) never shows.

Fictional data only: the synthetic index from test_match_retrieve, the fictional sample resume and test-local fixture
fits (model 'fixture-model').
"""

from __future__ import annotations

import re

from joblens.match import rerank_jobs
from tests.test_redesign_feed_truth import _fits_for_every_job, cards
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture

HX = {"HX-Request": "true"}


def _pane_score(html: str) -> tuple[int | str, str]:
    """(shown score, state) of the pane's one score."""
    sec = re.search(r'<div class="pane-score">(.*?)</div>', html, re.S)
    assert sec, html[:2000]
    raw = re.search(r'class="onescore-num[^"]*" aria-hidden="true">(\w+)<', sec.group(1)).group(1)
    num = int(raw) if raw.isdigit() else raw  # DR-037: an estimate shows its level word
    state = re.search(r'class="onescore-state is-(\w+)"', sec.group(1)).group(1)
    return num, state


def _demo_feed(client, *, seed_first: bool) -> tuple[int, list[tuple[int, int, str]], list[int]]:  # noqa: F811
    conn = client.app.state.db
    top = _fits_for_every_job(conn) if seed_first else None
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    if top is None:
        top = _fits_for_every_job(conn)
    html = client.get(f"/p/{pid}/feed").text
    # The pane bug needs the AI step on (job_detail only reads match_cache then); turn it on after the feed renders.
    client.app.state.settings.llm_enabled = True
    return pid, cards(html), top


def _assert_pane_equals_card(client, pid: int, card: tuple[int, int, str]) -> None:  # noqa: F811
    jid, num, state = card
    r = client.get(f"/jobs/{jid}/pane?p={pid}", headers=HX)
    assert r.status_code == 200
    assert _pane_score(r.text) == (num, state), f"job {jid}: card {num} {state}, pane {_pane_score(r.text)}"


def test_pane_shows_the_card_score_for_estimate_and_checked_cards(client):  # noqa: F811
    """Seeded demo: a page-1 estimate card (cached fit outside the window) and a checked card both open a pane with
    the card's own score and state."""
    pid, page, top = _demo_feed(client, seed_first=True)
    window = set(top[: rerank_jobs.top_n_setting()])
    estimates = [c for c in page if c[2] == "estimate" and c[0] in set(top) - window]
    checked = [c for c in page if c[2] == "checked"]
    assert estimates and checked, page
    _assert_pane_equals_card(client, pid, estimates[0])
    _assert_pane_equals_card(client, pid, checked[0])


def test_pane_shows_the_checked_card_score_on_a_cold_created_demo(client):  # noqa: F811
    """Demo created on a cold cache (no seeded rerank row): its window cards are checked from the sample fits, and
    their panes say the same; out-of-window cards stay estimates in the pane too."""
    pid, page, top = _demo_feed(client, seed_first=False)
    checked = [c for c in page if c[2] == "checked"]
    estimates = [c for c in page if c[2] == "estimate" and c[0] in set(top)]
    assert checked and estimates, page
    _assert_pane_equals_card(client, pid, checked[0])
    _assert_pane_equals_card(client, pid, estimates[0])
