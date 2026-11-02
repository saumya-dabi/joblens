"""Redesign wave 2b (DESIGN.md surfaces): upload, profile, saved, tracker, connect, privacy, terms, delete and the 404
page keep their hooks and carry the new markup: room band on connect, Read-mode column on legal pages, stage tabs
above one list on the tracker, the mini-chart 404 with one home button, the gap-coloured delete action. Fictional
data only (the synthetic index from test_match_retrieve)."""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_web_pages import HX, env, plain  # noqa: F401 - pytest fixtures

CSS = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.css"
FIT_CSS = CSS.with_name("fit.css")
STAGES = ("saved", "applied", "interview", "offer", "rejected")


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _first_job_id(client, pid: int) -> int:
    feed = client.get(f"/p/{pid}/feed").text
    return int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))


def test_start_is_one_panel_with_the_drop_target_and_the_sample_link(plain):  # noqa: F811
    main = _main(plain.get("/start").text)
    assert 'class="upload panel"' in main and 'id="upload-form"' in main
    assert '<label class="dropzone" for="resume-file" id="dropzone">' in main
    assert 'type="file" id="resume-file" name="file"' in main and 'id="use-llm"' in main
    assert main.count("btn-primary") == 1  # one primary per view
    assert re.search(r'class="upload-foot">.*?href="/demo"', main, re.S)


def test_profile_page_keeps_the_form_and_uses_the_page_head(env):  # noqa: F811
    client, pid = env
    main = _main(client.get(f"/p/{pid}").text)
    assert 'class="pagehead"' in main and 'id="profile-form"' in main
    assert 'class="panel-title">From your resume' in main and 'class="savebar"' in main


def test_saved_rows_and_empty_states(env, plain):  # noqa: F811
    assert "Upload a resume to save jobs" in _main(plain.get("/saved").text)
    client, pid = env
    empty = _main(client.get("/saved").text)
    assert "Nothing saved yet" in empty and f'href="/p/{pid}/feed">Open my ranked jobs' in empty
    assert "Guest saves last 24 hours" in empty
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    page = _main(client.get("/saved").text)
    assert 'class="saved-list"' in page and f'id="saved-row-{job_id}"' in page
    assert re.search(r'class="results-head"><strong>1</strong> job,', page)
    assert (
        f'<label for="ss-{job_id}">Stage</label>' in page and f'<label for="sn-{job_id}">Note</label>' in page
    )
    at_offer = _main(client.get("/saved", params={"status": "offer"}).text)
    assert "No jobs at Offer" in at_offer and 'aria-current="page">Offer' in at_offer


def test_tracker_has_stage_tabs_outside_the_board_and_announces_moves(env):  # noqa: F811
    client, pid = env
    empty = _main(client.get("/tracker").text)
    assert "Nothing tracked yet" in empty and "Save a job from your feed to start tracking it." in empty
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/tracker"})
    page = _main(client.get("/tracker").text)
    tabs = page.split('<fieldset class="stagetabs">', 1)[1].split("</fieldset>", 1)[0]
    assert "<legend" in tabs and tabs.count('type="radio" name="stage-tab"') == 6  # All + five stages
    assert page.index('class="stagetabs"') < page.index('id="board"')  # a board swap keeps the chosen tab
    for s in STAGES:
        assert f'class="col col-{s}"' in page
    assert "Nothing in Interview yet." in page
    assert re.search(r'class="col-count" aria-label="1 jobs">1<', page)
    moved = client.patch(
        f"/tracker/{job_id}", data={"status": "interview"}, headers={**HX, "HX-Target": "board"}
    )
    assert moved.status_code == 200 and 'id="announcer"' in moved.text and "Moved to Interview." in moved.text
    assert 'class="stagetabs"' not in moved.text and "data-autofocus" in moved.text
    assert "Interview just now" in moved.text and "tcard is-moved" in moved.text  # stays visible under a tab


def test_connect_opens_with_the_room_band(plain):  # noqa: F811
    main = _main(plain.get("/connect").text)
    band = main.split('<section class="connect-band"', 1)[1].split("</section>", 1)[0]
    assert (
        "Bring every alert into one ranked list." in band
        and "JobLens never asks for a platform password" in band
    )
    assert main.count("<h1") == 1 and 'id="connect"' in main and 'id="providers"' in main


def test_connect_states_demo_does_not_move_to_account(plain):  # noqa: F811
    main = _main(plain.get("/connect").text)
    assert "The demo resume does not" in main


def test_legal_pages_are_read_mode(plain):  # noqa: F811
    css = CSS.read_text()
    assert "68ch" in css
    for path in ("/privacy", "/terms"):
        main = _main(plain.get(path).text)
        assert '<article class="wrap prose">' in main and 'class="lede"' in main, path
        assert 'class="last-updated"' in main and "Last updated" in main, path
    privacy = _main(plain.get("/privacy").text)
    promises = privacy.split('<ul class="promises promises-read">', 1)[1].split("</ul>", 1)[0]
    assert promises.count("<li>") == 4 and 'href="/delete"' in promises
    terms = _main(plain.get("/terms").text)
    assert "https://www.linkedin.com/company/getjoblens" in terms


def test_delete_is_one_panel_with_a_gap_coloured_action(env, plain):  # noqa: F811
    client, _pid = env
    main = _main(client.get("/delete").text)
    assert 'class="panel delete-panel"' in main and 'class="delete-what"' in main
    assert re.search(
        r'<button class="btn btn-danger btn-lg" type="submit">.*?Delete everything now</button>', main, re.S
    )
    assert main.count("btn-danger") == 1
    nothing = _main(plain.get("/delete").text)
    assert "nothing to delete" in nothing and "btn-danger" not in nothing


def test_404_is_the_mini_chart_with_one_home_button(env, plain):  # noqa: F811
    main = _main(plain.get("/no-such-page").text)
    assert '<p class="chartmini" aria-hidden="true">' in main and "isn't on the chart" in main
    assert len(re.findall(r'class="btn[^"]*" href="/"', main)) == 1 and "<h1" in main
    assert "My ranked jobs" not in main  # no profile in this browser
    client, pid = env
    with_profile = _main(client.get("/no-such-page").text)
    assert f'<a class="quiet-link" href="/p/{pid}/feed">My ranked jobs</a>' in with_profile
    assert len(re.findall(r'class="btn[^"]*" href="/"', with_profile)) == 1


def test_job_page_shows_the_free_check_meter(env):  # noqa: F811
    from joblens.auth import store as auth_store
    from joblens.trial import GUEST_DAILY_LIMIT, record_guest_trial

    client, pid = env
    job_id = _first_job_id(client, pid)
    html = client.get(f"/jobs/{job_id}?p={pid}").text
    bar = html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert '<p class="meter">' in bar  # v2 meter (Plan D, D2): one label, filled dot = a check left
    assert f"{GUEST_DAILY_LIMIT} of {GUEST_DAILY_LIMIT} free deep checks left today" in bar
    assert f"{GUEST_DAILY_LIMIT} of {GUEST_DAILY_LIMIT} left." in _main(html)  # the side panel counts too

    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, client.cookies.get("jl_sid"))
    record_guest_trial(conn, "deep_check", sid, "testclient")
    assert (
        f"{GUEST_DAILY_LIMIT - 1} of {GUEST_DAILY_LIMIT} free deep checks left today"
        in client.get(f"/jobs/{job_id}").text
    )

    conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (42, 'fictional@example.com')")
    conn.execute("UPDATE sessions SET user_id = 42 WHERE id = ?", (sid,))
    signed_in = client.get(f"/jobs/{job_id}").text
    assert 'class="meter"' not in signed_in and "free deep checks left today" not in signed_in  # v2: no meter


# DESIGN.md v2 front matter: the "Cited" palette, defined once in app.css's first :root block (Plan D, Task D1).
V2_TOKENS = {
    "--paper": "#ffffff",
    "--ground": "#f6f7f9",
    "--ink": "#14171c",
    "--ink-2": "#3f4652",
    "--ink-3": "#5b6370",
    "--rule": "#e3e6ea",
    "--rule-strong": "#848d98",
    "--lens": "#2348c9",
    "--lens-deep": "#1a3699",
    "--lens-tint": "#eaeffc",
    "--strong": "#005766",
    "--strong-tint": "#e0f0f2",
    "--partial": "#4a5260",
    "--partial-tint": "#eef0f3",
    "--gap": "#bd400d",
    "--gap-ink": "#8f300a",
    "--gap-tint": "#fdeee7",
    "--brand-ink": "#0f1419",
    "--brand-amber": "#ffb000",
    "--on-ink": "#f4f6f8",
    "--on-ink-2": "#b9c0ca",
}
ALIAS_START = "/* ---------- transition aliases: removed in Task D11"
ALIAS_END = "/* ---------- end of transition aliases ---------- */"


def test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls():
    """v2 contract (Plan D, D1): DESIGN.md v2 tokens in the first :root block; the v1 component variables (--room,
    --chart, --lit, ...) survive ONLY as transition aliases onto v2 tokens, in one marked block, until Task D11 rebuilds
    the last v1 component and deletes the block. Outside that block the old names may be used (var()) but never
    defined, and the old palette's colours (lamp yellow, duochrome red/green, Optician Sans) are gone."""
    css = CSS.read_text()
    assert not re.search(r"https?://", css)
    root = re.search(r":root\s*{(.*?)}", css, re.S)
    assert root, "app.css opens with the v2 :root token block"
    for name, value in V2_TOKENS.items():
        assert re.search(rf"{name}:\s*{value};", root.group(1), re.I), name
    assert css.count(ALIAS_START) == 1 and css.count(ALIAS_END) == 1
    head, rest = css.split(ALIAS_START, 1)
    aliases, tail = rest.split(ALIAS_END, 1)
    for legacy in ("--room", "--chart", "--lit", "--duo-red", "--duo-green", "--font-display", "--hl"):
        assert re.search(rf"{legacy}:\s*var\(--", aliases), legacy  # each alias points at a v2 token
    for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", aliases):
        assert value.startswith("var(--") or value.endswith(("px", "rem", ")")) or value[0].isdigit(), name
        assert not re.search(r"#[0-9a-f]{3,8}\b", value, re.I), (
            f"{name}: aliases map onto v2 tokens, no new hex"
        )
    outside = head + tail
    for alias in (
        "--card:",
        "--paper-2:",
        "--accent",
        "--mark",
        "--font-body",
        "--radius",
        "--shadow:",
        "--room:",
        "--chart:",
        "--lit:",
        "--duo-red:",
        "--duo-green:",
    ):
        assert alias not in outside, alias  # old palette names are never defined outside the alias block
    for old in ("#ffd23f", "#f05a4f", "#46b873", "#c42b2b", "#17784a", "optician", 'atkinson hyperlegible"'):
        assert old not in css.lower(), old  # lamp yellow, duochrome, the v1 faces: gone
    assert not re.search(
        r"var\(--(card|paper-2|accent|mark|font-body|radius|radius-sm|shadow)\)",
        FIT_CSS.read_text(),
    )
    for s in STAGES:
        assert f'.tracker:has(input[value="{s}"]:checked) .col:not(.col-{s})' in css, s
    for gone in (".empty-state", ".error-code", ".hero-actions", ".page-head-row", ".count-pill"):
        assert gone not in css, gone


def test_link_states_never_override_component_colours():
    """v2 contract (Plan D, D1 fix, RD6): the global link states are written `a:where(:hover)` (specificity 0,0,1) so
    every component class (.btn-primary, .btn-saved, .brand, ...) keeps its own text colour on hover. A bare
    `a:hover` (0,1,1) beats single-class rules and turned anchor buttons lens-deep on ink (~1.3:1)."""
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(), flags=re.S)
    selectors = [s.strip() for prelude in re.findall(r"([^{}]+){", css) for s in prelude.split(",")]
    bare = [s for s in selectors if re.fullmatch(r"a(:(hover|visited|active|link|focus|focus-visible))+", s)]
    assert not bare, f"bare link-state rules outrank component classes: {bare}"
    hover = re.search(r"(?:^|})\s*a:where\(:hover\)\s*{([^}]*)}", css)
    assert hover and "var(--lens-deep)" in hover.group(1), "links still darken to lens-deep on hover"


def test_demo_confirm_page_v2_styling_and_noindex(env):  # noqa: F811
    """Task D6: demo_confirm.html has v2 panel confirm styling, actions, and noindex robots meta."""
    client, pid = env
    r = client.get("/demo")
    assert r.status_code == 200
    html = r.text

    assert 'class="wrap readcol"' in html
    assert 'class="panel confirm"' in html
    assert 'id="demo-h"' in html and "Swap your profile for the demo?" in html
    assert "Alex Rivera" in html
    assert 'class="btn btn-primary"' in html and "Replace it with the demo" in html
    assert 'class="btn btn-quiet"' in html and f'href="/p/{pid}/feed"' in html and "Keep my profile" in html
    assert '<meta name="robots" content="noindex">' in html
