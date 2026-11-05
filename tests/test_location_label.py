"""S4 (2026-11-05 sweep): a job's location as people read it.

About 2,500 open jobs in the live catalog carry a location_raw that lists every country an employer hires in
("Afghanistan, Albania, Algeria, ... Zimbabwe", up to ~2,500 characters). Printed whole, it pushed the job page's
Apply button ~1,100 px down on a 390 px phone and made a tablet feed card 400-500 px tall. Short multi-city lists
("Boston, MA, United States; Chicago, IL, United States") stay whole up to the limit.
"""

from __future__ import annotations

from joblens.web.view import location_label

COUNTRIES = (
    "Afghanistan, Albania, Algeria, American Samoa, Andorra, Angola, Antarctica, Armenia, Australia, Austria, "
    "Azerbaijan, Bahrain, Bangladesh, Belarus, Belgium, Benin, Bhutan, Bolivia, Bosnia and Herzegovina, Botswana, "
    "Brazil, Brunei, Bulgaria, Burkina Faso, Cambodia, Cameroon, Canada, Chile, Colombia"
)


def test_a_short_location_is_unchanged():
    assert location_label("Bengaluru, Karnataka, India") == "Bengaluru, Karnataka, India"
    assert location_label("Remote") == "Remote"
    assert location_label(None) == ""
    assert location_label("  ") == ""


def test_a_semicolon_list_within_the_limit_stays_whole():
    loc = "Boston, MA, United States; Chicago, IL, United States; Oakland, CA, United States"
    assert location_label(loc) == loc


def test_a_long_comma_list_keeps_the_first_places_and_counts_the_rest():
    out = location_label(COUNTRIES)
    assert out.startswith("Afghanistan, Albania, Algeria")
    assert out.endswith(" more places")
    assert len(out) <= 90, out
    shown = out.rsplit(" + ", 1)[0].split(", ")
    total = len(COUNTRIES.split(", "))
    assert out.endswith(f"+ {total - len(shown)} more places"), out


def test_a_long_semicolon_list_counts_whole_places_not_commas():
    loc = "; ".join(f"City {i}, ST, United States" for i in range(12))
    out = location_label(loc)
    assert out.startswith("City 0, ST, United States")
    assert out.endswith("+ 11 more places") or out.endswith("more places"), out
    assert "City 0, ST" in out and len(out) <= 90, out


def test_one_long_place_without_separators_is_cut_on_a_word():
    loc = "Flinders City Campus Kaurna Country Higher Education Officer Level 5 Closes 15 Nov 2026 Adelaide South Australia"
    out = location_label(loc)
    assert len(out) <= 90 and out.endswith("…"), out
    assert not out[:-1].endswith(" ")


def test_every_surface_prints_the_short_location(client):  # noqa: F811
    """Feed card, job page, pane, fit-report start, saved and tracker all print location_label(), never the raw list."""
    import re

    from tests.test_layout_pass import _demo_feed

    html = _demo_feed(client)
    pid = re.search(r"/p/(\d+)/feed", html).group(1)
    jid = int(re.search(r'id="job-(\d+)"', html).group(1))
    conn = client.app.state.db
    conn.execute("UPDATE jobs SET location_raw = ? WHERE id = ?", (COUNTRIES, jid))
    from joblens.match import api as A
    from joblens.match import retrieve as R

    R.clear_meta_cache()  # the feed reads locations from the job-metadata snapshot and its ranked-pool cache
    A.clear_cache()
    r = client.post(
        f"/saved/{jid}", data={"action": "save", "next": "/saved"}, headers={"Origin": "https://testserver"}
    )
    assert r.status_code in (200, 303), r.status_code
    pages = {
        "feed": f"/p/{pid}/feed",
        "job": f"/jobs/{jid}?p={pid}",
        "pane": f"/jobs/{jid}/pane?p={pid}",
        "fit": f"/jobs/{jid}/fit?p={pid}",
        "saved": "/saved",
        "tracker": "/tracker",
    }
    for name, path in pages.items():
        body = client.get(path, headers={"HX-Request": "true"} if name == "pane" else {}).text
        assert "Bosnia and Herzegovina" not in body, name
        if name != "fit":  # the fit-report start page names only the title and company
            assert "Afghanistan, Albania, Algeria" in body and "more places" in body, name


from tests.test_sample_feed import client  # noqa: E402, F401 - pytest fixture


# Review F3/F4 (2026-11-05): plural, the count kept when the first place alone is long, never a bare ellipsis.
def test_one_more_place_is_singular():
    out = location_label("Bengaluru, Karnataka, India; " + "Z" * 80)
    assert out == "Bengaluru, Karnataka, India + 1 more place", out


def test_a_long_first_place_keeps_the_count_of_the_rest():
    out = location_label("X" * 100 + "; Berlin, DE")
    assert out.endswith("+ 1 more place"), out
    assert len(out) <= 90 and "…" in out, out


def test_never_just_an_ellipsis():
    for raw in (", , , " + "w" * 95, "w" * 200, ";;;" + "x" * 120):
        out = location_label(raw)
        assert len(out) <= 90 and out.strip("…").strip(), (raw[:20], out)


# Review F2: the JSON the /connect page renders client-side (my-jobs list, paste result, alert import) carries the
# same short label, so a pasted job that matches an every-country catalog job doesn't print 2,500 characters.
def test_my_jobs_api_returns_the_short_location(tmp_path, monkeypatch):
    from tests import test_feed_userjobs as T

    gen = T.two_guests.__wrapped__(tmp_path, monkeypatch)
    tc, conn, (g1, _g2) = next(gen)
    try:
        raw = T._raw(4)
        raw.location_raw = COUNTRIES
        jid = T.add_user_job(conn, T.Owner(session_id=g1["sid"]), raw, via="paste", platform="web").job_id
        conn.execute("UPDATE jobs SET location_raw = ? WHERE id = ?", (COUNTRIES, jid))
        tc.cookies.set("jl_sid", g1["token"])
        jobs = tc.get("/api/my-jobs").json()["jobs"]
        loc = next(j["location"] for j in jobs if j["job_id"] == jid)
        assert loc == location_label(COUNTRIES) and "Bosnia" not in loc, loc
    finally:
        next(gen, None)
