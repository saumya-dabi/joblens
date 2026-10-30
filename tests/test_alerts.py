"""P6 job-alert parsers + POST /api/alerts/import.

Every fixture in tests/fixtures/alerts/ is synthetic and fictional (X-Fixture: fictional); each .eml has a .json
expectation. The `holdout_*` fixtures were written after the parser was tuned (docs/user-sync.md).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.alerts.parse import (
    AlertParse,
    job_ref,
    looks_like_location,
    parse_alert_email,
    platform_for_host,
    unwrap_url,
)
from joblens.config import Settings
from joblens.main import create_app
from joblens.profile.store import new_guest_session

FIX = Path(__file__).parent / "fixtures" / "alerts"
# holdout_p9_* is the scorecard S11 hold-out: measured (tests/test_alerts_p9.py, scripts/scorecard.py), never
# asserted field by field here, so it stays a measurement (evals/alerts/HOLDOUT_P9.md).
EXPECTATIONS = sorted(p for p in FIX.glob("*.json") if not p.name.startswith("holdout_p9_"))
FIELDS = ("title", "company", "location", "url")
SENDERS = {
    "linkedin",
    "naukri",
    "indeed",
    "glassdoor",
    "wellfound",
    "instahyre",
    "foundit",
    "iimjobs",
    "cutshort",
}


def _got(job) -> dict:
    return {
        "external_id": job.external_id,
        "title": job.title,
        "company": job.company_name,
        "location": job.location_raw,
        "url": job.apply_url,
        "salary": job.salary_raw,
        "posted_text": job.extra.get("posted_text"),
        "posted_at": job.posted_at,
    }


def test_fixture_set_covers_every_sender():
    platforms = defaultdict(int)
    for e in EXPECTATIONS:
        assert e.with_suffix(".eml").exists()
        assert b"X-Fixture: fictional" in e.with_suffix(".eml").read_bytes()
        platforms[json.loads(e.read_text())["platform"]] += 1
    assert set(platforms) >= SENDERS
    assert platforms["linkedin"] >= 2 and platforms["naukri"] >= 2
    assert platforms[None] >= 1  # non-alert emails


@pytest.mark.parametrize("path", EXPECTATIONS, ids=lambda p: p.stem)
def test_fixture_matches_expectation(path):
    exp = json.loads(path.read_text())
    got = parse_alert_email(path.with_suffix(".eml").read_bytes())
    assert isinstance(got, AlertParse)
    assert got.platform == exp["platform"]
    assert [_got(j) for j in got.jobs] == exp["jobs"]


def test_field_accuracy_report(capsys):
    """Per-sender field accuracy over every fixture (printed with -s; asserted at 100% on the committed set)."""
    stats: dict[str, dict[str, list[int]]] = defaultdict(lambda: {f: [0, 0] for f in FIELDS})
    for path in EXPECTATIONS:
        exp = json.loads(path.read_text())
        if not exp["platform"]:
            continue
        got = {j.external_id: _got(j) for j in parse_alert_email(path.with_suffix(".eml").read_bytes()).jobs}
        for x in exp["jobs"]:
            g = got.get(x["external_id"], {})
            for f in FIELDS:
                stats[exp["platform"]][f][0] += int(g.get(f) == x[f])
                stats[exp["platform"]][f][1] += 1
    lines = ["sender      " + "  ".join(f"{f:>9}" for f in FIELDS)]
    total = [0, 0]
    for plat in sorted(stats):
        cells = []
        for f in FIELDS:
            ok, n = stats[plat][f]
            total[0] += ok
            total[1] += n
            cells.append(f"{ok:>4}/{n:<4}")
        lines.append(f"{plat:<11} " + "  ".join(f"{c:>9}" for c in cells))
    print("\n".join(lines))
    assert total[0] == total[1], "\n".join(lines)


def test_parse_is_deterministic_and_accepts_str_and_bytes():
    raw = (FIX / "naukri_jobalert.eml").read_bytes()
    a, b = parse_alert_email(raw), parse_alert_email(raw.decode("ascii"))
    assert [_got(j) for j in a.jobs] == [_got(j) for j in b.jobs]


def test_never_returns_navigation_links():
    bad = ("unsubscribe", "search", "settings", "alerts", "recommendedjobs", "help", "opportunities", "srp")
    for path in FIX.glob("*.eml"):
        if path.name.startswith("holdout_p9_"):
            continue  # checked per path segment in tests/test_alerts_p9.py (a hold-out job slug contains "search")
        for job in parse_alert_email(path.read_bytes()).jobs:
            assert not any(w in job.apply_url.lower() for w in bad), (path.name, job.apply_url)
            assert "utm_" not in job.apply_url and "trackingId" not in job.apply_url


def test_pasted_html_and_text_without_headers():
    html = (
        "<p>Fwd: alert</p><table><tr><td><a href='https://www.naukri.com/job-listings-"
        "devops-engineer-fictional-infra-noida-3-to-5-years-111122223333?src=jobalert'>DevOps Engineer</a></td></tr>"
        "<tr><td>Fictional Infra Pvt Ltd</td></tr><tr><td>3-5 Yrs</td></tr><tr><td>Noida</td></tr></table>"
    )
    r = parse_alert_email(html)
    assert r.platform == "naukri"
    assert [(j.title, j.company_name, j.location_raw) for j in r.jobs] == [
        ("DevOps Engineer", "Fictional Infra Pvt Ltd", "Noida")
    ]
    text = "Platform Engineer\nFictional Clouds\nBengaluru, Karnataka, India\nView job: https://www.linkedin.com/jobs/view/4099990001/?refId=1\n"
    r = parse_alert_email(text)
    assert r.platform == "linkedin" and r.jobs[0].external_id == "linkedin:4099990001"
    assert r.jobs[0].company_name == "Fictional Clouds"


def test_missing_fields_and_garbage():
    # a card with only a title link: kept, with an empty company and no location
    r = parse_alert_email(
        '<a href="https://www.instahyre.com/job-999001-ml-engineer-at-fict-pune/">ML Engineer</a>'
    )
    assert r.platform == "instahyre" and r.jobs[0].title == "ML Engineer" and r.jobs[0].company_name == ""
    assert r.jobs[0].location_raw is None
    for junk in (
        b"",
        "",
        "hello",
        b"\x00\xff\xfe garbage",
        "<html><body><a href='javascript:x'>x</a>",
        "From: a\n\n",
    ):
        assert parse_alert_email(junk) == AlertParse(platform=None, jobs=[])
    # only "Apply" button links: no title anywhere -> no job
    r = parse_alert_email('<a href="https://www.linkedin.com/jobs/view/4000000001/">Apply now</a>')
    assert r.jobs == []


def test_url_helpers():
    wrapped = "https://click.example.invalid/c?u=https%253A%252F%252Fwww.linkedin.com%252Fjobs%252Fview%252F4011111111%252F"
    assert unwrap_url(wrapped) == "https://www.linkedin.com/jobs/view/4011111111/"
    assert job_ref("https://www.linkedin.com/jobs/search?currentJobId=4011111112&keywords=x") == (
        "linkedin",
        "4011111112",
        "https://www.linkedin.com/jobs/view/4011111112/",
    )
    assert job_ref("https://www.linkedin.com/comm/jobs/search?keywords=x") is None
    assert job_ref("https://www.linkedin.com/company/fictional") is None
    assert job_ref("https://uk.indeed.com/viewjob?jk=0123456789abcdef&from=ja")[2] == (
        "https://uk.indeed.com/viewjob?jk=0123456789abcdef"
    )
    assert job_ref("https://www.hirist.tech/j/fictional-co-sde-2-3-6-yrs-1555555.html?ref=m")[:2] == (
        "hirist",
        "1555555",
    )
    assert job_ref("ftp://www.naukri.com/job-listings-x-123456789012") is None
    assert platform_for_host("hi.wellfound.com") == "wellfound"
    assert platform_for_host("evil-linkedin.com.example") is None
    assert looks_like_location("Remote (India)") and looks_like_location("Pune")
    assert not looks_like_location("AI copilots for fictional logistics teams")


# --- API ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app",
        JOBLENS_DB_PATH=tmp_path / "alerts.db",
        JOBLENS_LLM_ENABLED=False,
    )
    app = create_app(settings)
    with TestClient(app, base_url="https://testserver") as client:
        token, sid = new_guest_session(app.state.db)
        yield client, app, token, sid


def test_import_requires_session(api):
    client, *_ = api
    r = client.post("/api/alerts/import", json={"raw": "x"})
    assert r.status_code == 401 and r.json()["error"] == "no_session"


def test_import_file_then_reimport_is_idempotent(api):
    client, app, token, sid = api
    client.cookies.set("jl_sid", token)
    data = (FIX / "linkedin_cards.eml").read_bytes()
    r = client.post("/api/alerts/import", files={"file": ("alert.eml", data, "message/rfc822")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["platform"] == "linkedin" and body["seen"] == 4 and body["added"] == 4
    assert body["jobs"][0] == {
        "job_id": body["jobs"][0]["job_id"],
        "title": "Senior Product Manager",
        "company": "Fictionix Labs",
        "location": "Mumbai, Maharashtra, India (Hybrid)",
        "url": "https://www.linkedin.com/jobs/view/4012345678/",
        "public": False,
    }
    db = app.state.db
    links = db.execute("SELECT via, platform, external_ref, session_id FROM user_jobs ORDER BY id").fetchall()
    assert [tuple(x) for x in links][0] == ("gmail", "linkedin", "4012345678", sid)
    run = db.execute("SELECT via, platform, status, items_seen, items_new FROM sync_runs").fetchall()
    assert [tuple(x) for x in run] == [("gmail", "linkedin", "ok", 4, 4)]
    # private rows, owned by the guest session, invisible to public filters
    rows = db.execute("SELECT owner_user_id, owner_session_id FROM jobs").fetchall()
    assert {tuple(x) for x in rows} == {(0, sid)}
    # nothing of the email body beyond the job fields: the preheader / footer text is not stored anywhere
    dump = json.dumps([list(r) for r in db.execute("SELECT * FROM jobs").fetchall()])
    assert "Preheader" not in dump and "intended for Sam" not in dump
    r2 = client.post("/api/alerts/import", json={"raw": data.decode("ascii")})
    assert r2.status_code == 200 and r2.json()["added"] == 0 and r2.json()["seen"] == 4
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 4


def test_import_links_open_public_job(api):
    client, app, token, _ = api
    from joblens.ingest.models import RawJob
    from joblens.ingest.normalize import normalize
    from joblens.ingest.store import ensure_source, upsert_jobs

    db = app.state.db
    ensure_source(db, "linkedin_guest", "board")
    pub = RawJob(
        source_id="linkedin_guest",
        external_id="4012345679",
        title="Product Manager, Payments",
        company_name="Quillnet Fintech",
        location_raw="Bengaluru, Karnataka, India",
        apply_url="https://www.linkedin.com/jobs/view/4012345679",
    )
    upsert_jobs(db, [normalize(pub)])
    client.cookies.set("jl_sid", token)
    r = client.post(
        "/api/alerts/import", files={"file": ("a.eml", (FIX / "linkedin_cards.eml").read_bytes())}
    )
    jobs = {j["title"]: j for j in r.json()["jobs"]}
    assert jobs["Product Manager, Payments"]["public"] is True


def test_import_rejects_non_alerts_and_bad_input(api):
    client, _, token, _ = api
    client.cookies.set("jl_sid", token)
    for name in ("non_alert_newsletter.eml", "non_alert_linkedin_notification.eml"):
        r = client.post("/api/alerts/import", files={"file": (name, (FIX / name).read_bytes())})
        assert r.status_code == 422 and r.json()["error"] == "unrecognized_alert"
    assert client.post("/api/alerts/import", json={"nope": 1}).status_code == 400
    assert (
        client.post("/api/alerts/import", content=b"x", headers={"content-type": "text/plain"}).status_code
        == 415
    )
    r = client.post("/api/alerts/import", files={"file": ("a.pdf", b"%PDF-1.4")})
    assert r.status_code == 415
    big = b"x" * (2 * 1024 * 1024 + 10)
    assert client.post("/api/alerts/import", files={"file": ("a.eml", big)}).status_code == 413
