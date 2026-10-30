"""P9 alert-parser fixtures (scorecard row S11): the DEV set is asserted, the hold-out set is only measured.

FICTIONAL: every dev_p9_* / holdout_p9_* email is synthetic (X-Fixture: fictional); generator and protocol in
evals/alerts/ (make_p9_fixtures.py, HOLDOUT_P9.md). Parser changes may only be driven by dev_p9_* failures; the
hold-out labels are frozen (their sha256 is checked here) and their accuracy is reported, not asserted per field.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

from joblens.alerts.parse import parse_alert_email, unwrap_url

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "alerts"
DEV = sorted(FIX.glob("dev_p9_*.json"))
HOLDOUT = sorted(FIX.glob("holdout_p9_*.json"))
NAV_SEGMENTS = {
    "unsubscribe",
    "search",
    "settings",
    "alerts",
    "recommendedjobs",
    "help",
    "opportunities",
    "srp",
}

sys.path.insert(0, str(ROOT / "scripts"))
from scorecard_measure import alert_job_dict, score_alert  # noqa: E402


def _parse(json_path: Path):
    return parse_alert_email(json_path.with_suffix(".eml").read_bytes())


def test_p9_sets_exist_and_are_fictional():
    assert len(DEV) >= 6 and len(HOLDOUT) >= 10
    for p in DEV + HOLDOUT:
        eml = p.with_suffix(".eml").read_bytes()
        assert b"X-Fixture: fictional" in eml, p.name
        exp = json.loads(p.read_text(encoding="utf-8"))
        assert "FICTIONAL" in exp["_comment"]
    platforms = {json.loads(p.read_text(encoding="utf-8"))["platform"] for p in HOLDOUT}
    assert None in platforms and len(platforms - {None}) >= 8  # a non-alert, plus most supported senders


def test_holdout_labels_are_frozen():
    """The hold-out .json files must be byte-identical to the first run (evals/alerts/HOLDOUT_P9.md)."""
    lines = (ROOT / "evals" / "alerts" / "holdout_p9_labels.sha256").read_text().split("\n")
    recorded = {ln.split()[1]: ln.split()[0] for ln in lines if ln.strip()}
    assert set(recorded) == {str(p.relative_to(ROOT)) for p in HOLDOUT}
    for rel, digest in recorded.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel


@pytest.mark.parametrize("path", DEV, ids=lambda p: p.stem)
def test_dev_fixture_matches_expectation(path):
    exp = json.loads(path.read_text(encoding="utf-8"))
    got = _parse(path)
    assert got.platform == exp["platform"]
    assert [alert_job_dict(j) for j in got.jobs] == exp["jobs"]


def test_holdout_accuracy_is_measured(capsys):
    """Measurement only: prints the S11 number (same scoring as scripts/scorecard.py); asserts nothing per field."""
    cor = tot = 0
    rows = []
    for p in HOLDOUT:
        exp = json.loads(p.read_text(encoding="utf-8"))
        got = _parse(p)
        c, t = score_alert(exp, got.platform, [alert_job_dict(j) for j in got.jobs])
        cor, tot = cor + c, tot + t
        rows.append(f"{p.stem:<44} {c:>3}/{t}")
    with capsys.disabled():
        print("\n" + "\n".join(rows) + f"\nhold-out P9: {cor}/{tot} = {cor / tot:.1%}")
    assert tot > 0 and 0 <= cor <= tot


@pytest.mark.parametrize("path", DEV + HOLDOUT, ids=lambda p: p.stem)
def test_p9_jobs_are_clean_job_urls(path):
    """No navigation page (as a path segment, not a slug substring) and no tracking parameters in any job URL."""
    for job in _parse(path).jobs:
        url = job.apply_url or ""
        segs = {s.lower() for s in urlparse(url).path.split("/") if s}
        assert not (segs & NAV_SEGMENTS), url
        assert "utm_" not in url and "trackingId" not in url
        assert "safelinks" not in url and "urldefense" not in url


# ---- unit tests for the DEV-driven changes ------------------------------------------------------------------


def test_unwrap_proofpoint_urldefense_v3_and_v2():
    v3 = "https://urldefense.com/v3/__https://wellfound.com/jobs/123456-x?utm_source=a__;!!Tenant!abc$"
    assert unwrap_url(v3) == "https://wellfound.com/jobs/123456-x?utm_source=a"
    v2 = "https://urldefense.proofpoint.com/v2/url?u=https-3A__www.naukri.com_job-2Dlistings-2Dx-2D123456789012&d=D&e="
    assert unwrap_url(v2) == "https://www.naukri.com/job-listings-x-123456789012"


def test_quoted_reply_text_markers_are_dropped():
    text = (
        "Look at this\n\nOn Mon, someone wrote:\n> > Platform Engineer\n> > Fictional Clouds\n"
        "> > Pune, Maharashtra, India\n> > View job: https://www.linkedin.com/jobs/view/4099990002/?refId=1\n"
    )
    r = parse_alert_email(text)
    assert r.platform == "linkedin"
    j = r.jobs[0]
    assert (j.title, j.company_name, j.location_raw) == (
        "Platform Engineer",
        "Fictional Clouds",
        "Pune, Maharashtra, India",
    )


def test_rated_line_is_the_company_and_employer_activity_is_not_posted():
    html = (
        "<table><tr><td>Fictional Rated Co 4.1 ★</td></tr><tr><td><a href='https://in.indeed.com/viewjob?"
        "jk=0123456789abcdef'>Support Engineer</a></td></tr><tr><td>Chennai, Tamil Nadu</td></tr>"
        "<tr><td>Active 3 days ago</td></tr></table>"
    )
    j = parse_alert_email(html).jobs[0]
    assert (j.title, j.company_name, j.location_raw) == (
        "Support Engineer",
        "Fictional Rated Co",
        "Chennai, Tamil Nadu",
    )
    assert j.extra.get("posted_text") is None and j.posted_at is None
