"""Plan D, Task D13 (spec §7): returning-user flows. One test per flow.

- A signed-in user with a real profile who opens / goes to their feed, which greets them once per visit:
  "Welcome back, {first name}. {N} new matches since {last visit}." (Plan A A3 prev_seen), dismissible.
- A guest with a live session on / gets the landing with a slim "Continue where you left off" bar: the time left
  before deletion and "Sign in to keep it".
- Inline sign-in invitations for guests, dismissible, at most once per moment: the first feed render, the first
  save, the tracker and saved pages, the session-ended page. They say what is kept, that it is free, and that one
  click deletes everything. "Once" and "dismissed" live in one UI cookie, jl_notes (no tracking).
- A signed-in user with a real profile who opens /demo goes to /jobs/sample, not the replace-confirm page.
- Crawlers and guests without a session always get the landing.

Fictional people and jobs only (tests.test_web_pages' synthetic index).
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from joblens.profile import store
from joblens.profile.store import now_utc, ts
from joblens.web import demo as web_demo
from tests.test_web_pages import HX, env, plain  # noqa: F401 - pytest fixtures

GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _notes(html: str) -> str:
    m = re.search(r'<div class="wrap rnotes">.*?</div><!-- /rnotes -->', html, re.S)
    return m.group(0) if m else ""


def _text(html: str) -> str:
    return re.sub(r"\s+([.,:])", r"\1", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))).strip()


def _sign_in(client, name="Asha Test", prev_seen: str | None = None) -> int:
    """Make the env fixture's guest session a signed-in one (fictional user); its profile becomes the user's."""
    conn = client.app.state.db
    uid = conn.execute(
        "INSERT INTO users(email, display_name, prev_seen_at) VALUES ('asha.fictional@example.org', ?, ?)",
        (name, prev_seen),
    ).lastrowid
    sid = store.session_for_token(conn, client.cookies.get("jl_sid"))
    conn.execute("UPDATE sessions SET user_id = ? WHERE id = ?", (uid, sid))
    conn.execute("UPDATE profiles SET user_id = ? WHERE session_id = ?", (uid, sid))
    return int(uid)


# ------------------------------------------------------------------------------------------------ welcome back


def test_signed_in_root_goes_to_the_feed_with_welcome_back_once_per_visit(env):  # noqa: F811
    client, pid = env
    since = ts(now_utc() - timedelta(days=3, hours=12))  # synthetic jobs were posted 0-9 days ago
    _sign_in(client, prev_seen=since)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/p/{pid}/feed"
    html = client.get(f"/p/{pid}/feed").text
    note = _notes(html)
    assert 'class="rnote rnote-welcome"' in note
    text = _text(note)
    m = re.search(r"Welcome back, Asha\. (\d+) new match(?:es)? since (\d+ \w+)\.", text)
    assert m, text
    assert int(m.group(1)) > 0
    assert re.search(r'<form class="rnote-dismiss" method="post" action="/notes/dismiss"', note)
    assert "Sign in" not in text  # a signed-in user is never invited
    # once per visit: the next render of the same visit doesn't repeat it
    assert "rnote-welcome" not in client.get(f"/p/{pid}/feed").text
    # a new visit (prev_seen moves) greets again
    # earlier the same UTC day whatever time the suite runs (now - 7 h is "yesterday" before 07:00Z)
    now = now_utc()
    earlier = max(now.replace(hour=0, minute=0, second=0, microsecond=0), now - timedelta(hours=7))
    client.app.state.db.execute("UPDATE users SET prev_seen_at = ?", (ts(earlier),))
    again = _text(_notes(client.get(f"/p/{pid}/feed").text))
    assert re.search(r"Welcome back, Asha\. (No|\d+) new match(es)? since earlier today\.", again), again


def test_first_visit_and_landing_param_and_no_profile(env):  # noqa: F811
    client, pid = env
    uid = _sign_in(client)  # no prev_seen yet: the first visit
    assert "rnote-welcome" not in client.get(f"/p/{pid}/feed").text
    # the landing stays reachable for a signed-in user (footer link)
    r = client.get("/?landing=1", follow_redirects=False)
    assert r.status_code == 200 and 'id="hero-h"' in r.text
    foot = r.text.split('<footer class="footer">', 1)[1]
    assert 'href="/?landing=1#how"' in foot
    # without a profile there is no feed to open: the landing
    client.app.state.db.execute("DELETE FROM profiles WHERE user_id = ?", (uid,))
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and 'id="hero-h"' in r.text


def test_crawlers_and_guests_without_a_session_get_the_landing(env, plain):  # noqa: F811
    r = plain.get("/", headers={"user-agent": GOOGLEBOT}, follow_redirects=False)
    assert r.status_code == 200 and 'id="hero-h"' in r.text and not _notes(r.text)
    r = plain.get("/", follow_redirects=False)
    assert r.status_code == 200 and not _notes(r.text)
    assert "set-cookie" not in r.headers  # no session, no notes cookie
    # even a crawler that carries a signed-in cookie gets the landing, never a redirect
    client, _pid = env
    _sign_in(client, prev_seen=ts(now_utc() - timedelta(days=2)))
    r = client.get("/", headers={"user-agent": GOOGLEBOT}, follow_redirects=False)
    assert r.status_code == 200 and 'id="hero-h"' in r.text


# ------------------------------------------------------------------------------------------------ continue bar


def test_guest_with_a_live_session_gets_the_continue_bar(env):  # noqa: F811
    client, pid = env
    conn = client.app.state.db
    sid = store.session_for_token(conn, client.cookies.get("jl_sid"))
    conn.execute(
        "UPDATE sessions SET expires_at = ? WHERE id = ?",
        (ts(now_utc() + timedelta(hours=5, minutes=30)), sid),
    )
    html = client.get("/").text
    note = _notes(html)
    assert 'class="rnote rnote-continue"' in note
    assert f'<a href="/p/{pid}/feed">Continue where you left off</a>' in note
    assert re.search(r"deleted in 5 h (29|30) min", _text(note)), _text(note)
    assert (
        f'<a class="btn btn-primary btn-sm" href="/signin?next=/p/{pid}/feed" data-signin data-next="/p/{pid}/feed"'
        ' data-signin-reason="keep">Sign in to keep it</a>' in note
    )  # v3: opens the sign-in popup
    assert 'id="hero-h"' in html  # still the landing
    # an expired session is no session: the plain landing
    conn.execute(
        "UPDATE sessions SET expires_at = ? WHERE id = ?", (ts(now_utc() - timedelta(minutes=1)), sid)
    )
    assert not _notes(client.get("/").text)


def test_demo_session_continue_bar_does_not_promise_to_keep_the_demo(plain):  # noqa: F811
    plain.get("/demo", follow_redirects=True)
    note = _notes(plain.get("/").text)
    assert "Continue the demo" in note and "Sign in to keep it" not in note


# ------------------------------------------------------------------------------------------------ invitations


def _assert_invitation(note: str) -> None:
    text = _text(note)
    assert 'class="rnote rnote-invite"' in note
    assert "kept until you delete them" in text  # what is kept
    assert "free" in text
    assert "one click deletes everything" in text
    assert 'href="/signin?next=/' in note and " data-signin " in note  # v3: opens the sign-in popup
    assert 'action="/notes/dismiss"' in note


def test_feed_invitation_shows_after_the_first_deep_check_only(env):  # noqa: F811
    client, pid = env
    # DR-026 R3: no invitation (and nothing remembered) before the deep check has checked results
    before = client.get(f"/p/{pid}/feed")
    assert "rnote-invite" not in before.text
    assert "jl_notes=feed" not in ",".join(before.headers.get_list("set-cookie"))
    client.app.state.db.execute(
        "INSERT INTO rerank_jobs(profile_id, status, top_n, n_done, n_total) VALUES (?, 'done', 10, 0, 0)",
        (pid,),
    )
    first = client.get(f"/p/{pid}/feed")
    _assert_invitation(_notes(first.text))
    assert "Keep this feed" in _notes(first.text)
    cookie = ",".join(first.headers.get_list("set-cookie"))
    assert "jl_notes=feed" in cookie and "HttpOnly" in cookie and "Secure" in cookie
    assert "rnote-invite" not in client.get(f"/p/{pid}/feed").text  # at most once
    # an HTMX filter swap is not a feed render: never an invitation there
    assert "rnote-invite" not in client.get(f"/p/{pid}/feed", headers={**HX, "HX-Target": "results"}).text


def test_feed_invitation_skips_the_demo_and_signed_in_users(env, plain):  # noqa: F811
    demo_feed = plain.get("/demo", follow_redirects=True).text
    assert "rnote-invite" not in demo_feed  # sign-in would not keep the demo
    client, pid = env
    _sign_in(client)
    assert "rnote-invite" not in client.get(f"/p/{pid}/feed").text


def test_first_save_invitation_comes_out_of_band_once(env):  # noqa: F811
    client, pid = env
    feed = client.get(f"/p/{pid}/feed").text
    job_ids = [int(j) for j in re.findall(r'action="/saved/(\d+)"', feed)][:2]
    r = client.post(f"/saved/{job_ids[0]}", data={"action": "save", "next": f"/p/{pid}/feed"}, headers=HX)
    assert r.status_code == 200 and 'aria-pressed="true"' in r.text
    assert '<div hx-swap-oob="afterbegin:#main">' in r.text
    _assert_invitation(_notes(r.text))
    assert "Saved for 24 hours" in _notes(r.text)
    r = client.post(f"/saved/{job_ids[1]}", data={"action": "save", "next": f"/p/{pid}/feed"}, headers=HX)
    assert "hx-swap-oob" not in r.text  # the first save only


@pytest.mark.parametrize(
    ("path", "title"), [("/tracker", "Keep your tracker"), ("/saved", "Keep your saved jobs")]
)
def test_tracker_and_saved_invitations(env, path, title):  # noqa: F811
    client, _pid = env
    note = _notes(client.get(path).text)
    _assert_invitation(note)
    assert title in note
    assert "rnote-invite" not in client.get(path).text


def test_session_ended_page_invites(plain):  # noqa: F811
    r = plain.get("/p/1/feed")
    assert r.status_code == 401 and "Your session has ended" in r.text
    note = _notes(r.text)
    _assert_invitation(note)
    assert "Next time, keep it" in note


def test_dismiss_persists_and_is_safe(env):  # noqa: F811
    client, _pid = env
    r = client.post("/notes/dismiss", data={"key": "tracker", "next": "/tracker"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/tracker"
    assert "jl_notes=tracker" in ",".join(r.headers.get_list("set-cookie"))
    assert "rnote-invite" not in client.get("/tracker").text  # dismissed before it ever showed: never shows
    # HTMX: the note is swapped away (200, empty), the cookie keeps both keys
    r = client.post("/notes/dismiss", data={"key": "saved", "next": "/saved"}, headers=HX)
    assert r.status_code == 200 and r.text == ""
    assert re.search(r"jl_notes=\"?tracker\.saved", ",".join(r.headers.get_list("set-cookie")))
    assert "rnote-invite" not in client.get("/saved").text
    # junk keys and off-site next are refused
    r = client.post(
        "/notes/dismiss", data={"key": "<script>", "next": "//evil.example"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "script" not in ",".join(r.headers.get_list("set-cookie"))


def test_welcome_key_is_opaque_and_per_user():
    """M4: the welcome-back key is a short hash, not the user's last-visit time; two users on one browser differ."""
    from joblens.web import notes as web_notes

    prev = "2026-10-29T08:15:42Z"
    k = web_notes.welcome_key(7, prev)
    assert re.fullmatch(r"w[0-9a-f]{8}", k) and web_notes.is_key(k)
    assert "2026" not in k and "1029" not in k
    assert k == web_notes.welcome_key(7, prev)  # stable within a visit
    assert k != web_notes.welcome_key(8, prev) and k != web_notes.welcome_key(7, "2026-10-30T08:15:42Z")
    assert not web_notes.is_key("w20261029081542")  # the old raw-timestamp form is dropped


@pytest.mark.parametrize(
    ("ua", "bot"),
    [
        (GOOGLEBOT, True),
        ("Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) BingPreview/1.0b", True),
        ("Mozilla/5.0 (Windows NT 6.1; WOW64) SkypeUriPreview Preview/0.5", True),
        ("Quora Link Preview/1.0 (http://www.quora.com)", True),
        ("WhatsApp/2.23.20.0 A", True),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 MailPreview/3.1", False),
        ("Mozilla/5.0 (Linux; Android 14) Chrome/124.0 Mobile Safari/537.36 PreviewBrowser/2.0", False),
    ],
)
def test_crawler_pattern_names_known_preview_bots_only(ua, bot):
    """M5: "preview" alone no longer marks a crawler; only the known link-preview bots do."""
    from starlette.requests import Request

    from joblens.web import notes as web_notes

    req = Request({"type": "http", "headers": [(b"user-agent", ua.encode())]})
    assert web_notes.is_crawler(req) is bot


def test_out_of_band_append_keeps_every_set_cookie():
    """M2: the first-save rebuild keeps repeated Set-Cookie headers (a dict of headers would collapse them)."""
    from fastapi.responses import HTMLResponse

    from joblens.web import router

    out = HTMLResponse("<button>Saved</button>")
    out.set_cookie("jl_sid", "tok-fictional", httponly=True)
    out.set_cookie("jl_notes", "feed", httponly=True)
    merged = router._append_html(out, '<div hx-swap-oob="afterbegin:#main">note</div>')
    cookies = [v.decode() for k, v in merged.raw_headers if k == b"set-cookie"]
    assert len(cookies) == 2 and cookies[0].startswith("jl_sid=") and cookies[1].startswith("jl_notes=")
    body = bytes(merged.body).decode()
    assert body == '<button>Saved</button><div hx-swap-oob="afterbegin:#main">note</div>'
    assert [v for k, v in merged.raw_headers if k == b"content-length"] == [str(len(merged.body)).encode()]


def test_privacy_names_the_notes_cookie(plain):  # noqa: F811
    privacy = _main(plain.get("/privacy").text)
    assert "<code>jl_notes</code>" in privacy


# ------------------------------------------------------------------------------------------------ /demo


def test_signed_in_user_with_a_real_profile_gets_the_sample_not_the_replace_page(env):  # noqa: F811
    client, pid = env
    conn = client.app.state.db
    uid = _sign_in(client)
    for method in ("get", "post"):
        r = getattr(client, method)("/demo", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs/sample", method
    # the user's own profile is kept and no demo profile was cloned for them
    assert [r[0] for r in conn.execute("SELECT id FROM profiles WHERE user_id = ?", (uid,))] == [pid]
    assert not web_demo.is_demo_profile(conn, pid)


def test_guest_with_a_real_profile_still_gets_the_replace_page(env):  # noqa: F811
    client, _pid = env
    r = client.get("/demo", follow_redirects=False)
    assert r.status_code == 200 and "demo" in r.text.lower()
