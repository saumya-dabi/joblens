"""Tests for the P9 judge (scripts/scorecard.py): every row's judge fails on a known-bad measurement and passes on
a known-good one, plus the pure parsers it relies on. No network, no live database."""

from __future__ import annotations

import importlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sc = importlib.import_module("scorecard")
scm = importlib.import_module("scorecard_measure")

# ------------------------------------------------------------------------------------------------ known good / bad

LH_GOOD = {"performance": 95, "accessibility": 100, "best-practices": 100, "seo": 100}
TABLE_HEAD = "| ID | Severity | Status | Finding | Evidence |\n|---|---|---|---|---|\n"


def _walk(ok=True, errors=0):
    return {
        "completed": ok,
        "failed_step": None if ok else "save",
        "console_errors": [{"kind": "console.error", "text": "x"}] * errors,
    }


def _s10(err_targets=2, fetched=True, stale=False):
    return {
        "live_sources": ["greenhouse", "himalayas"],
        "groups": {
            "ats": {
                "result": "success",
                "stale": stale,
                "live": ["greenhouse"],
                "summaries": {
                    "greenhouse": {
                        "targets": 100,
                        "ok_targets": 100 - err_targets,
                        "error_targets": err_targets,
                    }
                },
            },
            "feeds": {
                "result": "success",
                "stale": False,
                "live": ["himalayas"],
                "summaries": {
                    "himalayas": {
                        "targets": 1,
                        "ok_targets": 1 if fetched else 0,
                        "error_targets": 0 if fetched else 1,
                    }
                },
            },
        },
    }


def _s12(fail: str | None = None):
    return {"checks": {c: {"ok": c != fail} for c in sc.S12_CHECKS}}


def _s13(identities=1, handshake=True, enabled=True):
    return {
        "providers": [
            {"id": "google", "enabled": enabled, "identities": identities, "handshake": {"ok": handshake}},
            {"id": "linkedin", "enabled": False, "identities": 0},
        ]
    }


SEC_OK = {"exists": True, "tables": 1, "rows": 2, "open_high_medium": [], "closed_text": "B608 accepted"}

CASES = {
    "S1": (
        {"returncode": 0, "lint_ok": True, "passed": 640, "failed": 0, "errors": 0, "prev_count": 612},
        [
            {"returncode": 2, "lint_ok": True, "passed": 630, "failed": 1, "errors": 0, "prev_count": 612},
            {"returncode": 0, "lint_ok": True, "passed": 600, "failed": 0, "errors": 0, "prev_count": 612},
            {"returncode": 2, "lint_ok": False, "passed": None, "prev_count": 612},
            {"returncode": 0, "lint_ok": True, "passed": 700, "failed": 0, "errors": 0, "prev_count": 701},
        ],
    ),
    "S2": (
        {"evaluated": 35, "recall@10": 0.914, "mrr": 0.75, "violations_top20": 0, "hard_negative_leaks": 0},
        [
            {
                "evaluated": 35,
                "recall@10": 0.886,
                "mrr": 0.706,
                "violations_top20": 0,
                "hard_negative_leaks": 0,
            },
            {
                "evaluated": 35,
                "recall@10": 0.95,
                "mrr": 0.69,
                "violations_top20": 0,
                "hard_negative_leaks": 0,
            },
            {"evaluated": 35, "recall@10": 0.95, "mrr": 0.8, "violations_top20": 1, "hard_negative_leaks": 0},
            {"evaluated": 35, "recall@10": 0.95, "mrr": 0.8, "violations_top20": 0, "hard_negative_leaks": 2},
            {"evaluated": 0, "recall@10": None, "mrr": None},
        ],
    ),
    "S3": (
        {"band_accuracy": "9/10", "credit_without_evidence": 0, "fallbacks": 0},
        [
            {"band_accuracy": "8/10", "credit_without_evidence": 0, "fallbacks": 0},
            {"band_accuracy": "10/10", "credit_without_evidence": 1, "fallbacks": 0},
            {"band_accuracy": "10/10", "credit_without_evidence": 0, "fallbacks": 2},
            {"band_accuracy": "5/5", "credit_without_evidence": 0, "fallbacks": 0},
            {"band_accuracy": None, "credit_without_evidence": 0, "fallbacks": 0},
        ],
    ),
    "S4": (
        {"sampled": 50, "judged": 48, "false_merges": [{"job_id": 1, "reason": "x"}]},
        [
            {"sampled": 50, "judged": 50, "false_merges": [{"job_id": 1}, {"job_id": 2}]},
            {"sampled": 50, "judged": 20, "false_merges": []},
            {"sampled": 30, "judged": 30, "false_merges": []},
        ],
    ),
    "S5": (
        {"first_feed_s": 4.2, "feed_s": [0.4] * 19 + [1.5], "feed_errors": []},
        [
            {"first_feed_s": 4.2, "feed_s": [0.4] * 18 + [1.5, 1.6], "feed_errors": []},
            {"first_feed_s": 12.0, "feed_s": [0.4] * 20, "feed_errors": []},
            {"first_feed_s": 4.0, "feed_s": [0.4] * 10, "feed_errors": []},
            {"first_feed_s": 4.0, "feed_s": [0.4] * 20, "feed_errors": [500]},
            {"first_feed_s": None, "feed_s": [0.4] * 20},
        ],
    ),
    "S6": (
        {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD, "feed": LH_GOOD}},
        [
            {"pages": {"landing": {**LH_GOOD, "seo": 66}, "sample_feed": LH_GOOD, "feed": LH_GOOD}},
            {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD, "feed": {**LH_GOOD, "performance": 89}}},
            {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD, "feed": {"error": "lighthouse exit 1"}}},
            {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD}},
            {
                "pages": {
                    "landing": LH_GOOD,
                    "sample_feed": LH_GOOD,
                    "feed": {**LH_GOOD, "accessibility": None},
                }
            },
            # the public sample feed must itself be indexable and score >= target
            {"pages": {"landing": LH_GOOD, "feed": LH_GOOD}},
            {"pages": {"landing": LH_GOOD, "sample_feed": {**LH_GOOD, "seo": 66}, "feed": LH_GOOD}},
            # private-feed SEO waiver covers only the deliberate noindex, nothing else
            {
                "pages": {
                    "landing": LH_GOOD,
                    "sample_feed": LH_GOOD,
                    "feed": {
                        **LH_GOOD,
                        "seo": 58,
                        "failing_seo_audits": ["is-crawlable", "meta-description"],
                    },
                }
            },
            {
                "pages": {
                    "landing": LH_GOOD,
                    "sample_feed": LH_GOOD,
                    "feed": {**LH_GOOD, "seo": 66, "failing_seo_audits": ["meta-description"]},
                }
            },
            {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD, "feed": {**LH_GOOD, "seo": 66}}},
        ],
    ),
    "S7": (
        {
            "desktop": _walk(),
            "mobile": _walk(),
            "qa": {"exists": True, "tables": 1, "rows": 3, "open_high_medium": []},
        },
        [
            {
                "desktop": _walk(errors=1),
                "mobile": _walk(),
                "qa": {"exists": True, "tables": 1, "open_high_medium": []},
            },
            {
                "desktop": _walk(),
                "mobile": _walk(ok=False),
                "qa": {"exists": True, "tables": 1, "open_high_medium": []},
            },
            {"desktop": _walk(), "mobile": _walk(), "qa": {"exists": False}},
            {
                "desktop": _walk(),
                "mobile": _walk(),
                "qa": {"exists": True, "tables": 0, "open_high_medium": []},
            },
            {
                "desktop": _walk(),
                "mobile": _walk(),
                "qa": {"exists": True, "tables": 1, "open_high_medium": ["Q1"]},
            },
            {"mobile": _walk(), "qa": {"exists": True, "tables": 1, "open_high_medium": []}},
        ],
    ),
    "S8": (
        {
            "pip_audit": {"vulns": []},
            "bandit": {"issues": [{"test_id": "B608", "severity": "MEDIUM"}]},
            "security_md": SEC_OK,
        },
        [
            {"pip_audit": {"vulns": []}, "bandit": {"issues": []}, "security_md": {"exists": False}},
            {
                "pip_audit": {"vulns": []},
                "bandit": {"issues": []},
                "security_md": {**SEC_OK, "open_high_medium": ["SEC-3"]},
            },
            {
                "pip_audit": {"vulns": []},
                "bandit": {"issues": [{"test_id": "B324", "severity": "HIGH"}]},
                "security_md": SEC_OK,
            },
            {
                "pip_audit": {"vulns": [{"id": "PYSEC-2099-1", "pkg": "x", "fix_versions": ["2.0"]}]},
                "bandit": {"issues": []},
                "security_md": SEC_OK,
            },
            {"pip_audit": {"error": "pip-audit: boom"}, "bandit": {"issues": []}, "security_md": SEC_OK},
        ],
    ),
    "S9": (
        {"checks": 288, "ok": 288, "missed_slots": 0, "covered_h": 24.0, "last_age_min": 3},
        [
            {"checks": 288, "ok": 280, "missed_slots": 0, "covered_h": 24.0, "last_age_min": 3},
            {"checks": 200, "ok": 200, "missed_slots": 88, "covered_h": 24.0, "last_age_min": 3},
            {"checks": 288, "ok": 288, "missed_slots": 0, "covered_h": 24.0, "last_age_min": 90},
            {"checks": 0, "ok": 0, "missed_slots": 0},
        ],
    ),
    "S10": (
        _s10(),
        [_s10(err_targets=6), _s10(fetched=False), _s10(stale=True), {"live_sources": [], "groups": {}}],
    ),
    "S11": (
        {"files": 3, "fields": 100, "correct": 95},
        [{"files": 3, "fields": 100, "correct": 89}, {"files": 0, "fields": 0, "correct": 0}],
    ),
    "S12": (_s12(), [_s12(c) for c in sc.S12_CHECKS] + [{"checks": {}}]),
    "S13": (_s13(), [_s13(identities=0), _s13(handshake=False), _s13(enabled=False)]),
}


def test_every_row_has_cases():
    assert set(CASES) == set(sc.ROWS) == {f"S{i}" for i in range(1, 14)}


@pytest.mark.parametrize("rid", sorted(CASES, key=sc.row_sort_key))
def test_known_good_passes(rid):
    ok, value = sc.ROWS[rid].judge(CASES[rid][0])
    assert ok is True, value
    assert isinstance(value, str) and value


@pytest.mark.parametrize(
    ("rid", "bad"),
    [(rid, bad) for rid in sorted(CASES, key=sc.row_sort_key) for bad in CASES[rid][1]],
)
def test_known_bad_fails(rid, bad):
    ok, value = sc.ROWS[rid].judge(bad)
    assert ok is False, (rid, bad, value)


@pytest.mark.parametrize("rid", sorted(CASES, key=sc.row_sort_key))
def test_measurement_error_fails(rid):
    """A row that could not be measured never passes, even when the rest of the dict looks good."""
    ok, value = sc.ROWS[rid].judge({**CASES[rid][0], "error": "timed out after 60 s"})
    assert ok is False and "timed out" in value
    assert sc.ROWS[rid].judge({})[0] is False


def test_judge_crash_is_a_fail():
    bad = {"evaluated": 35, "recall@10": "oops", "mrr": 0.8, "violations_top20": 0, "hard_negative_leaks": 0}
    row = sc.build_row("S2", bad, "t", "https://x")
    assert row["pass"] is False and "judge error" in row["value"]


# ------------------------------------------------------------------------------------------------ parsers


def test_s6_private_feed_noindex_waiver():
    """U6: a private feed whose only SEO failure is the deliberate noindex passes; the sample feed carries SEO."""
    ok, why = sc.judge_s6(
        {"pages": {"landing": LH_GOOD, "sample_feed": LH_GOOD,
                   "feed": {**LH_GOOD, "seo": 66, "failing_seo_audits": ["is-crawlable"]}}}
    )  # fmt: skip
    assert ok, why
    assert "waived" in why


def test_parse_findings_contract():
    md = (
        "# QA\n\nintro\n\n"
        + TABLE_HEAD
        + "| Q1 | High | Fixed | a | b |\n| Q2 | **Medium** | Open | c | d |\n"
        "| Q3 | Low | Open | e | f |\n| Q4 | Info | Accepted | g | h |\n\ntext\n\n"
        + TABLE_HEAD
        + "| Q5 | Critical | Open | x | y |\n"
    )
    p = sc.parse_findings(md)
    assert p["tables"] == 2 and len(p["rows"]) == 5
    assert sc.open_high_medium(p["rows"]) == ["Q2", "Q5"]  # Q5's unknown severity can't be proven closed
    assert p["bad_rows"] and "Q5" in p["bad_rows"][0]
    assert sc.parse_findings("# nothing\n| a | b |\n|---|---|\n| 1 | 2 |\n")["tables"] == 0


def test_findings_file(tmp_path):
    assert scm.findings_file(tmp_path / "missing.md") == {"exists": False}
    f = tmp_path / "SECURITY.md"
    f.write_text(
        TABLE_HEAD
        + "| S1 | Medium | Accepted | B608 SQL built from constants | x |\n| S2 | High | Open | y | z |\n"
    )
    d = scm.findings_file(f)
    assert d["open_high_medium"] == ["S2"] and "B608" in d["closed_text"]


def test_p95_nearest_rank():
    assert sc.p95([0.1] * 19 + [5.0]) == 0.1
    assert sc.p95([0.1] * 18 + [5.0, 5.0]) == 5.0
    assert sc.p95([]) is None


def test_pytest_summary_parse():
    m = scm.parse_pytest_summary("....\n3 failed, 609 passed, 2 skipped, 1 error in 51.2s\n")
    assert (m["passed"], m["failed"], m["skipped"], m["errors"]) == (609, 3, 2, 1)
    assert scm.parse_pytest_summary("ruff: Found 2 errors.\nmake: *** [lint] Error 1")["passed"] is None


def test_s1_previous_count(tmp_path):
    prev = tmp_path / "scorecard.json"
    prev.write_text(json.dumps([{"id": "S1", "data": {"passed": 650}}, {"id": "S2", "data": {}}]))
    assert sc.load_previous(prev)["S1"]["data"]["passed"] == 650
    assert sc.load_previous(tmp_path / "none.json") == {}


def test_png_size_and_landing_checks():
    ihdr = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1200).to_bytes(4, "big") + (630).to_bytes(4, "big")
    assert scm.png_size(ihdr + b"\x08\x06") == (1200, 630)
    assert scm.png_size(b"GIF89a" + b"\x00" * 30) is None
    html = (
        '<meta property="og:title" content="T"><meta property="og:description" content="D">'
        '<meta property="og:image" content="/static/og.png"><meta name="twitter:card" content="summary_large_image">'
        '<meta name="twitter:image" content="/static/og.png"><a href="/demo" data-demo>Try</a>'
    )
    og, demo = scm.landing_checks(html, "https://x.test")
    assert og["ok"] and demo["ok"]
    og, demo = scm.landing_checks(
        '<meta property="og:title" content="T"><a href="/demo">no attr</a>', "https://x.test"
    )
    assert not og["ok"] and "og:image" in og["missing"] and not demo["ok"]


def test_uptime_stats_counts_gaps():
    now = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)

    def line(minutes_ago, ok=True):
        ts = (now - timedelta(minutes=minutes_ago)).isoformat()
        return json.dumps({"ts": ts, "event": "check", "ok": ok, "public": {"ok": ok}})

    lines = [line(m) for m in range(5, 600, 5)] + ["not json", line(2000)]  # 2000 min ago: outside 24 h
    st = scm.uptime_stats(lines, now)
    assert st["checks"] == 119 and st["ok"] == 119 and st["missed_slots"] == 0 and st["covered_h"] < 24
    gap = [line(m) for m in range(5, 100, 5)] + [line(m) for m in range(200, 300, 5)]  # 100-min hole
    st = scm.uptime_stats(gap, now)
    assert st["missed_slots"] == 20
    assert sc.judge_s9(st)[0] is False
    st = scm.uptime_stats([line(m, ok=(m != 50)) for m in range(5, 300, 5)], now)
    assert st["ok"] == st["checks"] - 1 and sc.judge_s9(st)[0] is False  # 58/59 = 98.3 %


def test_last_completed_run_and_summaries():
    def e(t, msg, inv="A", own=True):
        key = "_SYSTEMD_INVOCATION_ID" if own else "INVOCATION_ID"
        return {key: inv, "__REALTIME_TIMESTAMP": str(int(t * 1e6)), "MESSAGE": msg}

    entries = [
        e(100, '{"source": "x", "targets": 5, "ok_targets": 5, "error_targets": 0}'),
        e(101, "Finished JobLens ingestion: feeds source group.", own=False),
        e(
            200, '{"source": "x", "targets": 9, "ok_targets": 1, "error_targets": 8}', inv="B"
        ),  # still running
    ]
    run = scm.last_completed_run(entries)
    assert run["invocation"] == "A" and run["result"] == "success"
    assert scm.group_summaries(run["lines"]) == {
        "x": {"source": "x", "targets": 5, "ok_targets": 5, "error_targets": 0}
    }
    assert scm.last_completed_run([e(1, "{}")]) is None


def _badge(**kw):
    b = {"source_id": "greenhouse", "title": "Data Analyst", "country_code": "DE", "city": "Berlin", "region": None,
         "workplace": "onsite", "req": None, "desc_len": 100, "desc_head": "a"}  # fmt: skip
    return {**b, **kw}


def test_false_merge_rule():
    assert scm.false_merge_reason(_badge(), _badge(source_id="arbeitnow", desc_head="b")) is None
    assert "requisition" in scm.false_merge_reason(_badge(req="1", desc_head="x"), _badge(req="2"))
    assert scm.false_merge_reason(_badge(req="1"), _badge(req="2")) is None  # rule 5: identical listing
    assert "countries" in scm.false_merge_reason(_badge(), _badge(country_code="AT"))
    assert "regions" in scm.false_merge_reason(_badge(region="Bavaria"), _badge(region="Hesse"))
    assert "cities" in scm.false_merge_reason(_badge(), _badge(city="Munich"))
    assert scm.false_merge_reason(_badge(workplace="remote"), _badge(city="Munich")) is None
    assert scm.false_merge_reason(_badge(city=None), _badge(city="Munich")) is None  # vaguer location: rule 3
    assert "non-Latin" in scm.false_merge_reason(_badge(title="Staff 梅田"), _badge(title="Staff 心斎橋"))
    assert "level" in scm.false_merge_reason(_badge(title="Senior Data Analyst"), _badge())
    assert scm.false_merge_reason(_badge(title="Data Analyst – Acme – Berlin | Arbeitnow"), _badge()) is None
    assert scm.judge_job([_badge(), None]) == (False, None)
    assert scm.judge_job([_badge(), _badge(), _badge(city="Köln")])[1].startswith("different cities")


def test_false_merge_rule_multi_country_remote_list_is_rule_3():
    # labelling rule 3: a remote listing whose multi-country list names the other's country is the same opening
    multi = _badge(
        country_code="DE", city=None, workplace="remote", location_raw="Germany, Ireland, Spain, Sweden, UK"
    )
    sweden = _badge(country_code="SE", city=None, workplace="remote", location_raw="Sweden (Remote)")
    assert scm.false_merge_reason(multi, sweden) is None
    assert scm.false_merge_reason(sweden, multi) is None
    assert (
        scm.false_merge_reason(multi, _badge(country_code="SE", city="Stockholm", location_raw="Stockholm"))
        is None
    )
    # still flagged: the list does not name the other's country, or neither side is remote
    assert "countries" in scm.false_merge_reason(multi, _badge(country_code="FR", city=None, workplace="remote",
                                                               location_raw="France (Remote)"))  # fmt: skip
    onsite = _badge(country_code="US", city="New York", location_raw="New York, US or London, UK")
    assert "countries" in scm.false_merge_reason(onsite, _badge(country_code="GB", city="London",
                                                                location_raw="London, UK"))  # fmt: skip
    assert "countries" in scm.false_merge_reason(_badge(location_raw="Berlin, Germany"),
                                                 _badge(country_code="AT", city="Vienna", location_raw="Vienna"))  # fmt: skip


def test_badge_info_reads_snapshot_and_req():
    raw = json.dumps({"_badge": {"title": "X", "location_raw": None}, "requisition_id": " R-1 "})
    info = scm.badge_info("greenhouse", raw)
    assert info["req"] == "r-1" and info["source_id"] == "greenhouse"
    assert scm.badge_info("greenhouse", json.dumps({"requisition_id": "1"})) is None
    assert scm.badge_info("greenhouse", "{bad") is None


def test_score_alert_fields():
    exp = {
        "platform": "cutshort",
        "jobs": [
            {k: f"{k}1" for k in scm.ALERT_KEYS} | {"external_id": "a"},
            {k: f"{k}2" for k in scm.ALERT_KEYS} | {"external_id": "b"},
        ],
    }
    perfect = [dict(j) for j in exp["jobs"]]
    assert scm.score_alert(exp, "cutshort", perfect) == (17, 17)
    one_wrong = [dict(perfect[0], title="nope"), perfect[1]]
    assert scm.score_alert(exp, "cutshort", one_wrong) == (16, 17)
    missing = [perfect[0]]
    assert scm.score_alert(exp, "linkedin", missing) == (8, 17)
    extra = [*perfect, dict(perfect[0], external_id="c")]
    assert scm.score_alert(exp, "cutshort", extra) == (17, 25)


def test_fictional_resume_is_labelled():
    name, data = scm.fictional_resume()
    assert name.endswith(".txt") and b"FICTIONAL PERSONA" in data[:200]


def test_parse_rows():
    assert sc.parse_rows("s12, S1,S1") == ["S1", "S12"]
    assert sc.parse_rows(None) == [f"S{i}" for i in range(1, 14)]
    with pytest.raises(SystemExit):
        sc.parse_rows("S99")


def test_render_md_and_merge(tmp_path, monkeypatch):
    """--rows keeps the other rows' previous values and measured_at."""
    monkeypatch.setattr(sc, "JSON_OUT", tmp_path / "scorecard.json")
    monkeypatch.setattr(sc, "MD_OUT", tmp_path / "SCORECARD.md")
    monkeypatch.setattr(sc, "HISTORY", tmp_path / "history.jsonl")
    monkeypatch.setattr(sc, "git_head", lambda: "abc123")
    old = sc.build_row("S9", CASES["S9"][0], "2026-10-29T00:00:00Z", "https://x")
    (tmp_path / "scorecard.json").write_text(json.dumps([old]))
    monkeypatch.setattr(sc, "measure_in_child", lambda rid, base, log_dir: CASES[rid][1][0])
    rows = sc.run(["S11"], "https://x")
    by = {r["id"]: r for r in rows}
    assert by["S9"]["measured_at"] == "2026-10-29T00:00:00Z" and by["S9"]["pass"] is True
    assert by["S11"]["pass"] is False
    md = (tmp_path / "SCORECARD.md").read_text()
    assert "abc123" in md and "| S11 |" in md and "**FAIL**" in md
    hist = [json.loads(x) for x in (tmp_path / "history.jsonl").read_text().splitlines()]
    assert hist[-1]["measured"] == ["S11"] and hist[-1]["pass"] == 1 and hist[-1]["total"] == 2
    keys = {"id", "metric", "value", "target", "pass", "command", "details", "measured_at"}
    assert keys <= set(by["S11"])


def test_linkedin_handshake_judges_the_first_hop():
    from scorecard_measure import linkedin_hop_ok

    ok = "https://www.linkedin.com/uas/login?session_redirect=%2Foauth%2Fv2%2Flogin-success%3Fapp_id%3D264213285%26x"
    assert linkedin_hop_ok(303, ok)
    assert not linkedin_hop_ok(
        200, ""
    )  # unknown client_id / redirect_uri not registered: error page, no redirect
    assert not linkedin_hop_ok(
        303, "https://www.linkedin.com/uas/login?session_redirect=%2Ffeed"
    )  # no app_id
    assert not linkedin_hop_ok(302, "https://evil.example/uas/login?app_id=1")


def test_s9_reads_uptime_from_the_production_host(monkeypatch):
    """Since the AWS cutover S9 judges the EC2 uptime log over ssh, never the frozen Oracle copy."""
    import subprocess as sp

    now = datetime.now(UTC)
    lines = "\n".join(
        json.dumps({"ts": (now - timedelta(minutes=m)).isoformat(), "event": "check", "public": {"ok": True}})
        for m in range(5, 60, 5)
    )
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return sp.CompletedProcess(cmd, 0, stdout=lines, stderr="")

    monkeypatch.setattr(scm, "PROD_SSH", "prod-alias")
    monkeypatch.setattr(scm.subprocess, "run", fake_run)
    st = scm.measure_s9("https://x", {})
    assert calls and calls[0][0] == "ssh" and "prod-alias" in calls[0]
    assert "/srv/joblens/shared/logs/uptime.jsonl" in calls[0][-1]
    assert st["host"] == "prod-alias" and st["checks"] == 11 and st["ok"] == 11


def test_s9_reports_an_unreachable_production_host(monkeypatch):
    import subprocess as sp

    monkeypatch.setattr(scm, "PROD_SSH", "prod-alias")
    monkeypatch.setattr(
        scm.subprocess, "run", lambda cmd, **kw: sp.CompletedProcess(cmd, 255, "", "timed out")
    )
    assert "cannot read uptime.jsonl" in scm.measure_s9("https://x", {})["error"]
