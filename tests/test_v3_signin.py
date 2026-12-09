"""v3 lane A (spec "The sign-in popup", rulings R1 and R2): one sign-in dialog for guests, opened only by a click on a
Sign in link or button, with a real `/signin?next=...` page behind every such link (the no-JS fallback).

- base.html renders `<dialog id="signin-dialog">` once for guests (never for a signed-in user, never `open`).
- Every Sign in link is `<a href="/signin?next=<this page>" data-signin ...>`; app.js turns the click into
  `showModal()` (event delegation on document, so HTMX-swapped buttons work) and nothing else ever opens it: no
  HX-Trigger, no timer, no load or scroll opener.
- The dialog lists Google, GitHub, LinkedIn in PROVIDERS order as "Continue with X" links to
  `/auth/login/{id}?next=<path>`; a provider without keys shows the disabled "Coming soon" form.
- The moments that already ask (deep-check limit bar, the spent-quota block, the fit report's offer, the first-save
  note, the returning-user notes, /saved's note, the job page meter box, the landing close band) carry ONE Sign in
  link each instead of per-provider buttons.

Fictional people and jobs only.
"""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.profile import store
from joblens.trial import GUEST_DAILY_LIMIT, record_guest_trial
from joblens.web import stats as web_stats
from tests.test_account_page import _client, sign_in_as
from tests.test_match_retrieve import FakeEmbedder, make_db
from tests.test_web_pages import PREFS, PROFILE

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "joblens" / "web" / "static"
HX = {"HX-Request": "true"}
KEYS = {
    "JOBLENS_GOOGLE_CLIENT_ID": "fake-google-client-id", "JOBLENS_GOOGLE_CLIENT_SECRET": "fake-google-secret",
    "JOBLENS_GITHUB_CLIENT_ID": "fake-github-client-id", "JOBLENS_GITHUB_CLIENT_SECRET": "fake-github-secret",
    "JOBLENS_LINKEDIN_CLIENT_ID": "fake-linkedin-client-id", "JOBLENS_LINKEDIN_CLIENT_SECRET": "fake-linkedin-secret",
}  # fmt: skip
SIGN_IN_TEXT = re.compile(r"^\s*sign(ing)? in\b", re.I)


@pytest.fixture
def guest(tmp_path, monkeypatch):
    """A synthetic index, all three providers configured, and a guest session that owns a profile."""
    db = tmp_path / "signin.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    web_stats.clear()
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/",
        JOBLENS_DB_PATH=db,
        JOBLENS_LLM_ENABLED=False,
        **KEYS,
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        conn = client.app.state.db
        token, sid = store.new_guest_session(conn)
        pid = store.insert_profile(conn, sid, "f" * 64, PROFILE, PREFS, "disabled")
        client.cookies.set("jl_sid", token)
        yield client, pid, sid
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


def _header(html: str) -> str:
    return html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]


def _dialog(html: str) -> str:
    m = re.search(r'<dialog id="signin-dialog".*?</dialog>', html, re.S)
    return m.group(0) if m else ""


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _links(html: str) -> list[tuple[str, str]]:
    """(attributes, visible text) of every <a> in `html`."""
    return [(attrs, _text(inner)) for attrs, inner in re.findall(r"<a\b([^>]*)>(.*?)</a>", html, re.S)]


def _first_job_id(client, pid: int) -> int:
    return int(re.search(r'href="/jobs/(\d+)\?p=', client.get(f"/p/{pid}/feed").text).group(1))


def _spend(client, sid: str) -> None:
    for _ in range(GUEST_DAILY_LIMIT):
        record_guest_trial(client.app.state.db, "deep_check", sid, "testclient")


def _deep_bar(html: str) -> str:
    m = re.search(r'<section id="deep-check".*?</section>', html, re.S)
    assert m, "the deep-check bar"
    return m.group(0)


# ------------------------------------------------------------------------------------------------ the trigger


def test_topbar_sign_in_opens_the_popup_and_works_without_js(tmp_path):
    with _client(tmp_path) as c:
        html = c.get("/privacy").text
    bar = _header(html)
    assert (
        '<a class="btn btn-secondary btn-signin" href="/signin?next=/privacy" data-signin>Sign in</a>' in bar
    )
    assert len(re.findall(r"<dialog\b", html)) == 1
    opening = re.search(r'<dialog id="signin-dialog"[^>]*>', html).group(0)
    assert 'aria-labelledby="signin-h"' in opening and 'class="signin-dialog"' in opening
    assert html.count('id="signin-h"') == 1
    # the footer offers it too (spec Shell), as a plain link that works without JS
    footer = html.split('<footer class="footer">', 1)[1].split("</footer>", 1)[0]
    assert '<a href="/signin?next=/privacy" data-signin>Sign in</a>' in footer


def test_dialog_lists_every_provider_with_next(tmp_path):
    with _client(tmp_path, providers=("google", "github", "linkedin")) as c:
        dlg = _dialog(c.get("/privacy").text)
    assert dlg, "the dialog"
    links = [(a, t) for a, t in _links(dlg) if "/auth/login/" in a]
    assert [re.search(r'href="([^"]+)"', a).group(1) for a, _t in links] == [
        "/auth/login/google?next=/privacy",
        "/auth/login/github?next=/privacy",
        "/auth/login/linkedin?next=/privacy",
    ]
    assert [t for _a, t in links] == [
        "Continue with Google",
        "Continue with GitHub",
        "Continue with LinkedIn",
    ]
    assert 'class="btn btn-provider btn-google"' in links[0][0]  # Google's branding: its own white button
    assert '<h2 id="signin-h" class="signin-h">Sign in to JobLens</h2>' in dlg
    text = _text(dlg)
    for line in (
        "Keep your feed, saves and tracker, and get unlimited fit checks. Free.",
        "What you did as a guest moves into your account.",
        "We get your name and email. Never a password, never your inbox.",
        "One click deletes everything.",
        "Adding your job-alert emails is separate and optional",
    ):
        assert line in text, line
    assert 'aria-label="Close"' in dlg and '<form method="dialog"' in dlg
    assert '<p class="signin-reason" hidden></p>' in dlg
    for reason in ("save", "limit", "keep"):
        assert f'data-copy-{reason}="' in dlg, reason
    with _client(tmp_path / "two", providers=("google", "github")) as c:
        dlg = _dialog(c.get("/privacy").text)
    assert "/auth/login/linkedin" not in dlg  # no dead button
    soon = re.search(
        r'<span class="btn btn-provider btn-linkedin btn-soon" aria-disabled="true">(.*?)</span>\s*</li>',
        dlg,
        re.S,
    )
    assert soon and "Continue with LinkedIn" in _text(soon.group(1)) and "Coming soon" in _text(soon.group(1))


def test_signed_in_pages_have_no_dialog(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c)
        html = c.get("/privacy").text
        assert "signin-dialog" not in html
        assert "/signin" not in _header(html)
        r = c.get("/signin?next=/privacy", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/account"


def test_signin_page_without_js(tmp_path):
    with _client(tmp_path, providers=("google", "github", "linkedin")) as c:
        r = c.get("/signin?next=/jobs/sample")
        assert r.status_code == 200
        html = r.text
        assert '<meta name="robots" content="noindex">' in html
        main = html.split('<main id="main"', 1)[1].split("</main>", 1)[0]
        assert '<h1 id="signin-h" class="signin-h">Sign in to JobLens</h1>' in main
        for pid in ("google", "github", "linkedin"):
            assert f'href="/auth/login/{pid}?next=/jobs/sample"' in main, pid
        assert "<dialog" not in html and html.count('id="signin-h"') == 1  # the page is the dialog's body
        for bad in (
            "//evil.com",
            "https://evil.com/x",
            "/\\evil.com",
            "javascript:alert(1)",
            "/signin",
            "/signin?next=/privacy",
        ):
            page = c.get("/signin", params={"next": bad}).text
            assert 'href="/auth/login/google?next=/"' in page, bad
            main_html = page.split('<main id="main"', 1)[1].split("</main>", 1)[0]
            assert "evil" not in main_html and "javascript" not in main_html, bad
        assert 'href="/auth/login/github?next=/"' in c.get("/signin").text  # no next: home
        # /signin offers no Sign in link to itself (top bar or footer): it would only reload the page
        assert 'class="btn btn-secondary btn-signin"' not in html
        assert 'href="/signin' not in html and "data-signin" not in html


def test_signin_next_keeps_the_query_and_the_account_redirect_points_at_signin(tmp_path):
    with _client(tmp_path) as c:
        # an OAuth callback's query (code, state) is never echoed into a Sign in link
        page = c.get("/auth/callback/google?code=fake-code-xyz&state=fake-state-xyz").text
        assert "fake-code-xyz" not in page and "fake-state-xyz" not in page
        bar = _header(c.get("/applications?view=list&status=applied").text)
        assert 'href="/signin?next=/applications%3Fview%3Dlist%26status%3Dapplied" data-signin' in bar
        dlg = _dialog(c.get("/applications?view=list&status=applied").text)
        assert 'href="/auth/login/google?next=/applications%3Fview%3Dlist%26status%3Dapplied"' in dlg
        r = c.get("/account", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/signin?next=/account"


# ------------------------------------------------------------------------------------------------ the moments


def _assert_sign_in_links(html: str, where: str) -> None:
    assert 'href="/connect#signin"' not in html, where
    for attrs, text in _links(html):
        href = (re.search(r'href="([^"]*)"', attrs) or [None, ""])[1]
        if SIGN_IN_TEXT.match(text) or href.startswith("/signin"):
            assert re.search(r"\sdata-signin(\s|$|=)", attrs), (where, attrs, text)
            assert href.startswith("/signin?next=/"), (where, href)


def test_no_connect_signin_links_left(guest):
    client, pid, sid = guest
    job_id = _first_job_id(client, pid)
    pages = {
        "/": client.get("/").text,  # the continue bar: "Sign in to keep it"
        "/saved": client.get("/saved").text,
        "/check": client.get("/check").text,
        "/connect": client.get("/connect").text,
        "/privacy": client.get("/privacy").text,
        "feed": client.get(f"/p/{pid}/feed").text,
        "job": client.get(f"/jobs/{job_id}?p={pid}").text,
        "/tracker": client.get("/tracker").text,
    }
    assert "Sign in to keep it" in pages["/"]
    _spend(client, sid)
    pages["limit feed"] = client.get(f"/p/{pid}/feed").text
    pages["limit check"] = client.get("/check").text
    pages["limit job fit"] = client.get(f"/jobs/{job_id}/fit").text
    assert "You've used today's" in unescape(pages["limit feed"])
    for where, html in pages.items():
        _assert_sign_in_links(html, where)
        assert len(re.findall(r'<dialog id="signin-dialog"', html)) == 1, where


def test_limit_bar_has_one_sign_in_button(guest):
    client, pid, sid = guest
    _spend(client, sid)
    bar = _deep_bar(client.get(f"/p/{pid}/feed").text)
    assert "/auth/login/" not in bar
    signins = [(a, t) for a, t in _links(bar) if "data-signin" in a]
    assert len(signins) == 1, signins
    attrs, text = signins[0]
    assert text == "Sign in"
    assert f'href="/signin?next=/p/{pid}/feed"' in attrs and f'data-next="/p/{pid}/feed"' in attrs
    assert 'data-signin-reason="limit"' in attrs


def test_spent_quota_blocks_and_meter_box_open_the_popup(guest):
    client, pid, sid = guest
    job_id = _first_job_id(client, pid)
    meter = (
        client.get(f"/jobs/{job_id}?p={pid}")
        .text.split('class="panel meterbox"', 1)[1]
        .split("</section>", 1)[0]
    )
    link = [a for a, t in _links(meter) if t == "Sign in free for unlimited"]
    assert link and "data-signin" in link[0] and 'href="/signin?next=/jobs/' in link[0]
    _spend(client, sid)
    for path in ("/check", f"/jobs/{job_id}/fit"):
        spent = client.get(path).text.split('<div class="fit-spent">', 1)[1].split("</div>\n</div>", 1)[0]
        assert "/auth/login/" not in spent, path
        (attrs,) = [a for a, _t in _links(spent) if "data-signin" in a]
        assert f'href="/signin?next={path}"' in attrs and 'data-signin-reason="limit"' in attrs, path


def test_fit_report_offer_is_one_sign_in_button():
    from joblens.web.router import templates

    html = templates.env.get_template("partials/fit_report_body.html").render(
        rep={"id": "r1", "job_id": 7, "note": ""}, st="fallback", active=False, fit=None, mv=None, tailoring=None,
        stage2={}, trial_blocked=True, trial_note="You've used today's 3 free fit checks.",
        providers=[{"id": "google", "name": "Google"}, {"id": "github", "name": "GitHub"}], fallback_note="",
        resume_label="your resume", next_url="/fit/r1",
    )  # fmt: skip
    offer = html.split('class="panel state limit fit-trial"', 1)[1].split("</section>", 1)[0]
    assert "/auth/login/" not in offer
    signins = [a for a, _t in _links(offer) if "data-signin" in a]
    assert len(signins) == 1 and 'href="/signin?next=/fit/r1"' in signins[0]
    assert 'data-signin-reason="limit"' in signins[0]


def test_first_save_note_button_opens_the_popup_but_nothing_opens_by_itself(guest):
    client, pid, _sid = guest
    responses = [client.get(f"/p/{pid}/feed")]
    feed = responses[0].text
    job_ids = [int(j) for j in re.findall(r'action="/saved/(\d+)"', feed)][:2]
    nxt = f"/p/{pid}/feed"
    r = client.post(f"/saved/{job_ids[0]}", data={"action": "save", "next": nxt}, headers=HX)
    responses.append(r)
    assert '<div hx-swap-oob="afterbegin:#main">' in r.text
    note = r.text.split('<div hx-swap-oob="afterbegin:#main">', 1)[1]
    (attrs,) = [a for a, t in _links(note) if t == "Sign in"]
    assert "data-signin" in attrs and 'data-signin-reason="save"' in attrs
    assert f'href="/signin?next={nxt}"' in attrs and f'data-next="{nxt}"' in attrs
    responses += [client.get(p) for p in ("/", "/saved", "/tracker", "/privacy", "/check", "/connect")]
    responses.append(client.post(f"/saved/{job_ids[1]}", data={"action": "save", "next": nxt}, headers=HX))
    for resp in responses:
        assert "signin" not in resp.headers.get("hx-trigger", "").lower()
        assert not re.search(r"<dialog\b[^>]*\sopen[\s>=]", resp.text)
    # no server code path can ask the browser to open it either
    for py in (ROOT / "joblens" / "web").glob("*.py"):
        for line in py.read_text(encoding="utf-8").splitlines():
            assert not ("HX-Trigger" in line and "signin" in line.lower()), (py.name, line)


def test_notes_and_saved_note_say_what_is_kept_and_open_the_popup(guest):
    client, pid, _sid = guest
    home = client.get("/").text
    cont = home.split('class="rnote rnote-continue"', 1)[1].split("</div>", 1)[0]
    (attrs,) = [a for a, t in _links(cont) if t == "Sign in to keep it"]
    assert f'href="/signin?next=/p/{pid}/feed"' in attrs and 'data-signin-reason="keep"' in attrs
    saved = client.get("/saved").text
    invite = saved.split('class="rnote rnote-invite"', 1)[1].split("</form>", 1)[0]
    (attrs,) = [a for a, t in _links(invite) if t == "Sign in"]
    assert "data-signin" in attrs and "kept until you delete them" in _text(invite)


def test_connect_card_is_gmail_job_alerts(guest, tmp_path):
    client, _pid, _sid = guest
    main = client.get("/connect").text.split('<main id="main"', 1)[1].split("</main>", 1)[0]
    card = main.split('<li class="connect-row" id="signin">', 1)[1].split(
        '<li class="connect-row" id="extension">', 1
    )[0]
    assert re.search(r'<h2 class="h3"[^>]*>Gmail job alerts</h2>', card)
    assert "/auth/login/" not in card  # the popup lists the providers
    # DR-029: Gmail connect is off by default, so the card asks no one to sign in for Gmail (the top bar still
    # offers Sign in); tests/test_gmail_connect_off.py pins the card with the flag on.
    assert "data-signin" not in card and "Coming soon:" in _text(card)
    assert 'id="gmail-sync"' in card and 'id="providers"' in card  # the signed-in controls stay wired
    with _client(tmp_path / "in") as c:
        sign_in_as(c)
        card = (
            c.get("/connect")
            .text.split('<li class="connect-row" id="signin">', 1)[1]
            .split("</li>\n    <li", 1)[0]
        )
    assert "data-signin" not in card and 'id="gmail-sync"' in card and "Gmail job alerts" in card


# ------------------------------------------------------------------------------------------------ the script


def _block(src: str, start: str, end: str) -> str:
    """The text between the marker comments, without the start marker's own line (it names htmx.onLoad)."""
    return src.split(start, 1)[1].split(end, 1)[0].split("\n", 1)[1]


def test_dialog_js_contract():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    block = _block(js, "/* ===== v3 signin", "/* ===== end v3 signin ===== */")
    assert js.count(".showModal(") == 1 and ".showModal(" in block  # one opener, in this block
    click = block.find('document.addEventListener("click"')
    assert click != -1 and click < block.find(".showModal(")  # delegated on document
    assert "[data-signin]" in block and "closest(" in block
    handler = block[click : block.find(".showModal(")]
    assert "preventDefault()" in handler and 'typeof dlg.showModal === "function"' in handler
    assert 'addEventListener("close"' in block and ".focus()" in block  # focus returns to the opener
    assert "e.target === dlg" in block  # backdrop click closes
    for opener in (
        "setTimeout",
        "setInterval",
        "htmx.onLoad",
        '"htmx:',
        '"scroll"',
        '"load"',
        "requestAnimationFrame",
    ):
        assert opener not in block, opener
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    sheet = _block(css, "/* ===== v3 signin", "/* ===== end v3 signin ===== */")
    assert ".signin-dialog" in sheet and "::backdrop" in sheet
    assert re.search(r"@media \(prefers-reduced-motion: reduce\)[^{]*\{[^}]*\.signin-", sheet)
    assert "html:has(.signin-dialog[open])" in sheet
    assert "#747775" in sheet  # Google's button border (sign-in branding)
    # review fixes: the landing close band's link is on-ink (lens fails AA on ink), and keeps an underline
    assert re.search(r"\.close \.fineprint a \{[^}]*color: var\(--on-ink\)[^}]*underline", sheet)
    assert ".close .fineprint a:hover { color: var(--paper); }" in sheet
    # >= 44 px on touch / phones: the top-bar Sign in, the dialog close and the legal links
    touch = re.search(r"@media \(pointer: coarse\), \(max-width: 600px\) \{(.*?)\n\}", sheet, re.S)
    assert touch, "touch block"
    assert re.search(r"\.btn-signin \{ min-height: 44px; \}", touch.group(1))
    assert re.search(r"\.signin-close \.icon-btn \{ width: 44px; height: 44px; \}", touch.group(1))
    assert re.search(r"\.signin-legal a \{ min-height: 44px;[^}]*\}", touch.group(1))
    assert re.search(r"\.signin-legal a \{ display: inline-flex;[^}]*min-height: 24px;", sheet)
    assert 'a[href^="/signin"]' in block  # a future /signin link without data-signin still opens the popup
    # the /connect fallback never shows a signed-in user the guest "Coming soon" copy
    assert 'document.body.querySelector(".acct")' in js


def test_dialog_legal_links_are_44_px_wide_on_touch():
    """Integration fix: at 390 px the "Terms" link measured 37 x 44; touch targets need 44 px in both directions."""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert re.search(r"\.signin-legal a \{[^}]*min-width:\s*44px", css)


def test_saved_guest_note_only_for_guests(guest, tmp_path):
    """Branch review minor 5: the "Guest saves last 24 hours" note (and its Sign in link) shows to a guest with saves and
    never to a signed-in user."""
    src = (ROOT / "joblens" / "web" / "templates" / "saved.html").read_text(encoding="utf-8")
    note = src.find("Guest saves last 24 hours")
    assert note != -1 and src.rfind("{% if not signed_in", 0, note) > src.rfind("{% endif %}", 0, note)
    # behaviour: a guest with a save sees it; a signed-in user with a save does not
    client, _pid, _sid = guest
    job_id = int(re.search(r'id="job-(\d+)"', client.get(f"/p/{_pid}/feed").text).group(1))
    client.post(f"/saved/{job_id}", headers={"Origin": "https://testserver"})
    assert "Guest saves last 24 hours" in client.get("/saved").text
    with _client(tmp_path) as c:
        sign_in_as(c)
        jid = c.app.state.db.execute("SELECT id FROM jobs ORDER BY id LIMIT 1").fetchone()
        if jid:
            c.post(f"/saved/{jid[0]}", headers={"Origin": "https://testserver"})
        assert "Guest saves last 24 hours" not in c.get("/saved").text
