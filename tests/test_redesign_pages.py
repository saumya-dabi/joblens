"""Redesign wave 2b (DESIGN.md surfaces): upload, profile, saved, tracker, connect, privacy, terms, delete and the 404
page keep their hooks and carry the v2 markup: the paper band and ink strip on connect, the Read-mode column on legal
pages, five stage columns (no tabs) on the tracker, the 404 as a heading and links, the ink delete action named by
its consequence. Fictional data only (the synthetic index from test_match_retrieve)."""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture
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
    """v2 contract (DESIGN.md Forms, RA-15): the native file input sits inside `label.btn.btn-primary` "Upload your
    resume" (the only primary on the page), keyboard- and screen-reader-operable (a real input, described by the
    fine print and the error), with the sample link beside it."""
    main = _main(plain.get("/start").text)
    assert 'class="upload panel"' in main and 'id="upload-form"' in main
    label = re.search(r'<label class="btn btn-primary[^"]*"[^>]*>(.*?)</label>', main, re.S)
    assert label, "the upload button is a label.btn.btn-primary"
    assert "Upload your resume" in label.group(1)
    inp = re.search(r"<input[^>]*type=\"file\"[^>]*>", label.group(1), re.S)
    assert inp and 'id="resume-file"' in inp.group(0) and 'name="file"' in inp.group(0)
    assert 'aria-describedby="file-hint upload-error"' in inp.group(0)
    assert "PDF, DOCX or TXT up to 5 MB" in main
    assert 'id="use-llm"' in main
    assert main.count("btn-primary") == 1  # one primary per view
    assert re.search(r'class="upload-foot">.*?href="/demo"', main, re.S)
    assert not re.search(r"\son[a-z]+=", main)  # CSP: no inline handlers


def test_start_error_names_the_fix(plain):  # noqa: F811
    """DESIGN.md Forms: an upload error names the problem and the recovery, and marks the input invalid."""
    r = plain.post("/start", files={"file": ("cv.txt", b"", "text/plain")}, data={"use_llm": "0"})
    main = _main(r.text)
    err = re.search(r'id="upload-error"[^>]*>(.*?)</', main, re.S).group(1)
    assert "Upload a PDF, DOCX or TXT" in err, err
    assert re.search(r'<input[^>]*id="resume-file"[^>]*aria-invalid="true"', main, re.S)


def _described_ids(html: str) -> list[tuple[str, list[str]]]:
    out = []
    for m in re.finditer(r"<(input|select|textarea)\b[^>]*>", html, re.S):
        tag = m.group(0)
        if 'type="hidden"' in tag or 'type="checkbox"' in tag:
            continue
        cid = re.search(r'id="([^"]+)"', tag)
        d = re.search(r'aria-describedby="([^"]*)"', tag)
        out.append((cid.group(1) if cid else tag[:60], d.group(1).split() if d else []))
    return out


def test_profile_page_keeps_the_form_and_uses_the_page_head(env):  # noqa: F811
    """v2 contract (DESIGN.md Forms, RA-15): label above, help below, linked by a real aria-describedby on every
    control (not CSS order alone); with errors, the error id joins it and the field is aria-invalid."""
    client, pid = env
    main = _main(client.get(f"/p/{pid}").text)
    assert 'class="pagehead"' in main and 'id="profile-form"' in main
    assert 'class="panel-title">From your resume' in main and 'class="savebar"' in main
    controls = _described_ids(main)
    assert len(controls) >= 12
    for cid, ids in controls:
        assert ids, f"{cid} has no aria-describedby"
        for i in ids:
            assert f'id="{i}"' in main, (cid, i)
            if i.startswith("h-"):  # help sits below its control
                assert main.index(f'id="{cid}"') < main.index(f'id="{i}"'), (cid, i)
    for legend in ("Levels you want", "Job types"):
        fs = re.search(rf'<fieldset class="field"([^>]*)>\s*<legend>{legend}</legend>', main)
        assert fs and "aria-describedby=" in fs.group(1), legend
    bad = client.post(
        f"/p/{pid}",
        data={"titles": "Backend Engineer", "skills": "Python", "total_years": "999", "salary_floor": "abc"},
    )
    page = _main(bad.text)
    for name in ("total_years", "salary_floor"):
        ctl = re.search(rf'<input[^>]*id="f-{name}"[^>]*>', page, re.S).group(0)
        assert 'aria-invalid="true"' in ctl and f"e-{name}" in ctl, name
        assert f'id="e-{name}"' in page


def test_saved_rows_and_empty_states(env, plain):  # noqa: F811
    """v2 contract (DESIGN.md Saved + Empty states, RA-15/RA-22): the DESIGN.md empty state; a saved job is a
    compact card (the shared score() block, title link, company · place, meta, at most one evidence line) with a
    stage select; every control is a real <button>/<select>, never aria-pressed on a link."""
    assert "Sign in to save jobs" in _main(
        plain.get("/saved").text
    )  # activation R4: no session asks to sign in
    client, pid = env
    empty = _main(client.get("/saved").text)
    assert re.search(r'<h2 class="[^"]*" id="saved-empty-h">Nothing saved yet\.</h2>', empty)
    assert "Save a job with the bookmark on any card." in empty
    assert f'href="/p/{pid}/feed">Go to your feed</a>' in empty
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    page = _main(client.get("/saved").text)
    card = re.search(rf'<li class="scard[^"]*" id="saved-row-{job_id}">(.*?)</li>', page, re.S)
    assert card, "a saved job is a compact card"
    c = card.group(1)
    assert 'class="onescore"' in c and 'class="onescore-state is-estimate"' in c  # the shared score() macro
    assert f'href="/jobs/{job_id}?p={pid}"' in c
    assert 'class="job-co"' in c and 'class="meta"' in c
    assert c.count('<p class="line') <= 1
    assert f'<label for="ss-{job_id}">Stage</label>' in c and f'<select id="ss-{job_id}" name="status"' in c
    assert not re.search(r"<a\b[^>]*aria-pressed", page)
    assert re.search(r'<button class="btn-link[^"]*" type="submit">.*?Remove', c, re.S)
    assert re.search(r'class="saved-count"><strong>1</strong> job,', page)
    at_offer = _main(client.get("/saved", params={"status": "offer"}).text)
    assert "No jobs at Offer" in at_offer and 'aria-current="page">Offer' in at_offer


def test_save_control_is_a_button_and_a_text_save_on_the_job_page(env):  # noqa: F811
    """RA-22: the save/unsave control is a real <button> (never aria-pressed on a link); the job page uses the
    DESIGN.md text "Save" secondary button, not the icon toggle."""
    client, pid = env
    job_id = _first_job_id(client, pid)
    job = _main(client.get(f"/jobs/{job_id}?p={pid}").text)
    form = re.search(
        rf'<form class="save-form[^"]*" method="post" action="/saved/{job_id}".*?</form>', job, re.S
    )
    assert form and re.search(r'<button class="btn btn-secondary[^"]*"[^>]*>\s*Save\s*<', form.group(0)), form
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    client.patch(f"/tracker/{job_id}", data={"status": "applied"})
    feed = client.get(f"/p/{pid}/feed").text
    job2 = client.get(f"/jobs/{job_id}?p={pid}").text
    for html in (feed, job2):
        assert not re.search(r"<a\b[^>]*aria-pressed", html)
    # past Saved it is not a toggle (unsaving would drop the stage): a plain link to Applications (DR-043)
    assert re.search(r'<a class="btn btn-secondary btn-saved" href="/applications">Saved · Applied', job2)


def test_tracker_has_five_columns_no_tabs_and_announces_moves(env):  # noqa: F811
    """v2 contract (DESIGN.md Tracker, RA-15): the DESIGN.md empty state; five stage columns (a stage-grouped list
    below 1061 px, no tabs); each card moves by a labelled select or its Move button, and the move is announced in the
    page's polite live region."""
    client, pid = env
    empty_html = client.get("/tracker").text
    empty = _main(empty_html)
    assert re.search(r'<h2 class="[^"]*" id="tracker-empty-h">No applications tracked yet\.</h2>', empty)
    assert "Move a saved job to Applied when you apply." in empty
    assert re.search(r'<div id="announcer"[^>]*aria-live="polite"', empty_html)
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/tracker"})
    page = _main(client.get("/tracker").text)
    assert "stagetabs" not in page and 'name="stage-tab"' not in page
    for s in STAGES:
        assert f'class="col col-{s}"' in page
    assert "Nothing in Interview yet." in page
    assert re.search(r'class="col-count" aria-label="1 job">1<', page)
    assert f'<label class="visually-hidden" for="st-{job_id}">Stage for' in page
    assert re.search(r'<button class="btn btn-secondary btn-sm js-hide" type="submit">Move', page)
    moved = client.patch(
        f"/tracker/{job_id}", data={"status": "interview"}, headers={**HX, "HX-Target": "board"}
    )
    assert moved.status_code == 200 and 'id="announcer"' in moved.text and "Moved to Interview." in moved.text
    assert "data-autofocus" in moved.text and "Interview just now" in moved.text


def test_connect_opens_with_the_paper_band_and_ink_strip(plain):  # noqa: F811
    """v2 contract (DESIGN.md Persuade rules, RA-25): the top band is paper with one big sentence-case headline and an
    ink strip carrying the password promise; below it Gmail alerts, the extension, paste-a-link, alert import."""
    main = _main(plain.get("/connect").text)
    band = main.split('<section class="connect-band"', 1)[1].split("</section>", 1)[0]
    assert (
        '<h1 class="display" id="connect-h">Add jobs from anywhere to your ranked list.</h1>' in band
    )  # DR-048
    ink = band.split('<div class="connect-ink">', 1)[1]
    assert "JobLens never asks for a platform password" in ink
    assert main.count("<h1") == 1 and 'id="connect"' in main and 'id="providers"' in main
    for anchor in ('id="signin"', 'id="extension"', 'id="paste"', 'id="alerts"'):
        assert anchor in main, anchor


def test_connect_states_demo_does_not_move_to_account(plain):  # noqa: F811
    main = _main(plain.get("/connect").text)
    assert "The demo resume does not" in main


def test_legal_pages_are_read_mode(plain, chrome, tmp_path):  # noqa: F811
    """v2 contract (DESIGN.md Read mode, RA-25/RA-17): measured in a browser, not a CSS substring: one column no
    wider than 68ch of its own font, an h2 per section, a real last-updated date."""
    from tests.test_redesign_feed_cards import page_file, show

    for path in ("/privacy", "/terms"):
        html = plain.get(path).text
        main = _main(html)
        assert '<article class="wrap prose">' in main and 'class="lede"' in main, path
        updated = {"/privacy": '"2026-11-05">5 November 2026', "/terms": '"2026-11-02">2 November 2026'}[path]
        assert f'<p class="last-updated">Last updated <time datetime={updated}</time></p>' in main, path
        assert main.count("<h2") >= 4, path
        show(chrome, page_file(html, tmp_path, path.strip("/") + ".html"), 1440, 900, mobile=False)
        m = chrome.eval("""(() => {
          const a = document.querySelector('main article.prose');
          const probe = document.createElement('div');  // 68ch in the column's own font, as CSS resolves it
          probe.style.cssText = 'position:absolute;visibility:hidden;width:68ch;height:1px';
          a.appendChild(probe);
          const ch68 = probe.getBoundingClientRect().width; probe.remove();
          const kids = [...a.children].map(k => k.getBoundingClientRect());
          const cs = getComputedStyle(a);
          return {w: a.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), ch68, left: Math.min(...kids.map(r => r.left)),
                  right: Math.max(...kids.map(r => r.right)), h2: a.querySelectorAll(':scope > h2').length};
        })()""")
        assert m["ch68"] * 0.9 <= m["w"] <= m["ch68"] + 1, (path, m)  # one 68ch content column at 1440
        assert m["right"] - m["left"] <= m["ch68"] + 1, (path, m)
        assert m["h2"] >= 4, (path, m)
    privacy = _main(plain.get("/privacy").text)
    promises = privacy.split('<ul class="promises promises-read">', 1)[1].split("</ul>", 1)[0]
    assert promises.count("<li>") == 4 and 'href="/delete"' in promises
    terms = _main(plain.get("/terms").text)
    assert "https://www.linkedin.com/company/getjoblens" in terms


def test_delete_is_one_panel_with_an_ink_action_naming_the_consequence(env, plain, chrome, tmp_path):  # noqa: F811
    """v2 contract (DESIGN.md Buttons, RP-2 wave 4; was `..._with_a_gap_coloured_action`): one panel names what goes;
    the action is the page's one ink primary, labelled with the consequence ("Delete everything now"), never a verdict
    colour (gap means a missing requirement, not danger) and no "danger" class; "Keep my data" is the quiet way out.
    With no session there is nothing to delete and no primary at all."""
    from tests.test_redesign_feed_cards import page_file, show

    client, _pid = env
    html = client.get("/delete").text
    main = _main(html)
    assert (
        main.count('class="panel') == 1
        and 'class="panel delete-panel"' in main
        and 'class="delete-what"' in main
    )
    assert re.search(
        r'<button class="btn btn-primary btn-lg" type="submit">.*?Delete everything now</button>', main, re.S
    )
    assert main.count("btn-primary") == 1 and "danger" not in main
    assert re.search(r'<a class="btn btn-quiet btn-lg" href="/">Keep my data</a>', main)
    assert '<h1 class="h1">Delete my data</h1>' in main and "There is no undo." in main
    show(chrome, page_file(html, tmp_path, "delete.html"), 390, 844, mobile=True)
    c = chrome.eval("""(() => { const b = document.querySelector('.delete-form .btn-primary');
      const cs = getComputedStyle(b); return {bg: cs.backgroundColor, fg: cs.color, h: b.getBoundingClientRect().height,
      w: document.documentElement.scrollWidth}; })()""")
    assert c["bg"] == "rgb(76, 63, 224)" and c["fg"] == "rgb(255, 255, 255)", (
        c
    )  # lens violet (DR-042), not the gap red
    assert c["h"] >= 44 and c["w"] <= 390, c
    nothing = _main(plain.get("/delete").text)
    assert (
        "nothing to delete" in nothing
        and "btn-primary" not in nothing
        and "Delete everything now" not in nothing
    )


def test_404_is_a_heading_and_links(env, plain):  # noqa: F811
    """v2 contract (DESIGN.md states; was `test_404_is_the_mini_chart_with_one_home_button`): "This page isn't here",
    one sentence, then links (Your ranked jobs when this browser has a profile, else the sample; Upload a resume; How
    the score works). No mini chart, no big status code, no buttons beyond the links; noindex; home via the lockup."""
    r = plain.get("/no-such-page")
    main = unescape(_main(r.text))  # Jinja escapes the apostrophe in the title
    assert r.status_code == 404 and '<meta name="robots" content="noindex">' in r.text
    assert '<h1 class="h1" id="error-h">This page isn\'t here</h1>' in main
    nav = re.search(r'<nav class="state-links" aria-label="Places to go instead">(.*?)</nav>', main, re.S)
    assert nav, main
    links = re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', nav.group(1))
    assert links == [
        ("/demo", "Try with a sample resume"),
        ("/start", "Upload a resume"),
        ("/check", "Check a job"),  # v3 (audit E1): a fourth real destination
        ("/#how", "How the score works"),
    ]
    assert "chartmini" not in main and "isn't on the chart" not in main and ">404<" not in main
    assert 'class="btn' not in main
    client, pid = env
    mine = unescape(_main(client.get("/no-such-page").text))
    links = re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', mine.split('class="state-links"', 1)[1])
    assert links[0] == (f"/p/{pid}/feed", "Your ranked jobs") and len(links) == 4


def test_job_page_shows_the_free_check_meter(env):  # noqa: F811
    from joblens.auth import store as auth_store
    from joblens.trial import GUEST_DAILY_LIMIT, record_guest_trial

    client, pid = env
    job_id = _first_job_id(client, pid)
    html = client.get(f"/jobs/{job_id}?p={pid}").text
    bar = html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert '<p class="meter">' in bar  # v2 meter (Plan D, D2): one label, filled dot = a check left
    assert f"{GUEST_DAILY_LIMIT} of {GUEST_DAILY_LIMIT} free fit checks left today" in bar
    assert f"{GUEST_DAILY_LIMIT} of {GUEST_DAILY_LIMIT} left." in _main(html)  # the side panel counts too

    conn = client.app.state.db
    sid = auth_store.session_for_token(conn, client.cookies.get("jl_sid"))
    record_guest_trial(conn, "deep_check", sid, "testclient")
    assert (
        f"{GUEST_DAILY_LIMIT - 1} of {GUEST_DAILY_LIMIT} free fit checks left today"
        in client.get(f"/jobs/{job_id}").text
    )

    conn.execute("INSERT OR IGNORE INTO users(id, email) VALUES (42, 'fictional@example.com')")
    conn.execute("UPDATE sessions SET user_id = 42 WHERE id = ?", (sid,))
    signed_in = client.get(f"/jobs/{job_id}").text
    assert 'class="meter"' not in signed_in and "free fit checks left today" not in signed_in  # v2: no meter


# DESIGN.md v2 front matter: the "Cited" palette, defined once in app.css's first :root block (Plan D, Task D1).
V2_TOKENS = {  # DR-042 "Loupe" values (were the DESIGN.md v2 "Cited" values)
    "--paper": "#ffffff",
    "--ground": "#f1f2fa",
    "--ink": "#17163a",
    "--ink-2": "#43456a",
    "--ink-3": "#5b5e80",
    "--rule": "#e3e4f0",
    "--rule-strong": "#8587a8",
    "--lens": "#4c3fe0",
    "--lens-deep": "#3a2fb8",
    "--lens-tint": "#ece9ff",
    "--strong": "#0b6b61",
    "--strong-tint": "#e2f3f1",
    "--partial": "#5c6278",
    "--partial-tint": "#eef0f5",
    "--gap": "#b0391a",
    "--gap-ink": "#8f2e14",
    "--gap-tint": "#fdeee8",
    "--brand-ink": "#0f1419",
    "--brand-amber": "#ffb000",
    "--on-ink": "#ffffff",
    "--on-ink-2": "#d9d8ff",
    "--field": "#1e1a5c",
    "--sky": "#c9e3ff",
}
LEGACY_ALIASES = (
    "--room", "--chart", "--lamp", "--lit", "--rule-2", "--duo-red", "--duo-green", "--font-display", "--hl",
    "--strong-ink", "--strong-bg", "--partial-ink", "--partial-bg", "--gap-bg", "--c-title", "--t-xs", "--r",
    "--shadow-card", "--wrap", "--ease-out",
)  # fmt: skip


def test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls():
    """v2 contract, strict again (Plan D, RA-24 part, audit Batch 4): DESIGN.md v2 tokens in the first :root block
    and no transition aliases anywhere: the v1 component variables (--room, --chart, --lamp, --lit, --rule-2, the
    duochrome pair, ...) are neither defined nor read in app.css or fit.css, and the old palette's colours are gone.
    The tracker is five columns at >= 1061 px and a stage-grouped list below (DESIGN.md), so no tab rules remain."""
    css = CSS.read_text()
    fit = FIT_CSS.read_text()
    assert not re.search(r"https?://", css)
    root = re.search(r":root\s*{(.*?)}", css, re.S)
    assert root, "app.css opens with the v2 :root token block"
    for name, value in V2_TOKENS.items():
        assert re.search(rf"{name}:\s*{value};", root.group(1), re.I), name
    assert "transition aliases" not in css
    for sheet, text in (("app.css", css), ("fit.css", fit)):
        for legacy in LEGACY_ALIASES:
            assert not re.search(rf"{legacy}(?![\w-])\s*[:)]", text), f"{sheet}: {legacy}"
        assert not re.search(
            r"var\(--(card|paper-2|accent|mark|font-body|radius|radius-sm|shadow|room[\w-]*|lit[\w-]*|c-[\w-]+|t-[\w-]+)\)",
            text,
        ), sheet
    for old in ("#ffd23f", "#f05a4f", "#46b873", "#c42b2b", "#17784a", "optician", 'atkinson hyperlegible"'):
        assert old not in css.lower(), old  # lamp yellow, duochrome, the v1 faces: gone
    assert "stage-tab" not in css and ".stagetabs" not in css
    board = re.search(r"@media \(min-width: 1061px\)\s*{[^@]*?\.board\s*{([^}]*)}", css, re.S)
    assert board and "repeat(5" in board.group(1), "five stage columns at >= 1061 px"
    for gone in (
        ".empty-state",
        ".error-code",
        ".hero-actions",
        ".page-head-row",
        ".count-pill",
        ".dropzone",
    ):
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


def test_saved_card_is_one_compact_row_under_the_budget(env, chrome, tmp_path):  # noqa: F811
    """Pre-sign-off V-4 (DESIGN.md Saved, RA-15 rest): the stage select saves on change (its Move button is the
    no-script fallback, js-hide as on the tracker), the note sits behind a <details>, Remove shares the row, the meta
    says "Updated ..." without repeating the stage, and a card is <= 240 px at 390 (feed-card size). Keyboard: the
    select, the note summary and Remove are focusable, in that order."""
    from tests.test_redesign_feed_cards import page_file, show

    client, pid = env
    job_id = _first_job_id(client, pid)
    client.post(f"/saved/{job_id}", data={"next": "/saved"})
    client.patch(
        f"/tracker/{job_id}", data={"status": "interview", "note": "Recruiter call on Friday (fictional)."}
    )
    html = client.get("/saved").text
    c = re.search(rf'<li class="scard[^"]*" id="saved-row-{job_id}">(.*?)</li>', _main(html), re.S).group(1)
    stage = re.search(r'<form class="scard-stage"[^>]*>', c).group(0)
    assert 'hx-trigger="change"' in stage and f'hx-patch="/tracker/{job_id}"' in stage
    assert re.search(r'<button class="btn btn-secondary btn-sm js-hide" type="submit">Move', c)
    assert re.search(
        r'<details class="step-edit scard-note"[^>]*>\s*<summary>Notes<span class="visually-hidden">: edit the note',
        c,
    )
    assert "Save changes" not in c
    meta = re.search(r'<p class="meta">(.*?)</p>', c, re.S).group(1)
    assert "Moved to Interview just now" in meta and "Updated " not in meta  # DR-046: when the stage moved
    # the htmx swap of a stage change puts focus back on the select
    row = client.patch(
        f"/tracker/{job_id}",
        data={"status": "offer"},
        headers={"HX-Request": "true", "HX-Target": f"saved-row-{job_id}"},
    )
    assert re.search(rf'<select id="ss-{job_id}" name="status" data-autofocus>', row.text)
    f = page_file(html, tmp_path, "saved-390.html")
    for w, h in ((390, 844), (1440, 900)):
        show(chrome, f, w, h, mobile=w < 600, touch=w < 600)
        m = chrome.eval("""(() => {
          document.documentElement.classList.add('js');
          const card = document.querySelector('.scard');
          const order = [...card.querySelectorAll('select, summary, button:not(.js-hide), a[href]')].filter(e => e.checkVisibility())
            .map(e => e.tagName.toLowerCase() + (e.className ? '.' + e.className.split(' ')[0] : ''));
          const bar = card.querySelector('.scard-bar').getBoundingClientRect();
          const tops = [...card.querySelectorAll('.scard-stage select, .scard-note summary, .scard-remove button')]
            .map(e => Math.round(e.getBoundingClientRect().top));
          return {h: card.getBoundingClientRect().height, order, bar: bar.height, tops,
                  noteOpen: card.querySelector('.scard-note').open};
        })()""")
        assert m["h"] <= 240, (w, m)
        assert max(m["tops"]) - min(m["tops"]) <= 4, (w, m)  # stage, note and Remove share one row
        assert not m["noteOpen"]
        assert [o for o in m["order"] if not o.startswith("a")][-3:] == [
            "select",
            "summary",
            "button.btn-link",
        ], m
