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
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False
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


def test_your_jobs_strip_on_feed_page(two_guests):
    """The "Your jobs" strip above the ranked list: the 10 newest brought-in jobs (unfiltered) with badge, match
    score and job link, then "See all N on Connect"; the ranked list itself is unchanged (honest score order)."""
    client, conn, (g1, g2) = two_guests
    owner = Owner(session_id=g1["sid"])
    vias = [("paste", "web"), ("gmail", "naukri"), ("extension", "linkedin")]
    ids = []
    for n in range(12):
        via, platform = vias[n % 3]
        title = "Pastry Chef, Fictional Bakery" if n == 11 else "Backend Engineer, Payments Platform"
        ids.append(add_user_job(conn, owner, _raw(100 + n, title=title), via=via, platform=platform).job_id)
    newest_first = ids[::-1]

    body = _feed(client, g1)
    assert body["your_jobs_total"] == 12
    strip = body["your_jobs"]
    assert [j["job_id"] for j in strip] == newest_first[:10]
    assert set(strip[0]) >= {"job_id", "title", "company_name", "location", "score", "yours", "url"}
    by_id = {i["job_id"]: i for i in body["items"]}
    for j in strip:  # same Stage 2 score as in the ranked list, and still in the ranked list
        assert j["job_id"] in by_id and j["score"] == by_id[j["job_id"]]["score"]
    # the ranked list stays honest: score order, the poorly matching brought-in job is not lifted to the top
    scores = [i["score"] for i in body["items"]]
    assert scores == sorted(scores, reverse=True)
    chef = ids[11]
    assert strip[0]["job_id"] == chef and body["items"][0]["job_id"] != chef

    page = client.get(f"/p/{g1['pid']}/feed")
    assert page.status_code == 200
    html = page.text
    assert 'class="your-strip"' in html and "Your jobs" in html
    start, end = html.index('class="your-strip"'), html.index('id="results"')
    assert start < end  # above the ranked results
    section = html[start:end]
    assert section.count('class="your-item"') == 10
    assert "See all 12 on Connect" in section and 'href="/connect#your-jobs"' in section
    assert f'href="/jobs/{chef}?p={g1["pid"]}"' in section
    assert "Pastry Chef, Fictional Bakery" in section
    assert (
        "From your Naukri alert" in section and "Synced by extension" in section and "Pasted link" in section
    )
    chef_score = round(by_id[chef]["score"])
    assert f"Score {chef_score} out of 100, estimate" in section
    pos = [section.index(f'href="/jobs/{j}?p=') for j in newest_first[:10]]
    assert pos == sorted(pos)  # newest first
    assert f'href="/jobs/{ids[0]}?p=' not in section and f'href="/jobs/{ids[1]}?p=' not in section

    # the strip ignores the on-screen filters (the onsite jobs stay listed) and isn't part of the HTMX results swap
    filtered = client.get(f"/p/{g1['pid']}/feed", params={"remote": "1"}).text
    assert filtered.count('class="your-item"') == 10
    partial = client.get(
        f"/p/{g1['pid']}/feed", params={"remote": "1"}, headers={**HX, "HX-Target": "results"}
    )
    assert "your-strip" not in partial.text

    # a user who brought nothing in sees no strip
    client.cookies.set("jl_sid", g2["token"])
    assert "your-strip" not in client.get(f"/p/{g2['pid']}/feed").text
    assert _feed(client, g2)["your_jobs"] == [] and _feed(client, g2)["your_jobs_total"] == 0


def test_your_jobs_strip_short_list_links_to_connect(two_guests):
    client, conn, (g1, _) = two_guests
    add_user_job(conn, Owner(session_id=g1["sid"]), _raw(200), via="paste", platform="web")
    client.cookies.set("jl_sid", g1["token"])
    html = client.get(f"/p/{g1['pid']}/feed").text
    assert html.count('class="your-item"') == 1 and "See all on Connect" in html
