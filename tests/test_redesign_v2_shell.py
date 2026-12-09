"""Plan D, Task D2 (DESIGN.md v2 "Cited"): the top bar, the footer, the demo strip and the component macros every later
page uses: verdict (shape + word), citation token (link + popover, ids unique per page), meter ("●●○ 2 left today")
and score (number + state word + cap tick + one screen-reader sentence). Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path

from joblens.web.router import templates
from tests.test_web_pages import env, plain  # noqa: F401 - pytest fixtures

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"
QUOTE = "Wrote the SQL behind the weekly self-serve funnel dashboard used by 6 teams."  # fictional


def _macro(name: str):
    return getattr(templates.env.get_template("_macros.html").module, name)


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


def _visible(html: str) -> str:
    """What a screen reader announces: the markup minus aria-hidden subtrees (none of these nest same-named tags)."""
    for tag in ("span", "svg", "div", "i"):
        html = re.sub(rf'<{tag}\b[^>]*aria-hidden="true"[^>]*>.*?</{tag}>', "", html, flags=re.S)
    return _text(html)


def _header(html: str) -> str:
    return html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]


def _footer(html: str) -> str:
    return html.split('<footer class="footer">', 1)[1].split("</footer>", 1)[0]


# ------------------------------------------------------------------------------------------------ macros


def test_verdict_is_a_shape_plus_a_visible_word_in_the_verdict_colour():
    shapes = {
        "strong": '<circle cx="8" cy="8" r="8" fill="currentColor"/>',  # filled disc with a white check
        "partial": '<path d="M8 1a7 7 0 0 0 0 14z" fill="currentColor"/>',  # ring with the left half filled
        "gap": '<path d="M5.6 5.6l4.8 4.8M10.4 5.6l-4.8 4.8"',  # ring with a cross
    }
    for kind, word in (("strong", "Strong"), ("partial", "Partial"), ("gap", "Gap")):
        html = str(_macro("verdict")(kind))
        assert html.startswith(f'<span class="v v-{kind}"><svg'), html
        assert shapes[kind] in html
        assert re.search(r'<svg [^>]*aria-hidden="true" focusable="false"', html)
        assert _visible(html) == word and "aria-label" not in html  # the word is text, not a label
    assert _text(str(_macro("verdict")("partial", "2 partial"))) == "2 partial"


def test_token_is_a_link_with_a_tooltip_popover_and_ids_unique_per_page():
    from joblens.web.router import reset_pop_ids

    reset_pop_ids()
    page = templates.env.from_string(
        '{% from "_macros.html" import token %}'
        '{{ token("L4", quote, "Brightline Health, 2021–2025") }} {{ token("L4", quote, href="/jobs/7#L4") }}'
        ' {{ token("L7", quote) }}'
    ).render(quote=QUOTE)
    links = re.findall(r'<a class="tok" href="([^"]+)" aria-describedby="([^"]+)">\[(L\d+)\]</a>', page)
    assert links == [("#L4", "pop-L4", "L4"), ("/jobs/7#L4", "pop-L4-2", "L4"), ("#L7", "pop-L7", "L7")]
    pops = re.findall(r'<span class="pop" role="tooltip" id="([^"]+)">(.*?)</span></span>', page)
    assert [p[0] for p in pops] == ["pop-L4", "pop-L4-2", "pop-L7"]  # every describedby has its tooltip
    assert '<span class="pop-src">Line 4 of your resume · Brightline Health, 2021–2025</span>' in pops[0][1]
    assert '<span class="pop-src">Line 4 of your resume</span>' in pops[1][1]
    assert f"<q>{QUOTE}</q>" in pops[2][1]
    assert page.count('<span class="tok-wrap">') == 3
    reset_pop_ids()  # a new page starts over
    again = templates.env.from_string('{% from "_macros.html" import token %}{{ token("L4", "x") }}').render()
    assert 'aria-describedby="pop-L4"' in again


def _meter_reading(html: str) -> str:
    """The meter as a sighted user reads it: a filled dot per check left, a hollow ring per check used, then text."""
    dots = "".join("○" if used else "●" for used in re.findall(r"<i( class=\"used\")?></i>", html))
    words = re.search(r'</span><span aria-hidden="true">(.*?)</span></p>', html).group(1)
    return f"{dots} {_text(words)}"


def test_meter_reads_left_dots_first_then_the_count_with_one_label():
    two = str(_macro("meter")(2, 3))
    assert two.startswith('<p class="meter">')
    assert _meter_reading(two) == "●●○ 2 left today"
    assert '<span class="txt-long"> today</span>' in two  # phones read "2 left"
    assert _visible(two) == "2 of 3 free fit checks left today"  # one accessible label
    assert _meter_reading(str(_macro("meter")(0, 3))) == "○○○ 0 left today"
    assert _meter_reading(str(_macro("meter")(3, 3))) == "●●● 3 left today"


def test_score_is_number_state_word_cap_tick_and_one_screen_reader_sentence():
    capped = str(_macro("score")(69, "checked", 69))
    # DR-042: a checked score is the lens ring, filled to the score and marked capped
    assert capped.startswith('<div class="onescore" data-ring data-capped style="--pct: 69">')
    assert '<span class="onescore-num" aria-hidden="true">69</span>' in capped
    assert re.search(
        r'class="onescore-state is-checked" aria-hidden="true">checked.*?capped</span>', capped, re.S
    )
    assert '<span class="sbar" aria-hidden="true">' in capped
    assert '<span class="sbar-fill" style="width: 69%"></span>' in capped
    assert '<span class="sbar-capzone" style="left: 69%"></span>' in capped
    assert '<span class="sbar-cap" style="left: 69%"></span>' in capped
    assert _visible(capped) == "Score 69 out of 100, checked, capped at 69."

    estimate = str(_macro("score")(74.4, "estimate"))
    assert '<span class="sbar sbar-estimate" aria-hidden="true">' in estimate  # hatched: a first pass
    assert "sbar-cap" not in estimate and "capped" not in estimate
    assert _visible(estimate) == "Score 74 out of 100, estimate."
    assert 'style="width: 100%"' in str(_macro("score")(140, "checked"))  # the bar never overflows


def test_brand_mark_is_the_j_loupe_tile_in_three_sizes():
    for size in (28, 26, 22):
        svg = str(_macro("brand_mark")(size=size))
        assert f'width="{size}" height="{size}"' in svg
        assert 'fill="#0f1419"' in svg and 'fill="#ffb000"' in svg and 'stroke="#fff"' in svg
        assert 'aria-hidden="true"' in svg


# ------------------------------------------------------------------------------------------------ top bar


def test_top_bar_is_the_paper_bar_with_lockup_nav_and_menu_disclosure(plain):  # noqa: F811
    html = plain.get("/check").text
    bar = _header(html)
    assert re.search(
        r'<a class="lockup" href="/" aria-label="JobLens home"><svg class="brand-mark"[^>]*width="28"', bar
    )
    nav = bar.split('<nav class="topnav" aria-label="Main">', 1)[1].split("</nav>", 1)[0]
    assert '<a href="/check" aria-current="page">Check a job</a>' in nav
    assert [_text(a) for a in re.findall(r"<a [^>]*>.*?</a>", nav)] == [
        "Jobs",
        "Check a job",
        "Applications",
        "Prep",
    ]
    menu = bar.split('<details class="menu-m">', 1)[1].split("</details>", 1)[0]
    assert re.search(r'<summary class="icon-btn" aria-label="Menu">', menu)
    assert '<nav class="menu-sheet" aria-label="Main, small screens">' in menu
    assert (
        '<a href="/check" aria-current="page">Check a job</a>' in menu
    )  # the same links, reachable without JS
    # v3: the Sign in link opens the sign-in popup; without JS it is the /signin page
    assert '<a class="btn btn-secondary btn-signin" href="/signin?next=/check" data-signin>Sign in</a>' in bar
    assert "meter" not in _header(plain.get("/privacy").text)  # the quota shows only where a fit check runs


def test_app_nav_shows_feed_for_a_profile_and_the_landing_keeps_its_own_nav(env, plain):  # noqa: F811
    client, pid = env
    # DR-043: one nav on every page, the landing included; Your resume and Add jobs live in the menus
    bar = _header(client.get("/applications").text)
    nav = bar.split('aria-label="Main">', 1)[1].split("</nav>", 1)[0]
    assert [_text(a) for a in re.findall(r"<a [^>]*>.*?</a>", nav)] == [
        "Jobs",
        "Check a job",
        "Applications",
        "Prep",
    ]
    assert (
        f'<a href="/p/{pid}/feed">Jobs</a>' in nav
        and '<a href="/applications" aria-current="page">Applications</a>' in nav
    )
    sheet = bar.split('<nav class="menu-sheet"', 1)[1].split("</nav>", 1)[0]
    assert f'<a href="/p/{pid}">Your resume</a>' in sheet and '<a href="/connect">Add jobs</a>' in sheet
    home = _header(plain.get("/").text).split('aria-label="Main">', 1)[1].split("</nav>", 1)[0]
    assert [_text(a) for a in re.findall(r"<a [^>]*>.*?</a>", home)] == [
        "Jobs",
        "Check a job",
        "Applications",
        "Prep",
    ]


def test_top_bar_meter_for_guests_and_account_menu_when_signed_in(env):  # noqa: F811
    from joblens.auth import store as auth_store
    from joblens.trial import GUEST_DAILY_LIMIT, record_guest_trial

    client, pid = env
    feed = client.get(f"/p/{pid}/feed").text
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))
    bar = _header(client.get(f"/jobs/{job_id}").text)
    meter = re.search(r'<p class="meter">.*?</p>', bar, re.S).group(0)
    assert _meter_reading(meter) == "●" * GUEST_DAILY_LIMIT + f" {GUEST_DAILY_LIMIT} left today"

    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, client.cookies.get("jl_sid"))
    record_guest_trial(conn, "deep_check", sid, "testclient")
    bar = _header(client.get(f"/jobs/{job_id}").text)
    assert _meter_reading(re.search(r'<p class="meter">.*?</p>', bar, re.S).group(0)) == "●●○ 2 left today"
    assert "Sign in</a>" in bar

    conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (42, 'fictional@example.com')")
    conn.execute("UPDATE sessions SET user_id = 42 WHERE id = ?", (sid,))
    bar = _header(client.get(f"/jobs/{job_id}").text)
    assert 'class="meter"' not in bar and "Sign in</a>" not in bar  # signed in: unlimited, no meter
    acct = bar.split('<details class="acct">', 1)[1].split("</details>", 1)[0]
    # D12 (spec §7): the account button carries the user's initial and the menu opens /account
    assert '<summary class="icon-btn acct-btn" aria-label="Account">' in acct
    assert '<span class="acct-initial" aria-hidden="true">F</span>' in acct
    assert '<a href="/account">Account</a>' in acct
    assert re.search(
        r'<form method="post" action="/auth/logout">\s*<button [^>]*type="submit">Sign out</button>', acct
    )


def test_shell_has_no_inline_script_or_event_handler(plain):  # noqa: F811
    """CSP script-src 'self': the menu is a <details>, the popovers are CSS; app.js only adds Esc and clamping."""
    html = plain.get("/check").text
    assert not re.search(r"<script(?![^>]*\bsrc=)(?![^>]*application/ld\+json)[^>]*>", html)
    assert not re.search(r"\son[a-z]+=", html)


# ------------------------------------------------------------------------------------------------ demo strip, footer


def test_demo_strip_is_one_line_with_long_and_short_copy(plain):  # noqa: F811
    html = plain.get("/demo", follow_redirects=True).text
    strip = html.split('<div class="demo-strip demo-banner" role="note" aria-label="Demo">', 1)[1].split(
        "</div></div>", 1
    )[0]
    assert "<b>Demo</b>" in strip
    assert (
        '<span class="long"> with a fictional resume: Alex Rivera, product manager. It expires in 24 hours.</span>'
        in strip
    )
    assert '<span class="short"> · fictional resume, Alex Rivera</span>' in strip
    assert '<a href="/start">Upload yours</a>' in strip
    foot = _footer(html)
    assert '<p class="footer-sample">Sample: every person, job and number here is fictional.</p>' in foot


def test_footer_is_the_paper_footer_with_the_22px_lockup_and_five_links(plain):  # noqa: F811
    foot = _footer(plain.get("/privacy").text)
    assert re.search(
        r'<a class="lockup" href="/" aria-label="JobLens home"><svg class="brand-mark"[^>]*width="22"', foot
    )
    links = re.findall(r'<a href="([^"]+)">([^<]+)</a>', foot.split('<nav aria-label="Footer">', 1)[1])
    assert links[:5] == [
        ("/#how", "How the score works"),
        ("/check", "Check a job"),
        ("/connect", "Add jobs"),
        ("/privacy", "Privacy"),
        ("/terms", "Terms"),
    ]
    assert "footer-sample" not in foot  # no sample line off the demo


def test_stylesheet_carries_the_v2_shell_components():
    css = (STATIC / "app.css").read_text()
    for selector in (
        ".topbar {",
        ".lockup {",
        '.topnav a[aria-current="page"]',
        ".menu-m {",
        ".menu-sheet {",
        ".acct {",
        ".icon-btn {",
        ".btn-quiet {",
        ".fchip:has(input:checked)",  # filter chips (RA-7); D11 removed the unused .chip[aria-pressed] copy
        ".meter .dots i.used",
        ".tok {",
        ".pop {",
        ".v.v-strong {",  # scoped to the verdict mark (wave-1 fix I1)
        ".onescore {",
        ".sbar-cap {",
        ".demo-strip {",
        ".footer {",
    ):
        assert selector in css, selector
    assert re.search(r"\.topbar \{[^}]*position: sticky", css)
    assert re.search(
        r"@media \(max-width: 860px\) \{[^@]*\.topnav \{ display: none; \}[^@]*\.menu-m \{ display: block; \}",
        css,
    )
    assert ".subnav" not in css  # the scrolling subnav is gone; phones get the Menu disclosure


def test_app_js_closes_popovers_and_menus_on_escape_and_clamps_popovers():
    js = (STATIC / "app.js").read_text()
    assert '"Escape"' in js and "details.menu-m[open]" in js and "details.acct[open]" in js
    assert ".tok-wrap" in js and "getBoundingClientRect" in js and "innerWidth" in js
    assert "enhanceSubnav" not in js
