"""P6 sign-in: providers, OAuth round trips (fake Google/GitHub/LinkedIn over httpx.MockTransport), state and PKCE,
guest-session upgrade, next validation, sign-out, email linking, token encryption and delete-my-data.

All accounts, emails and tokens here are fictional; no real provider is contacted.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens.auth import crypto, http
from joblens.auth.api import safe_next
from joblens.auth.providers import GMAIL_SCOPE
from joblens.config import Settings, get_settings
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.main import create_app
from joblens.profile.retention import purge_expired
from joblens.profile.store import new_guest_session, now_utc, token_hash
from joblens.userjobs.store import Owner, add_user_job, start_sync_run

BASE = "https://joblens.club"
ENV_NAMES = [
    f"JOBLENS_{p}_CLIENT_{k}" for p in ("GOOGLE", "GITHUB", "LINKEDIN") for k in ("ID", "SECRET")
] + ["JOBLENS_SECRET_KEY"]
FAKE_SECRET_KEY = "fictional-test-secret-key-0123456789abcdef"

PEOPLE = {
    "google": {
        "sub": "g-100",
        "email": "asha.fictional@example.org",
        "email_verified": True,
        "name": "Asha Test",
    },
    "linkedin": {
        "sub": "li-200",
        "email": "asha.fictional@example.org",
        "email_verified": True,
        "name": "Asha T",
    },
    "github": {"id": 300, "login": "asha-fictional", "name": None},
}


class FakeProviders:
    """Fake OAuth token, userinfo, revoke and Gmail endpoints. Records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.google_scope = "openid https://www.googleapis.com/auth/userinfo.email"
        self.token_error: str | None = None
        self.refresh_error: str | None = None
        self.raise_timeout = False
        self.people = json.loads(json.dumps(PEOPLE))
        self.github_emails = [{"email": "asha.fictional@example.org", "primary": True, "verified": True}]
        self.access_n = 0
        self.gmail_messages: dict[str, bytes] = {}

    def forms(self, host: str, path: str) -> list[dict[str, str]]:
        return [
            {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            for r in self.requests
            if r.url.host == host and r.url.path == path
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_timeout:
            raise httpx.ConnectTimeout("fake timeout", request=request)
        host, path = request.url.host, request.url.path
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()} if request.content else {}
        if (host, path) in (
            ("oauth2.googleapis.com", "/token"),
            ("github.com", "/login/oauth/access_token"),
            ("www.linkedin.com", "/oauth/v2/accessToken"),
        ):
            if form.get("grant_type") == "refresh_token":
                if self.refresh_error:
                    return httpx.Response(400, json={"error": self.refresh_error})
                self.access_n += 1
                return httpx.Response(
                    200, json={"access_token": f"fake-access-r{self.access_n}", "expires_in": 3599}
                )
            pkce_ok = bool(form.get("code_verifier")) != (host == "www.linkedin.com")  # LinkedIn: no PKCE
            if self.token_error or form.get("code") != "fake-code" or not pkce_ok:
                return httpx.Response(400, json={"error": self.token_error or "invalid_grant"})
            self.access_n += 1
            body = {
                "access_token": f"fake-access-{self.access_n}",
                "token_type": "Bearer",
                "expires_in": 3599,
            }
            if host == "oauth2.googleapis.com":
                body["scope"] = self.google_scope
                if GMAIL_SCOPE in self.google_scope:
                    body["refresh_token"] = "fake-refresh-token"
            return httpx.Response(200, json=body)
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer fake-access"):
            return httpx.Response(401, json={"error": "unauthorized"})
        if (host, path) == ("openidconnect.googleapis.com", "/v1/userinfo"):
            return httpx.Response(200, json=self.people["google"])
        if (host, path) == ("api.linkedin.com", "/v2/userinfo"):
            return httpx.Response(200, json=self.people["linkedin"])
        if (host, path) == ("api.github.com", "/user"):
            return httpx.Response(200, json=self.people["github"])
        if (host, path) == ("api.github.com", "/user/emails"):
            return httpx.Response(200, json=self.github_emails)
        if host == "gmail.googleapis.com" and path == "/gmail/v1/users/me/messages":
            return httpx.Response(200, json={"messages": [{"id": m} for m in self.gmail_messages]})
        if host == "gmail.googleapis.com" and path.startswith("/gmail/v1/users/me/messages/"):
            mid = path.rsplit("/", 1)[1]
            if mid not in self.gmail_messages:
                return httpx.Response(404, json={"error": "not found"})
            raw = base64.urlsafe_b64encode(self.gmail_messages[mid]).decode().rstrip("=")
            return httpx.Response(200, json={"id": mid, "raw": raw})
        return httpx.Response(404, json={"error": f"unexpected {host}{path}"})


def _revoke_handler(fake: FakeProviders):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com" and request.url.path == "/revoke":
            fake.requests.append(request)
            return httpx.Response(200, json={})
        return fake(request)

    return handler


def make_env(
    monkeypatch, providers=("google", "github", "linkedin"), secret: bool = True, gmail_connect: bool = True
) -> None:
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")
    # DR-029: Gmail connect is off by default in the app; the auth suite turns it on to keep testing that flow.
    monkeypatch.setenv("JOBLENS_GMAIL_CONNECT", "1" if gmail_connect else "")
    for p in providers:
        monkeypatch.setenv(f"JOBLENS_{p.upper()}_CLIENT_ID", f"fake-{p}-client-id")
        monkeypatch.setenv(f"JOBLENS_{p.upper()}_CLIENT_SECRET", f"fake-{p}-client-secret")
    if secret:
        monkeypatch.setenv("JOBLENS_SECRET_KEY", FAKE_SECRET_KEY)
    get_settings.cache_clear()


def make_client(tmp_path) -> TestClient:
    settings = Settings(
        PUBLIC_BASE_URL=BASE + "/", JOBLENS_DB_PATH=tmp_path / "auth.db", JOBLENS_LLM_ENABLED="0"
    )
    return TestClient(create_app(settings), base_url="https://testserver")


@pytest.fixture
def fake():
    f = FakeProviders()
    http.set_transport(httpx.MockTransport(_revoke_handler(f)))
    yield f
    http.set_transport(None)
    get_settings.cache_clear()


def login(c: TestClient, provider: str, next_: str | None = "/feed", gmail: bool = False) -> dict[str, str]:
    params = {}
    if next_ is not None:
        params["next"] = next_
    if gmail:
        params["gmail"] = "1"
    r = c.get(f"/auth/login/{provider}", params=params, follow_redirects=False)
    assert r.status_code == 302, r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    q["_location"] = r.headers["location"]
    return q


def sign_in(c: TestClient, provider: str, next_: str | None = "/feed", gmail: bool = False) -> httpx.Response:
    q = login(c, provider, next_, gmail)
    return c.get(
        f"/auth/callback/{provider}",
        params={"code": "fake-code", "state": q["state"]},
        follow_redirects=False,
    )


def db(c: TestClient):
    return c.app.state.db


# ------------------------------------------------------------------------------------------------ providers


def test_providers_disabled_show_coming_soon(tmp_path, monkeypatch, fake):
    make_env(monkeypatch, providers=(), secret=False)
    with make_client(tmp_path) as c:
        body = c.get("/api/auth/providers").json()
        assert body["user"] is None
        assert [(p["id"], p["enabled"], p["gmail"]) for p in body["providers"]] == [
            ("google", False, False),
            ("github", False, False),
            ("linkedin", False, False),
        ]
        r = c.get("/auth/login/google", headers={"accept": "application/json"}, follow_redirects=False)
        assert r.status_code == 404 and r.json()["error"] == "coming_soon"
        r = c.get("/auth/login/linkedin", follow_redirects=False)
        assert r.status_code == 404 and "coming soon" in r.text.lower() and "Traceback" not in r.text
        r = c.get("/auth/callback/github?code=x&state=y", headers={"accept": "application/json"})
        assert r.status_code == 404 and r.json()["error"] == "coming_soon"
        assert c.get("/auth/login/myspace", headers={"accept": "application/json"}).status_code == 404
    assert fake.requests == []


def test_one_provider_enabled_and_gmail_needs_secret(tmp_path, monkeypatch, fake):
    make_env(monkeypatch, providers=("google",), secret=False)
    with make_client(tmp_path) as c:
        provs = {p["id"]: p for p in c.get("/api/auth/providers").json()["providers"]}
        assert provs["google"]["enabled"] and not provs["google"]["gmail"] and not provs["github"]["enabled"]
        # sign-in works without JOBLENS_SECRET_KEY (ephemeral state key) but Gmail is unavailable
        assert sign_in(c, "google").status_code == 303
        r = c.get(
            "/auth/login/google?gmail=1", headers={"accept": "application/json"}, follow_redirects=False
        )
        assert r.status_code == 404 and r.json()["error"] == "coming_soon"


# ------------------------------------------------------------------------------------------------ round trips


@pytest.mark.parametrize("provider", ["google", "github", "linkedin"])
def test_full_round_trip(tmp_path, monkeypatch, fake, provider):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        q = login(c, provider, "/feed?tab=new")
        assert q["redirect_uri"] == f"{BASE}/auth/callback/{provider}"
        assert q["client_id"] == f"fake-{provider}-client-id"
        assert q["response_type"] == "code"
        if provider == "linkedin":  # LinkedIn's web flow rejects PKCE with 401 invalid_client
            assert "code_challenge" not in q and "code_challenge_method" not in q
        else:
            assert q["code_challenge_method"] == "S256"
        assert "client_secret" not in q["_location"]
        state_cookie = c.cookies.get("jl_oauth")
        assert state_cookie and q["state"] not in state_cookie.split(".")[1]
        r = c.get(
            f"/auth/callback/{provider}",
            params={"code": "fake-code", "state": q["state"]},
            follow_redirects=False,
        )
        assert r.status_code == 303 and r.headers["location"] == "/feed?tab=new"
        set_cookie = ",".join(r.headers.get_list("set-cookie"))
        assert "jl_sid=" in set_cookie and "HttpOnly" in set_cookie and "Secure" in set_cookie
        assert "samesite=lax" in set_cookie.lower()
        # PKCE: the verifier sent to the token endpoint hashes to the challenge sent to the browser
        token_req = next(rq for rq in fake.requests if rq.method == "POST")
        form = {k: v[0] for k, v in parse_qs(token_req.content.decode()).items()}
        if provider == "linkedin":
            assert "code_verifier" not in form
        else:
            digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(
                b"="
            )
            assert digest.decode() == q["code_challenge"]
        assert form["redirect_uri"] == f"{BASE}/auth/callback/{provider}"
        assert form["client_secret"] == f"fake-{provider}-client-secret"
        conn = db(c)
        ident = conn.execute(
            "SELECT user_id, subject FROM identities WHERE provider = ?", (provider,)
        ).fetchone()
        assert ident is not None
        uid = ident[0]
        token = c.cookies.get("jl_sid")
        sess = conn.execute(
            "SELECT user_id, expires_at FROM sessions WHERE id = ?", (token_hash(token),)
        ).fetchone()
        assert sess[0] == uid and sess[1] > (now_utc() + timedelta(days=29)).strftime("%Y-%m-%dT%H:%M:%SZ")
        me = c.get("/api/auth/providers").json()["user"]
        assert me["id"] == uid and me["google_gmail"] is False and me["providers"] == [provider]
        if provider != "github":
            assert me["email"] == "asha.fictional@example.org"
        # Signing in again reuses the identity
        assert sign_in(c, provider).status_code == 303
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1


def test_state_mismatch_and_missing_cookie_rejected(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        q = login(c, "google")
        r = c.get(
            "/auth/callback/google", params={"code": "fake-code", "state": "forged"}, follow_redirects=False
        )
        assert r.status_code == 400 and "Traceback" not in r.text
        assert fake.requests == []  # never reached the token endpoint
        # A google state cookie can't complete a GitHub callback
        q = login(c, "google")
        r = c.get(
            "/auth/callback/github",
            params={"code": "fake-code", "state": q["state"]},
            headers={"accept": "application/json"},
        )
        assert r.status_code == 400 and r.json()["error"] == "state_expired"
        # No cookie at all (e.g. a link replayed in another browser)
        c.cookies.clear()
        r = c.get("/auth/callback/google", params={"code": "fake-code", "state": q["state"]})
        assert r.status_code == 400
        # A tampered cookie
        q = login(c, "google")
        body, mac = c.cookies.get("jl_oauth").rsplit(".", 1)
        c.cookies.set("jl_oauth", body + "." + mac[::-1], domain="testserver.local", path="/auth/callback")
        r = c.get(
            "/auth/callback/google",
            params={"code": "fake-code", "state": q["state"]},
            headers={"accept": "application/json"},
        )
        assert r.status_code == 400
        assert db(c).execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 0


def test_provider_errors_are_friendly(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        q = login(c, "linkedin")
        r = c.get("/auth/callback/linkedin", params={"error": "access_denied", "state": q["state"]})
        assert r.status_code == 400 and "cancelled" in r.text
        fake.token_error = "invalid_client"
        r = sign_in(c, "linkedin")
        assert (
            r.status_code == 400 and "Traceback" not in r.text and "fake-linkedin-client-secret" not in r.text
        )
        fake.token_error = None
        fake.raise_timeout = True
        q = login(c, "github")
        r = c.get(
            "/auth/callback/github",
            params={"code": "fake-code", "state": q["state"]},
            headers={"accept": "application/json"},
        )
        assert r.status_code == 400 and r.json()["error"] == "provider_error"
        assert db(c).execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 0


# ------------------------------------------------------------------------------------------------ next


@pytest.mark.parametrize(
    "value, expected",
    [
        ("/feed", "/feed"),
        ("/p/3?x=1#top", "/p/3?x=1#top"),
        (None, "/"),
        ("", "/"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example/", "/"),
        ("javascript:alert(1)", "/"),
        ("feed", "/"),
        ("/ok\r\nSet-Cookie: x=1", "/"),
        ("/" + "a" * 600, "/"),
    ],
)
def test_safe_next(value, expected):
    assert safe_next(value) == expected


def test_open_redirect_blocked_end_to_end(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        r = sign_in(c, "google", next_="//evil.example/steal")
        assert r.status_code == 303 and r.headers["location"] == "/"
        r = sign_in(c, "github", next_="https://evil.example/")
        assert r.headers["location"] == "/"


# ------------------------------------------------------------------------------------------------ guest upgrade


def _raw(**kw) -> RawJob:
    base = dict(
        source_id="x",
        external_id="",
        title="Data Analyst (fictional)",
        company_name="Fictional Gadgets Pvt Ltd",
        location_raw="Pune, India",
        apply_url="https://example.org/fictional/jobs/42",
        description_html="<p>Synthetic test job.</p>",
    )
    base.update(kw)
    return RawJob(**base)


def _guest_with_data(conn) -> tuple[str, str, dict[str, int]]:
    token, sid = new_guest_session(conn)
    pid = conn.execute(
        "INSERT INTO profiles(session_id, resume_sha256, profile_json, preferences_json, parser)"
        " VALUES (?, 'fictional-sha', '{}', '{}', 'rules')",
        (sid,),
    ).lastrowid
    ensure_source(conn, "greenhouse", "ats")
    upsert_jobs(
        conn,
        [normalize(_raw(source_id="greenhouse", external_id="gh-1", apply_url="https://example.org/pub/1"))],
    )
    pub = conn.execute("SELECT id FROM jobs WHERE owner_user_id IS NULL").fetchone()[0]
    conn.execute("INSERT INTO saved_jobs(session_id, job_id, status) VALUES (?, ?, 'applied')", (sid, pub))
    priv = add_user_job(conn, Owner(session_id=sid), _raw(), via="paste", platform="web")
    run = start_sync_run(conn, Owner(session_id=sid), via="paste")
    return token, sid, {"profile": pid, "public": pub, "private": priv.job_id, "run": run}


def test_guest_upgrade_moves_data(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, guest_sid, ids = _guest_with_data(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        assert sign_in(c, "google").status_code == 303
        new_token = c.cookies.get("jl_sid")
        assert new_token != token  # a fresh session id on sign-in (no fixation)
        uid = conn.execute("SELECT user_id FROM identities WHERE provider = 'google'").fetchone()[0]
        new_sid = token_hash(new_token)
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = ?", (guest_sid,)).fetchone()[0] == 0
        assert tuple(
            conn.execute(
                "SELECT user_id, session_id FROM profiles WHERE id = ?", (ids["profile"],)
            ).fetchone()
        ) == (uid, new_sid)
        assert tuple(
            conn.execute(
                "SELECT user_id, session_id, status FROM saved_jobs WHERE job_id = ?", (ids["public"],)
            ).fetchone()
        ) == (uid, None, "applied")
        job = conn.execute(
            "SELECT owner_user_id, owner_session_id, fingerprint FROM jobs WHERE id = ?", (ids["private"],)
        ).fetchone()
        assert (job[0], job[1]) == (uid, None) and job[2].endswith(f":u{uid}")
        assert tuple(
            conn.execute(
                "SELECT user_id, session_id FROM user_jobs WHERE job_id = ?", (ids["private"],)
            ).fetchone()
        ) == (uid, None)
        assert tuple(
            conn.execute("SELECT user_id, session_id FROM sync_runs WHERE id = ?", (ids["run"],)).fetchone()
        ) == (uid, None)
        # The tracker and profile APIs see the moved data through the new cookie
        saved = c.get("/api/saved").json()["items"]
        assert [s["job_id"] for s in saved] == [ids["public"]]
        # The 24 h guest purge leaves signed-in data alone
        purge_expired(conn, now=now_utc() + timedelta(days=2))
        assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["private"],)).fetchone()[0] == 1
        # The same private job brought in again by the user dedupes onto the moved row
        again = add_user_job(conn, Owner(user_id=uid), _raw(), via="paste", platform="web")
        assert again.job_id == ids["private"] and not again.created


def test_second_guest_merges_duplicates_into_existing_user(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, _, ids = _guest_with_data(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        sign_in(c, "google")
        uid = conn.execute("SELECT user_id FROM identities").fetchone()[0]
        c.post("/auth/logout", headers={"accept": "application/json"})
        # a new guest session in the same browser brings in the same private job and saves the same public job
        token2, sid2 = new_guest_session(conn)
        conn.execute("INSERT INTO saved_jobs(session_id, job_id) VALUES (?, ?)", (sid2, ids["public"]))
        dup = add_user_job(conn, Owner(session_id=sid2), _raw(), via="paste", platform="web")
        assert dup.job_id != ids["private"]
        c.cookies.set("jl_sid", token2, domain="testserver.local")
        sign_in(c, "linkedin")  # same verified email -> same user
        assert conn.execute("SELECT user_id FROM identities WHERE provider = 'linkedin'").fetchone()[0] == uid
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (dup.job_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM saved_jobs WHERE user_id = ?", (uid,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM user_jobs WHERE user_id = ?", (uid,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM saved_jobs WHERE session_id IS NOT NULL").fetchone()[0] == 0


def test_email_linking_rules(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "linkedin")
        sign_in(c, "google")  # verified, same email -> linked
        sign_in(c, "github")  # GitHub never links by email -> its own user, email left empty
        rows = dict(conn.execute("SELECT provider, user_id FROM identities").fetchall())
        assert rows["google"] == rows["linkedin"] != rows["github"]
        assert conn.execute("SELECT email FROM users WHERE id = ?", (rows["github"],)).fetchone()[0] is None
        # unverified Google email doesn't link
        fake.people["google"] = {
            "sub": "g-999",
            "email": "asha.fictional@example.org",
            "email_verified": False,
        }
        sign_in(c, "google")
        other = conn.execute("SELECT user_id FROM identities WHERE subject = 'g-999'").fetchone()[0]
        assert other not in (rows["google"], rows["github"])


# ------------------------------------------------------------------------------------------------ sign-out


def test_logout_keeps_profile_for_next_sign_in(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        token, _, ids = _guest_with_data(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        sign_in(c, "github")
        sid = token_hash(c.cookies.get("jl_sid"))
        r = c.post("/auth/logout", headers={"accept": "application/json"})
        assert r.json() == {"signed_out": True}
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = ?", (sid,)).fetchone()[0] == 0
        assert (
            conn.execute("SELECT session_id FROM profiles WHERE id = ?", (ids["profile"],)).fetchone()[0]
            is None
        )
        assert c.get("/api/auth/providers").json()["user"] is None
        r = c.post("/auth/logout?next=//evil.example", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        sign_in(c, "github")
        new_sid = token_hash(c.cookies.get("jl_sid"))
        assert (
            conn.execute("SELECT session_id FROM profiles WHERE id = ?", (ids["profile"],)).fetchone()[0]
            == new_sid
        )


# ------------------------------------------------------------------------------------------------ tokens + delete


def test_state_signing_and_token_encryption(monkeypatch):
    make_env(monkeypatch)
    s = get_settings()
    tok = crypto.sign(s, {"s": "abc"})
    assert crypto.unsign(s, tok, 600)["s"] == "abc"
    assert crypto.unsign(s, tok + "x", 600) is None
    assert crypto.unsign(s, tok, -1) is None  # expired
    other = Settings(JOBLENS_SECRET_KEY="another-fictional-secret-key-0123456789")
    assert crypto.unsign(other, tok, 600) is None
    enc = crypto.encrypt(s, "fake-refresh-token")
    assert enc and "fake-refresh-token" not in enc and crypto.decrypt(s, enc) == "fake-refresh-token"
    assert crypto.decrypt(other, enc) is None
    short = Settings(JOBLENS_SECRET_KEY="too-short")
    assert crypto.secret_key(short) is None and crypto.encrypt(short, "x") is None
    v, ch = crypto.pkce_pair()
    assert 43 <= len(v) <= 128 and ch == base64.urlsafe_b64encode(
        hashlib.sha256(v.encode()).digest()
    ).decode().rstrip("=")


def test_gmail_consent_stores_encrypted_grant(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.google_scope = f"openid email {GMAIL_SCOPE}"
    with make_client(tmp_path) as c:
        q = login(c, "google", None, gmail=True)
        assert (
            GMAIL_SCOPE in q["scope"].split() and q["access_type"] == "offline" and q["prompt"] == "consent"
        )
        r = c.get(
            "/auth/callback/google", params={"code": "fake-code", "state": q["state"]}, follow_redirects=False
        )
        assert r.status_code == 303 and r.headers["location"] == "/connect"
        row = db(c).execute("SELECT scope, refresh_token_enc, access_token_enc FROM oauth_grants").fetchone()
        assert (
            GMAIL_SCOPE in row[0]
            and row[1]
            and "fake-refresh-token" not in row[1]
            and "fake-access" not in row[2]
        )
        assert c.get("/api/auth/providers").json()["user"]["google_gmail"] is True


def test_delete_me_signed_in_removes_everything_and_revokes(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.google_scope = f"openid email {GMAIL_SCOPE}"
    with make_client(tmp_path) as c:
        conn = db(c)
        token, _, ids = _guest_with_data(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        sign_in(c, "google", gmail=True)
        sign_in(c, "github")  # a second account in the same browser: only the current one is deleted
        gh_uid = conn.execute("SELECT user_id FROM identities WHERE provider = 'github'").fetchone()[0]
        g_uid = conn.execute("SELECT user_id FROM identities WHERE provider = 'google'").fetchone()[0]
        sign_in(c, "google")
        r = c.delete("/api/me")
        assert r.status_code == 200, r.text
        deleted = r.json()["deleted"]
        assert deleted["users"] == 1 and deleted["oauth_grants"] == 1 and deleted["google_revoked"] == 1
        assert deleted["profiles"] == 1 and deleted["private_jobs"] == 1 and deleted["saved_jobs"] == 1
        for sql in (
            "SELECT COUNT(*) FROM users WHERE id = ?",
            "SELECT COUNT(*) FROM identities WHERE user_id = ?",
            "SELECT COUNT(*) FROM oauth_grants WHERE user_id = ?",
            "SELECT COUNT(*) FROM sessions WHERE user_id = ?",
            "SELECT COUNT(*) FROM user_jobs WHERE user_id = ?",
            "SELECT COUNT(*) FROM sync_runs WHERE user_id = ?",
            "SELECT COUNT(*) FROM jobs WHERE owner_user_id = ?",
        ):
            assert conn.execute(sql, (g_uid,)).fetchone()[0] == 0, sql
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id = ?", (ids["public"],)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (gh_uid,)).fetchone()[0] == 1
        revokes = fake.forms("oauth2.googleapis.com", "/revoke")
        assert revokes == [{"token": "fake-refresh-token"}]
        assert c.get("/api/auth/providers").json()["user"] is None
