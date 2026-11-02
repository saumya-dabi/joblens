"""Plan D, Task D12 (spec §7): the /account page, the top-bar account menu and the privacy facts.

/account is signed-in only (a guest gets a 303 to /connect). It shows the email, the sign-in methods with add
(Plan A A4 `GET /auth/login/{provider}?link=1`) and remove (`POST /auth/unlink/{provider}`; never the last one, with
A4's copy), what is stored and where, the last sign-in, "Sign out" and "Delete my account and data".

Hosting facts sit behind ONE setting, `hosting_region` (JOBLENS_HOSTING_REGION: 'oracle-india' default,
'aws-mumbai' after the Plan B cutover; ruling W5-R1): both variants are pinned here. Fictional people only.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.profile.store import new_guest_session

BASE = "https://getjoblens.vercel.app/"
EMAIL = "asha.fictional@example.org"  # fictional


def _client(tmp_path, region: str | None = None, providers=("google", "github")) -> TestClient:
    kw: dict = {"PUBLIC_BASE_URL": BASE, "JOBLENS_DB_PATH": tmp_path / "acct.db", "JOBLENS_LLM_ENABLED": "0"}
    for p in providers:
        kw[f"JOBLENS_{p.upper()}_CLIENT_ID"] = f"fake-{p}-client-id"
        kw[f"JOBLENS_{p.upper()}_CLIENT_SECRET"] = f"fake-{p}-client-secret"
    if region is not None:
        kw["JOBLENS_HOSTING_REGION"] = region
    return TestClient(create_app(Settings(**kw)), base_url="https://testserver")


def sign_in_as(c: TestClient, linked=("google",), email=EMAIL, name="Asha Test") -> int:
    """A signed-in session for a fictional user holding the `linked` sign-in methods (no OAuth round trip)."""
    conn = c.app.state.db
    uid = conn.execute("INSERT INTO users(email, display_name) VALUES (?, ?)", (email, name)).lastrowid
    for p in linked:
        conn.execute(
            "INSERT INTO identities(provider, subject, user_id) VALUES (?, ?, ?)", (p, f"{p}-{uid}", uid)
        )
    token, sid = new_guest_session(conn)
    conn.execute(
        "UPDATE sessions SET user_id = ?, created_at = '2026-11-01T09:30:00Z' WHERE id = ?", (uid, sid)
    )
    c.cookies.set("jl_sid", token)
    return int(uid)


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _header(html: str) -> str:
    return html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]


# ------------------------------------------------------------------------------------------------ /account


def test_guest_gets_the_redirect_to_connect(tmp_path):
    with _client(tmp_path) as c:
        r = c.get("/account", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/connect")
        token, _sid = new_guest_session(c.app.state.db)  # a guest session is still a guest
        c.cookies.set("jl_sid", token)
        r = c.get("/account", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/connect")


def test_signed_in_sees_email_methods_and_last_sign_in(tmp_path):
    with _client(tmp_path, providers=("google", "github")) as c:
        sign_in_as(c, linked=("google", "github"))
        r = c.get("/account")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        html = r.text
        assert '<meta name="robots" content="noindex">' in html
        main = _main(html)
        assert main.count("<h1") == 1 and "Your account" in main
        assert EMAIL in main
        methods = main.split('id="methods"', 1)[1].split("</section>", 1)[0]
        for name in ("Google", "GitHub", "LinkedIn"):
            assert name in methods, name
        assert methods.count("Connected") == 2
        assert "1 November 2026" in main  # the session's sign-in time, as a date people read
        assert '<time class="nowrap" datetime="2026-11-01T09:30:00Z">' in main


def test_link_and_unlink_controls_point_at_the_a4_routes(tmp_path):
    with _client(tmp_path, providers=("google", "github")) as c:
        sign_in_as(c, linked=("google", "github"))
        methods = _main(c.get("/account").text).split('id="methods"', 1)[1].split("</section>", 1)[0]
        # two methods: each can be removed, by a POST form (never a GET link)
        for p in ("google", "github"):
            assert re.search(rf'<form [^>]*method="post" action="/auth/unlink/{p}"', methods), p
            assert f'href="/auth/unlink/{p}"' not in methods
        assert re.search(
            r'<button [^>]*type="submit"[^>]*>Remove<span class="visually-hidden"> Google', methods
        )
        # LinkedIn has no keys in this app: "coming soon", no link
        assert "/auth/login/linkedin" not in methods and "coming soon" in methods

    with _client(tmp_path / "b", providers=("google", "github", "linkedin")) as c:
        sign_in_as(c, linked=("google",))
        methods = _main(c.get("/account").text).split('id="methods"', 1)[1].split("</section>", 1)[0]
        for p in ("github", "linkedin"):
            assert f'href="/auth/login/{p}?link=1"' in methods, p
        assert "/auth/login/google?link=1" not in methods  # already linked


def test_cannot_remove_the_last_method(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c, linked=("github",))
        methods = _main(c.get("/account").text).split('id="methods"', 1)[1].split("</section>", 1)[0]
        assert "/auth/unlink/" not in methods  # no remove control at all
        assert "You can't remove your only sign-in method." in methods  # A4's copy
        # and the route itself still refuses (A4)
        r = c.post("/auth/unlink/github", headers={"accept": "application/json"})
        assert r.status_code == 409


def test_account_has_sign_out_delete_and_storage_facts(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c)
        main = _main(c.get("/account").text)
        assert re.search(
            r'<form [^>]*method="post" action="/auth/logout">\s*<button [^>]*>Sign out</button>', main
        )
        assert re.search(r'<a class="btn btn-secondary" href="/delete">Delete my account and data</a>', main)
        stored = main.split('id="stored"', 1)[1].split("</section>", 1)[0]
        for what in ("resume text", "profile", "Saved jobs", "tracker", "Gmail"):
            assert what in stored, what
        assert "until you delete" in stored
        assert 'href="/privacy"' in stored


def test_account_hosting_facts_follow_hosting_region(tmp_path):
    with _client(tmp_path) as c:  # default: before the AWS cutover
        sign_in_as(c)
        stored = _main(c.get("/account").text).split('id="stored"', 1)[1].split("</section>", 1)[0]
        assert "a server we run on Oracle Cloud in Mumbai, India" in stored
        assert "AWS" not in stored and "Amazon" not in stored
        assert "encrypted backup copy in Supabase (Ireland)" in stored and "not switched on yet" in stored
    with _client(tmp_path / "aws", region="aws-mumbai") as c:
        sign_in_as(c)
        stored = _main(c.get("/account").text).split('id="stored"', 1)[1].split("</section>", 1)[0]
        assert "a server we run on Amazon Web Services (AWS) in Mumbai, India" in stored and "Oracle" not in stored
        assert "encrypted backup copy in Supabase (Ireland)" in stored and "not switched on yet" not in stored


def test_hosting_region_setting(monkeypatch, tmp_path):
    assert Settings().hosting_region == "oracle-india"
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", "aws-mumbai")
    assert Settings().hosting_region == "aws-mumbai"
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", "")
    assert Settings().hosting_region == "oracle-india"  # blank = the default
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", "mars-1")
    with pytest.raises(ValueError):
        Settings()


# ------------------------------------------------------------------------------------------------ account menu


def test_account_menu_opens_account_and_shows_the_initial(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c, name="Asha Test")
        bar = _header(c.get("/privacy").text)
        acct = bar.split('<details class="acct">', 1)[1].split("</details>", 1)[0]
        assert '<summary class="icon-btn acct-btn" aria-label="Account">' in acct
        assert '<span class="acct-initial" aria-hidden="true">A</span>' in acct
        assert '<a href="/account">Account</a>' in acct
        assert EMAIL in acct
        assert re.search(
            r'<form method="post" action="/auth/logout">\s*<button [^>]*>Sign out</button>', acct
        )
        assert "Sign in</a>" not in bar
    with _client(tmp_path / "g") as c:  # a guest: no menu
        assert '<details class="acct">' not in _header(c.get("/privacy").text)


# ------------------------------------------------------------------------------------------------ privacy facts


def _privacy(tmp_path, region=None) -> str:
    with _client(tmp_path, region=region) as c:
        return _main(c.get("/privacy").text)


def test_privacy_facts_before_the_cutover(tmp_path):
    p = _privacy(tmp_path)
    where = p.split('id="where"', 1)[1].split("<h2", 1)[0]
    assert "a server we run on Oracle Cloud in Mumbai, India" in where
    assert "AWS" not in p and "Amazon" not in p  # no AWS line ships before the Plan B cutover
    assert "encrypted backup copy in Supabase (Ireland)" in where and "not switched on yet" in where
    _common_privacy_facts(p)


def test_privacy_facts_after_the_cutover(tmp_path):
    p = _privacy(tmp_path, region="aws-mumbai")
    where = p.split('id="where"', 1)[1].split("<h2", 1)[0]
    assert "a server we run on Amazon Web Services (AWS) in Mumbai, India" in where and "Oracle" not in p
    assert "encrypted backup copy in Supabase (Ireland)" in where and "not switched on yet" not in where
    assert "processor" in where
    assert "up to 7 days" in p  # server snapshots
    _common_privacy_facts(p)


def _common_privacy_facts(p: str) -> None:
    enc = p.split('id="encrypted"', 1)[1].split("<h2", 1)[0]
    for what in ("resume text", "notes", "email", "Gmail"):
        assert what in enc, what
    assert "Encrypted" in enc and "Not encrypted" in enc
    how_long = p.split('id="how-long"', 1)[1].split("<h2", 1)[0]
    assert "kept until you delete" in how_long  # signed-in data
    assert "24 hours" in how_long  # guests
    assert 'href="/delete"' in p and 'href="/account"' in p
    # the facts the earlier tasks pinned stay
    assert "Your resume file: never." in p and "Sell or share your data" in p
