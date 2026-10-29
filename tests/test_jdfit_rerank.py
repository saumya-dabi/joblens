"""JD Fit rerank with a fake LLM client (no network): LLM path, cache hit path, fallbacks, budget, kill switch."""

from __future__ import annotations

import json
import threading
import time

import pytest

from joblens.db import connect, migrate
from joblens.llm import LLMResult
from joblens.match.jdfit import rerank
from joblens.match.jdfit.engine import PROMPT_VERSION
from joblens.match.jdfit.lines import resume_sha256

RESUME = """Product Manager - Fictional Payments Co | Jan 2021 - Present
- Shipped a RAG support assistant to 2,000 customers, cutting tickets by 30%.
- Led a cross-functional pod of 9 engineers and designers.
- Ran SQL funnel analysis and A/B tests on onboarding.
"""

REQS = {
    "requirements": [
        {
            "id": "R1",
            "text": "Shipped an LLM feature to production",
            "priority": "must",
            "category": "technical",
        },
        {
            "id": "R2",
            "text": "5+ years building iOS apps in Swift",
            "priority": "must",
            "category": "technical",
        },
        {"id": "R3", "text": "SQL and product analytics", "priority": "nice", "category": "product_craft"},
    ]
}
MATCHES = {
    "matches": [
        {"req_id": "R1", "strength": "strong", "evidence_ids": ["L1"], "reason": "rag assistant"},
        {"req_id": "R2", "strength": "partial", "evidence_ids": ["L77"], "reason": "hallucinated id"},
        {"req_id": "R3", "strength": "strong", "evidence_ids": ["L3"], "reason": "sql"},
    ]
}


class FakeClient:
    """Stands in for LLMClient: answers extraction and matching prompts, records calls, optional delay/failure."""

    def __init__(self, *, enabled=True, fail=False, delay=0.0):
        self.enabled = enabled
        self.fail = fail
        self.delay = delay
        self.calls: list[str] = []
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def complete_json(self, prompt, *, conn=None, kind="misc", validate=None, deadline_s=100.0, **_):
        with self.lock:
            self.calls.append(kind)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(self.delay)
            if self.fail:
                return None
            data = REQS if kind == "jdfit_req" else MATCHES
            assert validate is None or validate(data)
            return LLMResult(data, "fake:model", False, 1, "k")
        finally:
            with self.lock:
                self.active -= 1


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "jdfit.db")
    migrate(c)
    for i in range(1, 8):
        c.execute(
            "INSERT INTO jobs(id, fingerprint, title, company_name, description_text) VALUES (?, ?, ?, ?, ?)",
            (i, f"fp{i}", f"Job {i}", "Fictional Co", f"Job {i}: must have LLM experience and Swift."),
        )
    yield c
    c.close()


def jobs(n=3):
    return [(i, f"Job {i}", f"Job {i}: must have LLM experience and Swift.") for i in range(1, n + 1)]


def test_llm_path_validates_scores_and_caches(conn):
    fake = FakeClient()
    out = rerank(conn, RESUME, jobs(2), stage2_scores={1: 80, 2: 60}, client=fake)
    r = out[1]
    assert r.source == "llm" and not r.cached
    # R1 strong (2), R2 revoked -> gap (0 of 2), R3 strong (1): 3/5 = 60, one must gap -> cap 69 (not binding)
    assert (r.score, r.band, r.capped) == (60, "Medium", False)
    verdicts = [(q["verdict"], q["evidence_line_id"]) for q in r.requirements]
    assert verdicts == [("strong", "L1"), ("gap", None), ("strong", "L3")]
    assert r.requirements[0]["evidence_text"].startswith("Shipped a RAG")
    assert r.must_gaps == ["5+ years building iOS apps in Swift"]
    assert fake.calls.count("jdfit_req") == 2 and fake.calls.count("profile") == 2
    rows = conn.execute("SELECT job_id, stage, result_json FROM match_cache ORDER BY job_id").fetchall()
    assert [(row[0], row[1]) for row in rows] == [(1, "rerank"), (2, "rerank")]
    assert "Shipped a RAG" not in rows[0][2]  # no resume text stored in match_cache


def test_cache_hit_path_makes_no_llm_calls(conn):
    rerank(conn, RESUME, jobs(2), stage2_scores={1: 80, 2: 60}, client=FakeClient())
    fake = FakeClient()
    out = rerank(conn, RESUME, jobs(2), stage2_scores={1: 80, 2: 60}, client=fake)
    assert fake.calls == []
    assert all(r.source == "llm" and r.cached for r in out.values())
    assert out[1].requirements[0]["evidence_text"].startswith("Shipped a RAG")  # rehydrated from the resume
    # a different resume is a different cache key
    fake2 = FakeClient()
    rerank(conn, RESUME + "- Wrote PRDs.\n", jobs(1), stage2_scores={1: 80}, client=fake2)
    assert len(fake2.calls) == 2


def test_use_cache_false_bypasses_match_cache(conn):
    rerank(conn, RESUME, jobs(1), stage2_scores={1: 80}, client=FakeClient())
    fake = FakeClient()
    out = rerank(conn, RESUME, jobs(1), stage2_scores={1: 80}, client=fake, use_cache=False)
    assert len(fake.calls) == 2 and out[1].source == "llm" and not out[1].cached


def test_stale_or_unevidenced_cache_rows_are_ignored(conn):
    rsha = resume_sha256(RESUME)
    bad = {"v": "old", "score": 99, "band": "High", "requirements": []}
    forged = {
        "v": PROMPT_VERSION,
        "score": 99,
        "band": "High",
        "requirements": [{"text": "x", "must": True, "verdict": "strong", "evidence_line_id": "L50"}],
    }
    for jid, row in ((1, bad), (2, forged)):
        conn.execute(
            "INSERT INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
            (rsha, jid, json.dumps(row)),
        )
    fake = FakeClient()
    out = rerank(conn, RESUME, jobs(2), stage2_scores={1: 80, 2: 60}, client=fake)
    assert len(fake.calls) == 4 and all(r.score == 60 for r in out.values())


def test_fallback_when_llm_disabled(conn):
    fake = FakeClient(enabled=False)
    out = rerank(conn, RESUME, jobs(3), stage2_scores={1: 81.6, 2: 55, 3: 10}, client=fake, top_n=2)
    assert list(out) == [1, 2]  # top_n by stage-2 score
    assert fake.calls == []
    assert [(r.source, r.score, r.band, r.requirements) for r in out.values()] == [
        ("fallback", 82, "High", []),
        ("fallback", 55, "Medium", []),
    ]
    assert out[1].note == "llm disabled"


def test_fallback_when_chain_exhausted_is_not_cached(conn):
    out = rerank(conn, RESUME, jobs(2), stage2_scores={1: 70, 2: 40}, client=FakeClient(fail=True))
    assert all(r.source == "fallback" and r.requirements == [] for r in out.values())
    assert out[2].score == 40 and out[2].band == "Low" and out[2].note == "llm unavailable"
    assert conn.execute("SELECT COUNT(*) FROM match_cache").fetchone()[0] == 0


def test_fallback_for_empty_description_and_empty_resume(conn):
    fake = FakeClient()
    out = rerank(conn, RESUME, [(1, "Job 1", "  ")], stage2_scores={1: 65}, client=fake)
    assert out[1].source == "fallback" and out[1].note == "no description" and fake.calls == []
    out = rerank(conn, "", jobs(1), stage2_scores={1: 65}, client=fake)
    assert out[1].note == "empty resume"


def test_bounded_concurrency_and_time_budget(conn):
    fake = FakeClient(delay=0.3)
    t0 = time.monotonic()
    out = rerank(
        conn, RESUME, jobs(7), stage2_scores={i: 100 - i for i in range(1, 8)}, client=fake, budget_s=1.0
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 1.6
    assert fake.max_active <= 3
    assert len(out) == 7
    sources = [r.source for r in out.values()]
    assert "llm" in sources and "fallback" in sources
    assert {r.note for r in out.values() if r.source == "fallback"} <= {"time budget", "llm unavailable"}
    time.sleep(1.0)  # let stragglers finish: they must not write through the closed proxy
    cached = conn.execute("SELECT COUNT(*) FROM match_cache").fetchone()[0]
    assert cached == sum(1 for s in sources if s == "llm")
