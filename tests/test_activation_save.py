"""Activation lane C (ruling R4): Save without a session asks to sign in, never an "Upload a resume" wall.

- A visitor with no session (no valid jl_sid) sees Save on a public job page as a sign-in trigger:
  `<a href="/signin?next=/jobs/{id}" data-signin data-next="/jobs/{id}" data-signin-reason="save-signin">Save</a>`,
  not a POST form. The popup opens only from that click (no GET side effects, nothing opens by itself).
- With a guest session (it starts at an upload) Save stays today's POST form: the guest save (24 h) + invitation.
- POST /saved/{id}, GET /saved and GET /tracker without a session answer 401 "Sign in to save jobs" with a Sign in
  link back to that page; the HTMX POST gets the save-button partial in its sign-in-trigger form.

Fictional people and jobs only (the synthetic index from test_match_retrieve, a made-up resume).
"""

from __future__ import annotations

import re

from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture
from tests.test_v3_feed import _live
from tests.test_v3_signin import guest  # noqa: F401 - pytest fixture (fake keys for all three providers)
from tests.test_web_pages import HX, RESUME, env  # noqa: F401 - pytest fixture

TITLE = "Sign in to save jobs"
BODY = (
    "Saved jobs and the tracker belong to your account, or to a guest session that starts when you upload a resume"
    " (kept for 24 hours)."
)
SAVE_COPY = "Sign in to save this job. It's free, and one click deletes everything."
JOB = 1  # "Senior Backend Engineer", a public job in the synthetic index


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _links(html: str) -> list[tuple[str, str]]:
    return [
        (attrs, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip())
        for attrs, inner in re.findall(r"<a\b([^>]*)>(.*?)</a>", html, re.S)
    ]


def _no_session(client) -> None:
    client.cookies.clear()


def _jobhead_actions(html: str) -> str:
    return html.split('<div class="actions">', 1)[1].split("</div>", 1)[0]


def test_job_page_save_is_a_signin_trigger_without_a_session(env):  # noqa: F811
    client, _pid = env
    _no_session(client)
    r = client.get(f"/jobs/{JOB}")
    assert r.status_code == 200
    actions = _jobhead_actions(r.text)
    assert f'action="/saved/{JOB}"' not in r.text  # no POST form anywhere on the page
    (save,) = [a for a, t in _links(actions) if t == "Save"]
    assert re.search(r"\sdata-signin(\s|$)", save), save
    assert f'href="/signin?next=/jobs/{JOB}"' in save and f'data-next="/jobs/{JOB}"' in save
    assert 'data-signin-reason="save-signin"' in save
    assert 'class="btn btn-secondary"' in save
    # the dialog it opens is on the page, closed
    assert '<dialog id="signin-dialog"' in r.text
    assert not re.search(r"<dialog\b[^>]*\sopen[\s>=]", r.text)
    # the GET saved nothing
    assert client.app.state.db.execute("SELECT COUNT(*) FROM saved_jobs").fetchone()[0] == 0


def test_icon_variant_trigger_names_the_job():
    from joblens.web.router import templates

    html = templates.get_template("partials/save_button.html").render(
        job_id=7, status=None, error=None, nxt="/jobs/7", title="Fictional Role", can_save=False
    )
    assert "<form" not in html
    (attrs, _t) = _links(html)[0]
    assert 'href="/signin?next=/jobs/7"' in attrs and 'data-next="/jobs/7"' in attrs
    assert (
        'aria-label="Save Fictional Role (sign in)"' in attrs and 'data-signin-reason="save-signin"' in attrs
    )
    assert "<svg" in html
    # no flag: today's form (feeds, panes and fit reports always have a session)
    form = templates.get_template("partials/save_button.html").render(
        job_id=7, status=None, error=None, nxt="/jobs/7", title="Fictional Role"
    )
    assert (
        '<form class="save-form action" method="post" action="/saved/7"' in form and "data-signin" not in form
    )


def test_job_page_save_is_a_form_with_a_guest_session(env):  # noqa: F811
    client, _pid = env
    _no_session(client)
    up = client.post(
        "/start", files={"file": ("fictional.txt", RESUME, "text/plain")}, data={"use_llm": "0"},
        follow_redirects=False,
    )  # fmt: skip
    assert up.status_code == 303 and client.cookies.get("jl_sid")
    page = client.get(f"/jobs/{JOB}").text
    actions = _jobhead_actions(page)
    assert f'action="/saved/{JOB}"' in actions and 'data-signin-reason="save-signin"' not in page
    r = client.post(
        f"/saved/{JOB}", data={"action": "save", "next": f"/jobs/{JOB}", "variant": "text"}, headers=HX
    )
    assert r.status_code == 200 and 'aria-pressed="true"' in r.text
    assert "Saved for 24 hours" in r.text  # the guest's first-save invitation, unchanged
    assert f'href="/jobs/{JOB}' in _main(client.get("/saved").text)


def test_save_post_without_a_session_offers_sign_in(env):  # noqa: F811
    client, _pid = env
    _no_session(client)
    r = client.post(f"/saved/{JOB}", data={"action": "save", "next": f"/jobs/{JOB}"}, follow_redirects=False)
    assert r.status_code == 401
    main = _main(r.text)
    assert f'<h1 class="h1" id="error-h">{TITLE}</h1>' in main and BODY in main
    assert "Upload a resume to save jobs" not in r.text
    signin = [a for a, t in _links(main) if t == "Sign in"]
    # error.html renders the cta without data-signin (not this lane's file); app.js opens the popup for any
    # a[href^="/signin"] too (tests/test_v3_signin.py test_dialog_js_contract), and without JS it is the /signin page
    assert signin and f'href="/signin?next=/jobs/{JOB}"' in signin[0]
    # HTMX: the partial in its sign-in-trigger form, never the error text
    r = client.post(
        f"/saved/{JOB}", data={"action": "save", "next": f"/jobs/{JOB}", "variant": "text"}, headers=HX
    )
    assert TITLE not in r.text and "inline-error" not in r.text and "<form" not in r.text
    (attrs, text) = _links(r.text)[0]
    assert text == "Save" and 'data-signin-reason="save-signin"' in attrs
    assert f'href="/signin?next=/jobs/{JOB}"' in attrs and f'data-next="/jobs/{JOB}"' in attrs
    assert "signin" not in r.headers.get("hx-trigger", "").lower()
    assert client.app.state.db.execute("SELECT COUNT(*) FROM saved_jobs").fetchone()[0] == 0


def test_saved_and_tracker_offer_sign_in_without_a_session(env):  # noqa: F811
    client, _pid = env
    _no_session(client)
    for path in ("/applications", "/applications?view=list", "/applications?view=list&status=applied"):
        r = client.get(path)
        assert r.status_code == 401, path
        main = _main(r.text)
        assert TITLE in main and BODY in main, path
        assert "Upload a resume to save jobs" not in r.text, path
        signin = [a for a, t in _links(main) if t == "Sign in"]
        nxt = path.replace("?", "%3F").replace("=", "%3D").replace("&", "%26")
        assert signin and f'href="/signin?next={nxt}"' in signin[0], (path, signin)
        assert '<dialog id="signin-dialog"' in r.text, path  # the link opens the popup on this page
        assert f"<title>{TITLE} · JobLens</title>" in r.text, path


def test_save_signin_copy_exists_in_the_dialog(env):  # noqa: F811
    client, _pid = env
    _no_session(client)
    html = client.get(f"/jobs/{JOB}").text
    m = re.search(r'<dialog id="signin-dialog".*?>', html, re.S)
    assert m
    dlg = m.group(0)
    assert f'data-copy-save-signin="{SAVE_COPY.replace(chr(39), "&#39;")}"' in dlg or (
        f'data-copy-save-signin="{SAVE_COPY}"' in dlg
    ), dlg


def test_no_session_save_opens_the_popup(guest, chrome):  # noqa: F811
    """Real Chromium on a live server: the Save link opens #signin-dialog with the save copy and next=/jobs/<id>; Esc
    closes it and focus returns to Save; the dialog never opens without the click."""
    client, _pid, _sid = guest
    _no_session(client)
    server, th, base = _live(client.app)
    try:
        chrome.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False
        )
        chrome.call("Emulation.setTouchEmulationEnabled", enabled=False, maxTouchPoints=1)
        chrome.call("Network.clearBrowserCookies")
        chrome.events.clear()
        chrome.nav(f"{base}/jobs/{JOB}")
        chrome.pump(1.0)
        assert chrome.eval("document.getElementById('signin-dialog').open") is False
        sel = '.jobhead .actions a[data-signin-reason="save-signin"]'
        chrome.click(sel)
        chrome.wait("document.getElementById('signin-dialog').open")
        m = chrome.eval("""(() => {
          const d = document.getElementById('signin-dialog'), r = d.querySelector('.signin-reason');
          return { hidden: r.hidden, text: r.textContent,
                   hrefs: [...d.querySelectorAll('a[data-provider]')].map(a => a.getAttribute('href')),
                   url: location.pathname };
        })()""")
        assert m["url"] == f"/jobs/{JOB}", m  # no navigation: the popup, not /signin
        assert not m["hidden"] and m["text"] == SAVE_COPY, m
        assert len(m["hrefs"]) == 3 and all(h.endswith(f"?next=/jobs/{JOB}") for h in m["hrefs"]), m
        chrome.call(
            "Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27
        )
        chrome.call(
            "Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27
        )
        chrome.wait("!document.getElementById('signin-dialog').open")
        chrome.pump(0.3)
        assert chrome.eval(f"document.activeElement === document.querySelector({sel!r})")
        assert client.app.state.db.execute("SELECT COUNT(*) FROM saved_jobs").fetchone()[0] == 0
        assert not chrome.errors(), chrome.errors()
    finally:
        server.should_exit = True
        th.join(10)


def test_save_signin_page_link_opens_the_popup_with_the_save_reason(env):  # noqa: F811
    """Integration (lane C review Minor 1): the 401 page's Sign in link is the same popup trigger as Save."""
    client, _pid = env
    _no_session(client)
    for path in ("/applications", "/applications?view=list"):
        r = client.get(path)
        assert r.status_code == 401
        (link,) = [a for a, t in _links(_main(r.text)) if t == "Sign in"]
        assert re.search(r"\sdata-signin(\s|$)", link), link
        assert 'data-signin-reason="save-signin"' in link, link
        assert f'data-next="{path}"' in link, link
