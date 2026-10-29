import httpx

from joblens.db import connect, migrate
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import canonical_url, clean_text, normalize, parse_salary, seniority
from joblens.ingest.run import run_source
from joblens.ingest.store import upsert_jobs

GH = {
    "jobs": [
        {
            "id": 1,
            "title": "Senior Backend Engineer",
            "company_name": "Fictional Labs",
            "location": {"name": "Berlin, Germany"},
            "content": "&lt;p&gt;Build APIs in Python.&lt;/p&gt;",
            "absolute_url": "https://boards.greenhouse.io/fictional/jobs/1?gh_src=x",
            "first_published": "2026-10-20T10:00:00-04:00",
        },
        {
            "id": 2,
            "title": "Product Designer",
            "company_name": "Fictional Labs",
            "location": {"name": "Remote - US"},
            "content": "<p>Design things.</p>",
            "absolute_url": "https://boards.greenhouse.io/fictional/jobs/2",
            "updated_at": "2026-10-25T00:00:00Z",
        },
    ]
}


def gh_transport(payload):
    def handler(request: httpx.Request):
        if "/boards/fictional/" in request.url.path:
            return httpx.Response(200, json=payload)
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def test_greenhouse_ingest_and_close(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    client = PoliteClient(min_interval=0, transport=gh_transport(GH), sleep=lambda s: None)
    out = run_source(conn, "greenhouse", targets=["fictional", "missing"], client=client)
    assert out["new"] == 2 and out["ok_targets"] == 1 and out["error_targets"] == 1
    row = conn.execute("SELECT * FROM jobs WHERE title = 'Senior Backend Engineer'").fetchone()
    assert row["country_code"] == "DE" and row["city"] == "Berlin"
    assert row["posted_at"] == "2026-10-20T14:00:00Z"
    assert row["description_text"] == "Build APIs in Python."
    assert row["canonical_url"] == "https://boards.greenhouse.io/fictional/jobs/1"
    remote = conn.execute(
        "SELECT workplace, country_code FROM jobs WHERE title = 'Product Designer'"
    ).fetchone()
    assert remote["workplace"] == "remote" and remote["country_code"] == "US"
    # Job 2 disappears from the board -> closed.
    smaller = {"jobs": GH["jobs"][:1]}
    client2 = PoliteClient(min_interval=0, transport=gh_transport(smaller), sleep=lambda s: None)
    out2 = run_source(conn, "greenhouse", targets=["fictional"], client=client2)
    assert out2["closed"] == 1 and out2["new"] == 0
    assert conn.execute("SELECT closed_at FROM jobs WHERE title = 'Product Designer'").fetchone()[0]


def test_cross_source_merge_keeps_badges(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('a', 'ats'), ('b', 'aggregator')")
    a = RawJob(
        "a", "x:1", "Data Analyst", "Acme Inc.", "Pune, India", "short", source_url="https://a.example/1"
    )
    b = RawJob(
        "b", "99", "Data Analyst", "ACME", "Pune, Maharashtra, India", "a much longer description text"
    )
    stats = upsert_jobs(conn, [normalize(a)])
    stats2 = upsert_jobs(conn, [normalize(b)])
    assert stats.new == 1 and stats2.merged == 1
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM job_sources").fetchone()[0] == 2
    assert conn.execute("SELECT description_text FROM jobs").fetchone()[0] == "a much longer description text"


def test_blocked_source_pauses(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(lambda r: httpx.Response(429)), sleep=lambda s: None
    )
    out = run_source(conn, "greenhouse", targets=["fictional"], client=client)
    assert out["blocked"] is True
    assert conn.execute("SELECT paused_until FROM sources WHERE id = 'greenhouse'").fetchone()[0]
    again = run_source(conn, "greenhouse", targets=["fictional"], client=client)
    assert again.get("skipped") == "paused"


def test_retry_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, json={"ok": 1})

    client = PoliteClient(min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None)
    assert client.get_json("https://x.example/a") == {"ok": 1}
    assert calls["n"] == 3


def test_helpers():
    assert clean_text("<p>a</p><p>b &amp; c</p>") == "a\n\nb & c"
    assert canonical_url("http://www.Jobs.example/a/?utm_source=x&id=3") == "https://jobs.example/a?id=3"
    assert parse_salary("$120,000 - $150,000 a year") == (120000.0, 150000.0, "USD", "year")
    assert parse_salary("€60k–80k") == (60000.0, 80000.0, "EUR", "year")
    assert parse_salary("10 - 20 years") == (None, None, None, None)
    assert seniority("Senior Software Engineer") == "senior"
    assert seniority("Head of Product") == "executive"
    assert seniority("Software Engineer Intern") == "intern"
    assert seniority("Accountant") == "mid"


def test_remote_jobs_in_different_countries_stay_separate(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('a', 'ats')")
    desc_us = "Fictional posting. " + " ".join(f"usword{i}" for i in range(60))
    desc_de = "Fiktive Stelle. " + " ".join(f"deword{i}" for i in range(60))
    us = RawJob("a", "acme:1", "Account Executive", "Acme", "Remote - United States", desc_us)
    de = RawJob("a", "acme:2", "Account Executive", "Acme", "Remote - Germany", desc_de)
    s = upsert_jobs(conn, [normalize(us), normalize(de)])
    assert s.new == 2
    assert conn.execute("SELECT count(DISTINCT fingerprint) FROM jobs").fetchone()[0] == 2


def test_mark_gone_prefix_is_literal(tmp_path):
    from joblens.ingest.store import mark_gone

    conn = connect(tmp_path / "j.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('w', 'ats')")
    a = RawJob("w", "ab_c:1", "Nurse", "Fictional Health", "Austin, TX", "x")
    b = RawJob("w", "abXc:2", "Teacher", "Fictional School", "Austin, TX", "y")
    upsert_jobs(conn, [normalize(a), normalize(b)])
    # A complete fetch of board 'ab_c' that saw nothing must not touch board 'abXc'.
    assert mark_gone(conn, "w", set(), "ab_c", "2026-10-29T00:00:00Z") == 1
    assert conn.execute("SELECT closed_at FROM jobs WHERE title = 'Teacher'").fetchone()[0] is None


def test_per_host_block_skips_target_then_pauses(tmp_path, monkeypatch):
    from joblens.ingest import run as runmod
    from joblens.ingest.http import SourceBlocked
    from joblens.ingest.models import FetchResult

    class Fake:
        source_id = "fakeph"
        kind = "ats"
        rate_limit_per_min = None
        daily_cap = None
        per_host_block = True

        def targets(self):
            return ["ok1", "bad1", "ok2", "bad2", "bad3", "ok3"]

        def fetch(self, client, target):
            if target.startswith("bad"):
                raise SourceBlocked(f"{target}.example", 429)
            return FetchResult(
                jobs=[
                    RawJob("fakeph", f"{target}:1", f"Chef {target}", "Fictional Diner", "Lyon, France", "x")
                ]
            )

    monkeypatch.setattr(runmod, "get_connector", lambda sid: Fake())
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    one = runmod.run_source(
        conn, "fakeph", targets=["ok1", "bad1", "ok2"], client=PoliteClient(min_interval=0)
    )
    assert one["blocked"] is False and one["new"] == 2 and one["error_targets"] == 1
    many = runmod.run_source(conn, "fakeph", client=PoliteClient(min_interval=0))
    assert many["blocked"] is True
    assert conn.execute("SELECT paused_until FROM sources WHERE id = 'fakeph'").fetchone()[0]
