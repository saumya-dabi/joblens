"""Plan D, Task D12 (spec §7): the /account page, the top-bar account menu and the privacy facts.

/account is signed-in only (a guest gets a 303 to /connect). It shows the email, the sign-in methods with add
(Plan A A4 `GET /auth/login/{provider}?link=1`) and remove (`POST /auth/unlink/{provider}`; never the last one, with
A4's copy), what is stored and where, the last sign-in, "Sign out" and "Delete my account and data".

Two independent facts (fix round 1, I1): `hosting_region` (JOBLENS_HOSTING_REGION: 'oracle-india' default,
'aws-mumbai' after the Plan B cutover; ruling W5-R1) drives ONLY the server/transit lines and the 7-day snapshot
sentence; `supa_backup` (/healthz `supa.enabled`) drives every Supabase sentence. The 2x2 grid is pinned here.
Fictional people only.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.profile.store import new_guest_session
from joblens.supa.config import PLACEHOLDER

BASE = "https://joblens.club/"
EMAIL = "asha.fictional@example.org"  # fictional


SUPA_ENV = {  # synthetic: makes the Supabase sync "configured"; never contacted (the health probe reads sqlite only)
    "JOBLENS_SECRET_KEY": "fictional-test-secret-key-0123456789abcdef",
    "SUPABASE_DB_URL": f"postgresql://postgres.ref:{PLACEHOLDER}@aws-0.pooler.supabase.com:5432/postgres",
    "SUPABASE_SYNC_PASSWORD": "fictional_sync_pw",
}


def _client(
    tmp_path, region: str | None = None, providers=("google", "github"), supa: bool = False
) -> TestClient:
    kw: dict = {"PUBLIC_BASE_URL": BASE, "JOBLENS_DB_PATH": tmp_path / "acct.db", "JOBLENS_LLM_ENABLED": "0"}
    if supa:
        kw.update(SUPA_ENV)
    for p in providers:
        kw[f"JOBLENS_{p.upper()}_CLIENT_ID"] = f"fake-{p}-client-id"
        kw[f"JOBLENS_{p.upper()}_CLIENT_SECRET"] = f"fake-{p}-client-secret"
    if region is not None:
        kw["JOBLENS_HOSTING_REGION"] = region
    return TestClient(create_app(Settings(**kw)), base_url="https://testserver")


def _supa_running(c: TestClient) -> None:
    """The sync worker's success mark, as /healthz reads it: `supa.enabled` = configured AND a recent last_ok_at."""
    recent = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    c.app.state.db.execute("INSERT OR REPLACE INTO sync_state (k, v) VALUES ('last_ok_at', ?)", (recent,))
    c.app.state.db.commit()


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


def test_guest_gets_the_redirect_to_signin(tmp_path):
    with _client(tmp_path) as c:
        r = c.get("/account", follow_redirects=False)
        assert (
            r.status_code == 303 and r.headers["location"] == "/signin?next=/account"
        )  # v3: the sign-in page
        token, _sid = new_guest_session(c.app.state.db)  # a guest session is still a guest
        c.cookies.set("jl_sid", token)
        r = c.get("/account", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/signin?next=/account"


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
        assert "Last sign-in:" in main and "this browser" not in main  # the latest sign-in anywhere (M1)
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


SERVER = {
    "oracle-india": "a server we run on Oracle Cloud in Mumbai, India",
    "aws-mumbai": "a server we run on Amazon Web Services (AWS) in Mumbai, India",
}
BACKUP_ON = "For signed-in accounts we also keep an encrypted backup copy in Supabase (Ireland), so an account survives a server failure."
BACKUP_OFF = (
    "For signed-in accounts we are adding an encrypted backup copy in Supabase (Ireland), so an account survives a "
    "server failure. It is not switched on yet: today everything stays on that one server."
)
SNAPSHOT = "Daily disk snapshots of that server stay in the same AWS region for 7 days"
GRID = [("oracle-india", False), ("oracle-india", True), ("aws-mumbai", False), ("aws-mumbai", True)]


def _flat(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace(" .", ".").strip()


@pytest.fixture
def grid_client(tmp_path, request):
    region, supa = request.param
    with _client(tmp_path, region=region, supa=supa) as c:
        if supa:
            _supa_running(c)
        sign_in_as(c)
        yield c, region, supa


@pytest.mark.parametrize(
    "grid_client", GRID, indirect=True, ids=[f"{r}-supa-{'on' if s else 'off'}" for r, s in GRID]
)
def test_account_hosting_and_backup_grid(grid_client):
    """I1: the region drives ONLY the server line; the Supabase line follows the real sync status (supa.enabled)."""
    c, region, supa = grid_client
    stored = _flat(_main(c.get("/account").text).split('id="stored"', 1)[1].split("</section>", 1)[0])
    assert f"It lives on {SERVER[region]}." in stored
    other = SERVER["aws-mumbai" if region == "oracle-india" else "oracle-india"]
    assert other not in stored
    assert (BACKUP_ON in stored) is supa and (BACKUP_OFF in stored) is (not supa)


@pytest.mark.parametrize(
    "grid_client", GRID, indirect=True, ids=[f"{r}-supa-{'on' if s else 'off'}" for r, s in GRID]
)
def test_privacy_hosting_and_backup_grid(grid_client):
    c, region, supa = grid_client
    p = _main(c.get("/privacy").text)
    where = _flat(p.split('id="where"', 1)[1].split("<h2", 1)[0])
    enc = _flat(p.split('id="encrypted"', 1)[1].split("<h2", 1)[0])
    delete = _flat(p.split("Delete everything now", 1)[1].split("<h2", 1)[0])
    assert "Where your data is stored" in p and p.count('<h2 id="where"') == 1
    assert f"JobLens and everything it stores run on {SERVER[region]}." in where
    if region == "aws-mumbai":
        assert "Vercel and Amazon CloudFront" in where and "Oracle" not in p and "Cloudflare" not in p
        assert SNAPSHOT in where and "up to 7 days" in where
    else:
        assert "Vercel and a Cloudflare tunnel" in where and "AWS" not in p and "Amazon" not in p
        assert "snapshot" not in where
    if supa:
        assert BACKUP_ON in where and "not switched on yet" not in p
        assert "Supabase acts as our processor: it holds that copy for us" in where
        assert "In the Supabase backup copy: your resume text" in enc
        assert "For a signed-in account it also deletes the backup copy in Supabase." in delete
    else:
        assert BACKUP_OFF in where
        assert "Once it is switched on, Supabase will act as our processor" in where
        assert "Supabase acts as" not in p and "In the Supabase backup copy:" not in p
        assert (
            "Once the Supabase backup copy is switched on, it will also hold encrypted: your resume text"
            in enc
        )
        assert (
            "Once the Supabase backup is switched on, deleting will also delete the backup copy there."
            in delete
        )
        assert "it also deletes the backup copy in Supabase" not in p
    _common_privacy_facts(p)


def test_supa_backup_is_off_when_configured_but_not_running(tmp_path):
    """Env vars present (EC2) but no recent worker success: /healthz says enabled=false, so does the copy."""
    with _client(tmp_path, region="aws-mumbai", supa=True) as c:
        sign_in_as(c)
        assert BACKUP_OFF in _flat(_main(c.get("/account").text))
        assert c.get("/healthz").json()["supa"]["enabled"] is False


def test_supa_backup_is_read_once_per_request(tmp_path, monkeypatch):
    from joblens.health import HealthProbe

    calls = []
    real = HealthProbe.supa_enabled
    monkeypatch.setattr(HealthProbe, "supa_enabled", lambda self: calls.append(1) or real(self))
    with _client(tmp_path) as c:
        sign_in_as(c)
        c.get("/privacy")
        assert len(calls) == 1
        c.get("/terms")  # other pages never ask
        assert len(calls) == 1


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


def test_vercel_turso_hosting_copy_names_the_real_hosts(tmp_path):
    """DR-033: on Vercel the pages name Vercel, Turso and the Tokyo catalog, and promise no backup that isn't there."""
    with _client(tmp_path, region="vercel-turso") as c:
        html = _main(c.get("/privacy").text)
        assert "Vercel's servers in Mumbai" in html and "Turso database in Mumbai" in html
        assert "Supabase database in Tokyo" in html and "do not keep a second copy" in html
        assert "Oracle Cloud" not in html and "CloudFront" not in html and "Ireland" not in html
        sign_in_as(c)
        acct = _main(c.get("/account").text)
        assert (
            "Turso database in Mumbai" in acct
            and "do not keep a second copy" in acct
            and "Oracle" not in acct
        )
