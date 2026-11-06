"""P6 feed merge: jobs a user brought in (alerts, extension, pasted links) appear in THEIR feed only, scored by Stage 2,
with a `yours` field and a visible badge; they respect the on-screen filters; private jobs 404 for everyone else;
GET /api/my-jobs. Fictional data only (the synthetic index from test_match_retrieve)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.profile import store
from joblens.userjobs.store import Owner, add_user_job
from tests.test_match_retrieve import FakeEmbedder, iso, make_db
from tests.test_web_pages import PREFS, PROFILE

HX = {"HX-Request": "true"}


def _raw(n: int, **kw) -> RawJob:
    base = dict(
        source_id="x",
        external_id=f"fictional-paste-{n}",
        title="Backend Engineer, Payments Platform",
        company_name=f"Fictional Pasted Co {n}",
        location_raw="Austin, TX, USA",
        apply_url=f"https://careers.example.org/fictional/{n}",
        description_html="<p>FICTIONAL. Build Python services on PostgreSQL and Kafka.</p>",
        posted_at=iso(1),
        workplace_raw="on-site",
    )
    base.update(kw)
    return RawJob(**base)


@pytest.fixture
def two_guests(tmp_path, monkeypatch):
    db = tmp_path / "uj.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        conn = client.app.state.db
        guests = []
        for sha in ("a" * 64, "b" * 64):
            token, sid = store.new_guest_session(conn)
            pid = store.insert_profile(conn, sid, sha, PROFILE, PREFS, "disabled")
            guests.append({"token": token, "sid": sid, "pid": pid})
        yield client, conn, guests
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


def _feed(client, guest, **params):
    client.cookies.set("jl_sid", guest["token"])
    r = client.get(f"/api/feed/{guest['pid']}", params={"limit": 100, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_private_job_in_owners_feed_only_with_badge(two_guests):
    client, conn, (g1, g2) = two_guests
    before = _feed(client, g1)["total"]
    res = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(1), via="paste", platform="web")
    assert res.created and not res.public

    body = _feed(client, g1)
    assert body["total"] == before + 1  # the cache key includes the user's brought-in jobs
    mine = [it for it in body["items"] if it["job_id"] == res.job_id]
    assert len(mine) == 1
    it = mine[0]
    assert it["yours"]["via"] == "paste" and it["yours"]["platform"] == "web"
    assert it["score"] > 0 and set(it["components"]) >= {"title", "skills", "location"}
    assert {"id": "user_paste", "url": "https://careers.example.org/fictional/1"} in it["sources"]
    assert it["workplace"] == "onsite" and it["fresh_at"]
    # merged by score: the list stays score-ordered around it
    pos = [i["job_id"] for i in body["items"]].index(res.job_id)
    if pos:
        assert body["items"][pos - 1]["score"] >= it["score"]

    # never in another guest's feed, and its detail page is a 404 for them
    other = _feed(client, g2)
    assert res.job_id not in {i["job_id"] for i in other["items"]}
    assert all(i["yours"] is None for i in other["items"])
    assert client.get(f"/api/jobs/{res.job_id}").status_code == 404
    assert client.get(f"/jobs/{res.job_id}").status_code == 404
    client.cookies.clear()
    assert client.get(f"/api/jobs/{res.job_id}").status_code == 404

    # the owner sees it: detail API + page with the badge, feed page card with the badge
    client.cookies.set("jl_sid", g1["token"])
    detail = client.get(f"/api/jobs/{res.job_id}", params={"profile_id": g1["pid"]})
    assert detail.status_code == 200 and detail.json()["private"] is True
    assert detail.json()["yours"]["via"] == "paste"
    assert "owner" not in detail.json()["score"]["filtered_out"]
    page = client.get(f"/jobs/{res.job_id}", params={"p": g1["pid"]})
    assert page.status_code == 200 and "Pasted link" in page.text and "only you can see this job" in page.text
    feed_page = client.get(f"/p/{g1['pid']}/feed")
    assert "badge-yours" in feed_page.text and "Pasted link" in feed_page.text


def test_brought_in_jobs_respect_on_screen_filters(two_guests):
    client, conn, (g1, _) = two_guests
    owner = Owner(session_id=g1["sid"])
    onsite = add_user_job(conn, owner, _raw(2), via="extension", platform="linkedin").job_id
    old = add_user_job(conn, owner, _raw(3, posted_at=iso(20)), via="gmail", platform="linkedin").job_id
    ids = {i["job_id"] for i in _feed(client, g1)["items"]}
    assert {onsite, old} <= ids  # no preference hard filters: they bypass retrieval
    remote = {i["job_id"] for i in _feed(client, g1, remote="true")["items"]}
    assert onsite not in remote and old not in remote
    week = {i["job_id"] for i in _feed(client, g1, max_age_days=7)["items"]}
    assert onsite in week and old not in week
    assert onsite not in {i["job_id"] for i in _feed(client, g1, source="greenhouse")["items"]}
    assert onsite in {i["job_id"] for i in _feed(client, g1, source="user_extension")["items"]}
    assert old not in {i["job_id"] for i in _feed(client, g1, min_fit=99.9)["items"]}
    labels = client.get(f"/p/{g1['pid']}/feed").text
    assert "Synced by extension" in labels and "From your LinkedIn alert" in labels


def test_public_linked_job_shows_badge_only_for_that_user(two_guests):
    client, conn, (g1, g2) = two_guests
    # give public job 2 (Fictional Beta, remote US) a canonical URL, then "paste" that URL as guest 1
    url = "https://example.com/jobs/2"
    canon = normalize(_raw(9, apply_url=url)).canonical_url
    conn.execute("UPDATE jobs SET canonical_url = ? WHERE id = 2", (canon,))
    res = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(9, apply_url=url), via="paste", platform="web")
    assert res.public and res.job_id == 2 and not res.created
    mine = [i for i in _feed(client, g1)["items"] if i["job_id"] == 2]
    assert len(mine) == 1 and mine[0]["yours"]["via"] == "paste"
    theirs = [i for i in _feed(client, g2)["items"] if i["job_id"] == 2]
    assert len(theirs) == 1 and theirs[0]["yours"] is None
    # a public job stays public: guest 2 can open it
    assert client.get("/api/jobs/2").status_code == 200


def test_my_jobs_api_and_connect_page(two_guests):
    client, conn, (g1, g2) = two_guests
    client.cookies.clear()
    assert client.get("/api/my-jobs").status_code == 401
    a = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(4), via="paste", platform="web").job_id
    b = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(5), via="gmail", platform="linkedin").job_id
    client.cookies.set("jl_sid", g1["token"])
    jobs = client.get("/api/my-jobs").json()["jobs"]
    assert {j["job_id"] for j in jobs} == {a, b}
    j = next(j for j in jobs if j["job_id"] == b)
    assert (
        j["via"] == "gmail"
        and j["platform"] == "linkedin"
        and j["title"]
        and j["company"] == "Fictional Pasted Co 5"
    )
    assert set(j) >= {"job_id", "title", "company", "location", "via", "platform", "added_at"}
    page = client.get("/connect")
    assert (
        page.status_code == 200
        and "Fictional Pasted Co 5" in page.text
        and "From your LinkedIn alert" in page.text
    )
    assert f'data-profile-id="{g1["pid"]}"' in page.text
    client.cookies.set("jl_sid", g2["token"])
    assert client.get("/api/my-jobs").json() == {"jobs": []}
    assert "Fictional Pasted Co 5" not in client.get("/connect").text


def test_brought_in_jobs_live_in_the_ranked_list_at_their_score(two_guests):
    """One ranked list (owner decision 2026-11-06, replaces the 2026-10-30 "Your jobs" strip): every brought-in job is
    an ordinary card in the ranked list, at the place its Stage 2 score earns, never pinned or lifted; the API still
    reports how many the user brought in (`your_jobs_total`, used by the Source filter's "Your jobs (N)" option)."""
    client, conn, (g1, g2) = two_guests
    owner = Owner(session_id=g1["sid"])
    vias = [("paste", "web"), ("gmail", "naukri"), ("extension", "linkedin")]
    ids = []
    for n in range(12):
        via, platform = vias[n % 3]
        title = "Pastry Chef, Fictional Bakery" if n == 11 else "Backend Engineer, Payments Platform"
        ids.append(add_user_job(conn, owner, _raw(100 + n, title=title), via=via, platform=platform).job_id)

    body = _feed(client, g1)
    assert body["your_jobs_total"] == 12
    by_id = {i["job_id"]: i for i in body["items"]}
    assert set(ids) <= set(by_id)  # all 12 are in the ranked list itself
    assert all(by_id[j]["yours"] for j in ids)
    # the ranked list stays honest: score order, the poorly matching brought-in job is not lifted to the top
    scores = [i["score"] for i in body["items"]]
    assert scores == sorted(scores, reverse=True)
    chef = ids[11]
    assert body["items"][0]["job_id"] != chef

    html = client.get(f"/p/{g1['pid']}/feed").text
    assert "your-strip" not in html and "See all 12 on Connect" not in html
    results = html.split('id="results"', 1)[1]
    assert f'id="job-{chef}"' in results and "Pastry Chef, Fictional Bakery" in results
    assert (
        "From your Naukri alert" in results and "Synced by extension" in results and "Pasted link" in results
    )
    assert "Your jobs (12)" in html  # the Source filter option

    # a user who brought nothing in: no "Your jobs" anywhere on the feed
    client.cookies.set("jl_sid", g2["token"])
    other = client.get(f"/p/{g2['pid']}/feed").text
    assert 'value="yours"' not in other and "badge-yours" not in other
    assert _feed(client, g2)["your_jobs_total"] == 0


def test_one_brought_in_job_is_one_card_and_one_filter_option(two_guests):
    client, conn, (g1, _) = two_guests
    jid = add_user_job(conn, Owner(session_id=g1["sid"]), _raw(200), via="paste", platform="web").job_id
    client.cookies.set("jl_sid", g1["token"])
    html = client.get(f"/p/{g1['pid']}/feed").text
    assert html.count(f'id="job-{jid}"') == 1 and "Your jobs (1)" in html


def test_alerts_inbox_job_wears_the_gmail_alert_badge(two_guests):
    """A job from the forwarding address (via 'email', source user_email) reads exactly like a Gmail alert job: the
    card says "From your LinkedIn alert" (in place of its "via <source>" text), the job page "From your LinkedIn alert"
    and "Seen on Your alerts" (source user_email); never "Added by you" or "User Email"."""
    client, conn, (g1, _) = two_guests
    owner = Owner(session_id=g1["sid"])
    jid = add_user_job(conn, owner, _raw(300), via="email", platform="linkedin").job_id
    web = add_user_job(conn, owner, _raw(301), via="email", platform="web").job_id
    client.cookies.set("jl_sid", g1["token"])
    item = next(i for i in _feed(client, g1)["items"] if i["job_id"] == jid)
    assert item["yours"]["via"] == "email" and item["yours"]["platform"] == "linkedin"
    assert {"id": "user_email", "url": "https://careers.example.org/fictional/300"} in item["sources"]

    results = client.get(f"/p/{g1['pid']}/feed").text.split('id="results"', 1)[1]
    card = results.split(f'id="job-{jid}"', 1)[1].split("</li>", 1)[0]
    assert (
        "<span>From your LinkedIn alert</span>" in card
    )  # the badge replaces the card's "via <source>" text
    web_card = results.split(f'id="job-{web}"', 1)[1].split("</li>", 1)[0]
    assert "From your job alert" in web_card
    for text in (card, web_card):
        assert "Added by you" not in text and "User Email" not in text

    page = client.get(f"/jobs/{jid}", params={"p": g1["pid"]}).text
    assert "<span>From your LinkedIn alert</span>" in page and "Seen on Your alerts" in page
    assert "Added by you" not in page and "User Email" not in page

    connect = client.get("/connect").text
    assert "From your LinkedIn alert" in connect and "Added by you" not in connect
