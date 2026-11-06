"""One ranked list (owner decision 2026-11-06): the jobs a user brought in (Gmail alerts, the extension, pasted links)
sit inside the ranked feed at the place their score earns, in the same card layout as every other job, with no
"Your jobs" strip above the results. The Source filter gains a "Your jobs" option (`source=yours`) that shows only
them. Fictional data only.
"""

from __future__ import annotations

from datetime import UTC, datetime

from joblens.match.feed import RankedJob, passes_filters
from joblens.match.retrieve import FeedOptions
from joblens.profile.models import Preferences
from joblens.userjobs.store import Owner, add_user_job
from tests.test_feed_userjobs import HX, _feed, _raw, two_guests  # noqa: F401 - pytest fixture

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def _job(job_id: int, sources: list[str], yours: dict | None) -> RankedJob:
    return RankedJob(
        job_id=job_id,
        score=50.0,
        components={},
        evidence={},
        title="Backend Engineer (fictional)",
        company_name="Fictional Co",
        location="Austin, TX, USA",
        posted_at="2026-11-05T12:00:00Z",
        url="https://careers.example.org/fictional",
        workplace="onsite",
        sources=[{"id": s, "url": None} for s in sources],
        yours=yours,
    )


def test_yours_filter_keeps_every_brought_in_job_and_nothing_else():
    prefs = Preferences()
    only_yours = FeedOptions(source="yours")
    pasted = _job(1, ["user_paste"], {"via": "paste", "platform": "web", "added_at": "x"})
    linked_public = _job(2, ["greenhouse"], {"via": "gmail", "platform": "linkedin", "added_at": "x"})
    public = _job(3, ["greenhouse"], None)
    assert passes_filters(pasted, prefs, only_yours, NOW)
    assert passes_filters(
        linked_public, prefs, only_yours, NOW
    )  # a public job the user linked counts as theirs
    assert not passes_filters(public, prefs, only_yours, NOW)
    # the other filters still apply on top of it
    assert not passes_filters(pasted, prefs, FeedOptions(source="yours", remote_only=True), NOW)
    # a real source id keeps working as before
    assert passes_filters(public, prefs, FeedOptions(source="greenhouse"), NOW)
    assert not passes_filters(pasted, prefs, FeedOptions(source="greenhouse"), NOW)


def test_feed_page_has_no_strip_and_brought_in_jobs_are_ordinary_cards(two_guests):  # noqa: F811
    client, conn, (g1, g2) = two_guests
    owner = Owner(session_id=g1["sid"])
    ids = [
        add_user_job(conn, owner, _raw(300 + n), via=via, platform=platform).job_id
        for n, (via, platform) in enumerate(
            [("paste", "web"), ("gmail", "naukri"), ("extension", "linkedin")]
        )
    ]
    client.cookies.set("jl_sid", g1["token"])
    html = client.get(f"/p/{g1['pid']}/feed").text
    assert "your-strip" not in html and "your-item" not in html
    assert 'id="your-strip-h"' not in html
    head, results = html.split('id="results"', 1)
    assert "badge-yours" not in head  # nothing about the user's jobs above the results
    for jid in ids:  # each one is a normal card in the ranked list, with its badge and how it came in
        assert f'id="job-{jid}"' in results
        card = results.split(f'id="job-{jid}"', 1)[1].split("</li>", 1)[0]
        assert "badge-yours" in card
    assert (
        "Pasted link" in results and "From your Naukri alert" in results and "Synced by extension" in results
    )
    body = _feed(client, g1)
    scores = [i["score"] for i in body["items"]]
    assert scores == sorted(scores, reverse=True)  # the honest score order is kept, nothing pinned


def test_source_filter_offers_your_jobs_only_to_users_who_brought_some_in(two_guests):  # noqa: F811
    client, conn, (g1, g2) = two_guests
    owner = Owner(session_id=g1["sid"])
    mine = [add_user_job(conn, owner, _raw(400 + n), via="paste", platform="web").job_id for n in range(3)]

    client.cookies.set("jl_sid", g1["token"])
    page = client.get(f"/p/{g1['pid']}/feed").text
    assert 'name="source" value="yours"' in page
    opt = page.split('value="yours"', 1)[1].split("</label>", 1)[0]
    assert "Your jobs (3)" in opt

    only = _feed(client, g1, source="yours")
    assert {i["job_id"] for i in only["items"]} == set(mine) and only["total"] == 3
    assert all(i["yours"] for i in only["items"])

    filtered = client.get(f"/p/{g1['pid']}/feed", params={"source": "yours"}).text
    assert "Source: Your jobs" in filtered.replace('</span><span class="fp-v">: ', ": ")
    part = client.get(
        f"/p/{g1['pid']}/feed", params={"source": "yours"}, headers={**HX, "HX-Target": "results"}
    )
    assert part.status_code == 200
    for jid in mine:
        assert f'id="job-{jid}"' in part.text

    client.cookies.set("jl_sid", g2["token"])  # brought nothing in: no such option
    assert 'value="yours"' not in client.get(f"/p/{g2['pid']}/feed").text
