"""Tests for the P4 known-item match eval harness (evals/match): constraints, target resolution, metrics, the
stub ranker and the shape of the committed eval set. Synthetic data only; no live DB."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from joblens.db import connect, migrate
from joblens.profile.models import Preferences, Profile

HERE = Path(__file__).resolve().parents[1] / "evals" / "match"
sys.path.insert(0, str(HERE))


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


constraints = _load("constraints", "constraints.py")
ev = _load("eval_match_harness", "eval.py")
stub = _load("stub_ranker", "stub_ranker.py")

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def job(**kw):
    base = {
        "id": 1, "title": "Senior Data Analyst", "company_name": "Acme Fictional", "description_text": "SQL",
        "country_code": "GB", "workplace": "onsite", "employment_type": "full_time", "seniority": "senior",
        "posted_at": iso(3), "first_seen_at": iso(3), "closed_at": None, "owner_user_id": None,
        "salary_min": None, "salary_max": None, "salary_currency": None, "salary_period": None,
    }  # fmt: skip
    base.update(kw)
    return base


PREFS = Preferences(countries=["GB"], remote_ok=False, seniority=["senior", "lead"], job_types=["full_time"])


# --------------------------------------------------------------------------- constraints


def test_clean_job_passes():
    assert constraints.check_job(job(), PREFS, now=NOW) == ([], [])


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"closed_at": iso(1)}, "not_visible"),
        ({"posted_at": iso(50), "first_seen_at": iso(50)}, "not_visible"),
        ({"owner_user_id": 7}, "not_visible"),
        ({"country_code": "US"}, "country"),
        ({"country_code": "US", "workplace": "hybrid"}, "country"),
        ({"country_code": "US", "workplace": "remote"}, "country"),  # remote_ok is false
        ({"employment_type": "internship"}, "job_type"),
        ({"employment_type": "contract"}, "job_type"),
        ({"seniority": "junior"}, "seniority"),
        ({"seniority": "intern", "employment_type": "unknown"}, "seniority"),
        ({"description_text": "We build sports BETTING tools"}, "dealbreaker"),
    ],
)
def test_each_hard_violation(kw, code):
    prefs = PREFS.model_copy(update={"dealbreakers": ["betting"]})
    hard, _ = constraints.check_job(job(**kw), prefs, now=NOW)
    assert hard == [code]


def test_soft_and_tolerated_cases():
    remote_ok = PREFS.model_copy(update={"remote_ok": True})
    assert constraints.check_job(job(country_code="US", workplace="remote"), remote_ok, now=NOW) == (
        [],
        ["remote_other_country"],
    )
    assert constraints.check_job(job(country_code=None), PREFS, now=NOW) == ([], ["country_unknown"])
    # one level away from a preferred level is inside the band; unknowns never violate
    for s in ("mid", "executive", "unknown", None):
        assert constraints.check_job(job(seniority=s), PREFS, now=NOW)[0] == []
    assert constraints.check_job(job(employment_type="unknown"), PREFS, now=NOW)[0] == []
    # dealbreakers match whole words only
    prefs = PREFS.model_copy(update={"dealbreakers": ["bet"]})
    assert constraints.check_job(job(description_text="better tooling"), prefs, now=NOW)[0] == []
    # the owner sees their own private job
    assert constraints.check_job(job(owner_user_id=7), PREFS, now=NOW, user_id=7)[0] == []


def test_salary_floor():
    prefs = PREFS.model_copy(update={"salary_floor": 60000, "salary_currency": "GBP"})
    low = job(salary_max=4000, salary_currency="GBP", salary_period="month")  # 48k/yr
    assert constraints.check_job(low, prefs, now=NOW)[0] == ["salary"]
    assert constraints.check_job(job(salary_max=70000, salary_currency="GBP"), prefs, now=NOW)[0] == []
    assert constraints.check_job(job(salary_max=10, salary_currency="USD"), prefs, now=NOW)[0] == []


# --------------------------------------------------------------------------- DB-backed harness


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "m.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('greenhouse', 'ats')")
    fresh = datetime.now(UTC) - timedelta(days=2)
    ts = fresh.strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [
        # id, fingerprint, title, company, country, workplace, seniority, etype, desc, closed
        (1, "fp-target", "Senior Payroll Analyst", "Fictional Ledger Ltd", "GB", "onsite", "senior", "full_time",
         "payroll reconciliation xero sage pensions auto-enrolment", None),
        (2, "fp-dup", "Senior Payroll Analyst", "Fictional Ledger Ltd", "GB", "onsite", "senior", "full_time",
         "payroll reconciliation xero sage pensions", None),
        (3, "fp-neg", "Senior Payroll Analyst", "Other Fictional Co", "US", "onsite", "senior", "full_time",
         "payroll reconciliation xero sage pensions auto-enrolment", None),
        (4, "fp-closed", "Senior Payroll Analyst", "Gone Fictional", "GB", "onsite", "senior", "full_time",
         "payroll reconciliation", ts),
        (5, "fp-intern", "Payroll Intern", "Fictional Ledger Ltd", "GB", "onsite", "intern", "internship",
         "payroll reconciliation xero sage pensions auto-enrolment", None),
    ]  # fmt: skip
    for r in rows:
        conn.execute(
            "INSERT INTO jobs(id, fingerprint, title, company_name, country_code, workplace, seniority, "
            "employment_type, description_text, closed_at, posted_at, first_seen_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (*r, ts, ts),
        )
    conn.execute("INSERT INTO job_sources(job_id, source_id, external_id) VALUES (2, 'greenhouse', 'gh-2')")
    conn.commit()
    yield conn
    conn.close()


def item(tmp_path: Path, pid="p1", job_id=1, fp="fp-target", sources=(), negs=()) -> dict:
    (tmp_path / "resumes").mkdir(exist_ok=True)
    (tmp_path / "resumes" / f"{pid}.txt").write_text(
        "FICTIONAL PERSONA — synthetic test data\n\nASHA FICTIONAL\nSenior Payroll Analyst\nLondon, United Kingdom\n\n"
        "EXPERIENCE\nSenior Payroll Analyst | Invented Payroll Co | London\nJan 2018 – Present\n"
        "- Ran monthly payroll reconciliation for 3,000 staff.\n\nSKILLS\nPayroll, Xero, Sage, Pensions, Excel\n"
    )
    return {
        "pid": pid, "industry": "finance_accounting", "job_id": job_id, "fingerprint": fp, "canonical_url": None,
        "sources": [list(s) for s in sources], "title": "Senior Payroll Analyst", "country": "GB",
        "workplace": "onsite", "resume": f"resumes/{pid}.txt",
        "prefs": {"countries": ["GB"], "remote_ok": False, "seniority": ["senior", "lead"],
                  "job_types": ["full_time"], "dealbreakers": []},
        "hard_negatives": [{"job_id": n, "fingerprint": None, "reason": "wrong_country"} for n in negs],
    }  # fmt: skip


def test_resolve_target(db, tmp_path):
    assert ev.resolve_target(db, item(tmp_path)) == ({1}, "ok")
    # target id gone/hidden, but its recorded source id now lives on job 2 (merged / re-ingested)
    assert ev.resolve_target(db, item(tmp_path, job_id=4, fp="x", sources=[("greenhouse", "gh-2")])) == (
        {2},
        "moved",
    )
    # same fingerprint resolves too; a closed target with no visible alias is stale
    assert ev.resolve_target(db, item(tmp_path, job_id=999, fp="fp-dup"))[1] == "moved"
    assert ev.resolve_target(db, item(tmp_path, job_id=4, fp="fp-closed")) == (set(), "stale")


def test_evaluate_metrics_with_fake_ranker(db, tmp_path):
    items = [
        item(tmp_path, "p1", negs=[3]),  # target at rank 2 behind a leaked hard negative
        item(tmp_path, "p2", job_id=999, fp="fp-dup"),  # alias (job 2) at rank 1
        item(tmp_path, "p3", job_id=4, fp="fp-closed"),  # stale: excluded
        item(tmp_path, "p4", job_id=5, fp="fp-intern"),  # never returned: miss
    ]
    answers = {"p1": [3, 1, 5], "p2": [2, 1], "p3": [1], "p4": [1, 2]}
    order = iter(["p1", "p2", "p3", "p4"])

    def fake_rank(conn, profile, prefs, *, limit=50, user_id=None, now=None):
        assert isinstance(profile, Profile) and isinstance(prefs, Preferences)
        assert profile.titles and limit >= 20
        return [{"job_id": j} for j in answers[next(order)]]

    res = ev.evaluate(db, items, fake_rank, base=tmp_path, log=lambda _: None)
    s = res["summary"]
    assert (s["pairs"], s["evaluated"], s["stale"], s["moved"]) == (4, 3, 1, 1)
    assert s["recall@10"] == round(2 / 3, 4)
    assert s["mrr"] == round((0.5 + 1.0 + 0.0) / 3, 4)
    assert s["hard_negative_leaks"] == 1
    # job 3 (US onsite) and job 5 (internship, seniority intern) violate; p4's own target 5 is not in its top
    assert s["violations_by_code"]["country"] == 1
    assert s["violations_by_code"]["job_type"] == 1 and s["violations_by_code"]["seniority"] == 1
    assert s["pass"] == {"recall@10": False, "mrr": False, "violations_top20": False}


def test_collapsed_also_ids_count_as_the_same_posting(db, tmp_path):
    items = [item(tmp_path, "p1", negs=[3]), item(tmp_path, "p2", job_id=2, fp="fp-dup")]
    answers = {
        # target 1 collapsed under job 2 (same company + title, another city): a hit at rank 1
        "p1": [{"job_id": 2, "evidence": {"also_ids": [1]}}],
        # a hard negative hidden in also_ids is still a leak
        "p2": [{"job_id": 2, "evidence": {"also_ids": [3]}}],
    }
    order = iter(["p1", "p2"])

    def fake_rank(conn, profile, prefs, *, limit=50, user_id=None, now=None):
        return answers[next(order)]

    items[1]["hard_negatives"] = [{"job_id": 3, "fingerprint": None, "reason": "wrong_country"}]
    res = ev.evaluate(db, items, fake_rank, base=tmp_path, log=lambda _: None)
    p1, p2 = res["items"]
    assert p1["rank"] == 1 and p1["hit_via_also_ids"] is True
    assert p2["rank"] == 1 and "hit_via_also_ids" not in p2
    assert len(p2["hard_negative_leaks"]) == 1
    assert ev.split_of("p058") == "dev" and ev.split_of("p027") == "held"
    assert res["summary"]["by_split"]["held"]["recall@10"] == 1.0


def test_ranker_crash_is_a_reported_miss(db, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("no embeddings")

    s = ev.evaluate(db, [item(tmp_path)], boom, base=tmp_path, log=lambda _: None)["summary"]
    assert s["errors"] == 1 and s["recall@10"] == 0.0


def test_stub_ranker_finds_target_and_filters(db, tmp_path):
    from joblens.profile.rules import parse_text

    it = item(tmp_path)
    profile = parse_text((tmp_path / it["resume"]).read_text())
    out = stub.rank(db, profile, PREFS, limit=10)
    ids = [r.job_id for r in out]
    assert ids and set(ids) <= {1, 2}  # 3 is US, 4 closed, 5 an internship
    assert all(0 <= r.score <= 100 for r in out)


def test_append_readme(tmp_path):
    s = ev.summarise([])
    s["latency_ms"] = {"p50": 1.0, "p95": 2.0, "mean": 1.0, "max": 2.0}
    readme = tmp_path / "README.md"
    readme.write_text("# x\n")
    ev.append_readme(s, "stub", tmp_path / "r.json", path=readme)
    ev.append_readme(s, "stub", tmp_path / "r.json", path=readme)
    text = readme.read_text()
    assert text.count("## Run log") == 1 and text.count("| stub |") == 2


# --------------------------------------------------------------------------- the committed eval set


def test_known_item_set_shape():
    items = ev.load_items()
    assert len(items) >= 60
    assert len({it["industry"] for it in items}) >= 12
    assert len({it["country"] for it in items if it["country"]}) >= 6
    assert sum(1 for it in items if it["hard_negatives"]) >= 15
    assert len({it["pid"] for it in items}) == len(items)
    for it in items:
        Preferences(**it["prefs"])  # the persona preferences are valid API input
        text = (HERE / it["resume"]).read_text()
        assert text.startswith("FICTIONAL PERSONA — synthetic test data"), it["pid"]
        assert 150 <= len(text.split()) <= 350, it["pid"]
        comp = re.sub(r"\s+(inc|ltd|llc|gmbh|plc|corp)\.?$", "", it["company"], flags=re.I)
        assert not re.search(rf"(?<!\w){re.escape(comp)}(?!\w)", text, re.I), it["pid"]
        assert it.get("leak_max_overlap_words", 0) < 12, it["pid"]
        for n in it["hard_negatives"]:
            assert n["job_id"] != it["job_id"] and n["reason"] in (
                "wrong_country",
                "internship",
                "dealbreaker",
            )


def test_items_json_roundtrip():
    for ln in (HERE / "known_items.jsonl").read_text().splitlines():
        assert json.loads(ln)["resume"].startswith("resumes/")
