import httpx

from joblens.db import connect, migrate
from joblens.ingest import budget
from joblens.ingest.fanout import fanout
from joblens.ingest.http import PoliteClient
from joblens.ingest.sources.linkedin_guest import parse_cards

CARD = """<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4012345678">
<h3 class="base-search-card__title">  Product Manager  </h3>
<h4 class="base-search-card__subtitle"><a>Fictional Fintech</a></h4>
<span class="job-search-card__location">Bengaluru, Karnataka, India</span>
<time class="job-search-card__listdate" datetime="2026-10-27">2 days ago</time></div></li>"""


def li_transport(status=200, body=CARD, calls=None):
    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        assert "linkedin.com" in request.url.host
        return httpx.Response(status, text=body)

    return httpx.MockTransport(handler)


def test_parse_cards():
    cards = parse_cards(CARD)
    assert cards == [
        {
            "id": "4012345678",
            "title": "Product Manager",
            "company": "Fictional Fintech",
            "location": "Bengaluru, Karnataka, India",
            "posted": "2026-10-27",
            "benefits": "",
        }
    ]


def test_fanout_caches_and_charges_budget(tmp_path):
    conn = connect(tmp_path / "f.db")
    migrate(conn)
    calls = []
    client = PoliteClient(min_interval=0, transport=li_transport(calls=calls), sleep=lambda s: None)
    rep = fanout(conn, [("product manager", "India")], sources=("linkedin_guest",), client=client)
    assert rep["linkedin_guest"]["jobs"] == 1 and rep["linkedin_guest"]["requests"] == 1
    job = conn.execute("SELECT title, country_code, apply_url FROM jobs").fetchone()
    assert tuple(job) == ("Product Manager", "IN", "https://www.linkedin.com/jobs/view/4012345678")
    again = fanout(conn, [("Product  Manager", "india")], sources=("linkedin_guest",), client=client)
    assert again["linkedin_guest"]["cached"] == 1 and again["linkedin_guest"]["requests"] == 0
    assert len(calls) == 1
    assert budget.used(conn, "linkedin_guest") == 1


def test_fanout_respects_daily_cap(tmp_path):
    conn = connect(tmp_path / "f.db")
    migrate(conn)
    assert budget.take(conn, "linkedin_guest", 400, n=400)
    assert not budget.take(conn, "linkedin_guest", 400)
    calls = []
    client = PoliteClient(min_interval=0, transport=li_transport(calls=calls), sleep=lambda s: None)
    rep = fanout(conn, [("nurse", "London")], sources=("linkedin_guest",), client=client)
    assert rep["linkedin_guest"]["skipped"] == "daily cap" and calls == []


def test_fanout_pauses_on_999(tmp_path):
    conn = connect(tmp_path / "f.db")
    migrate(conn)
    client = PoliteClient(min_interval=0, transport=li_transport(status=999), sleep=lambda s: None)
    rep = fanout(conn, [("chef", "Paris"), ("cook", "Paris")], sources=("linkedin_guest",), client=client)
    assert rep["linkedin_guest"]["skipped"] == "blocked" and rep["linkedin_guest"]["requests"] == 1
    assert conn.execute("SELECT paused_until FROM sources WHERE id = 'linkedin_guest'").fetchone()[0]
    rep2 = fanout(conn, [("baker", "Paris")], sources=("linkedin_guest",), client=client)
    assert rep2["linkedin_guest"]["skipped"] == "paused"


def test_kill_switch(tmp_path, monkeypatch):
    from joblens.config import get_settings

    monkeypatch.setenv("SOURCE_LINKEDIN_GUEST", "0")
    get_settings.cache_clear()
    try:
        conn = connect(tmp_path / "f.db")
        migrate(conn)
        rep = fanout(
            conn, [("x", "y")], sources=("linkedin_guest",), client=PoliteClient(transport=li_transport())
        )
        assert rep["linkedin_guest"]["skipped"] == "disabled"
    finally:
        get_settings.cache_clear()
