"""Plan A, task A4 (DR-021): one JobLens user can hold several sign-in methods (Google, GitHub, LinkedIn).

GET /auth/login/{provider}?link=1 starts a link from a signed-in session (the signed state carries the uid); the
callback in link mode attaches the identity to that user and keeps the current session (it never signs in, never
mints a session, never moves guest data). POST /auth/unlink/{provider} removes a method, never the last one;
unlinking Google also drops the Gmail grant (revoked best effort).

Providers are faked over httpx.MockTransport (tests.test_auth). All people, emails and tokens are fictional.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from joblens.auth import store
from joblens.auth.providers import GMAIL_SCOPE, Identity
from joblens.db import transaction
from joblens.profile.store import new_guest_session, token_hash
from tests.test_auth import db, fake, login, make_client, make_env, sign_in  # noqa: F401 (fixture)

JSON = {"accept": "application/json"}


@contextmanager
def auth_logs(caplog) -> Iterator[None]:
    """create_app's setup_logging cleared the root handlers (caplog's too): listen on the auth logger itself."""
    auth_log = logging.getLogger("joblens.auth")
    auth_log.addHandler(caplog.handler)
    try:
        yield
    finally:
        auth_log.removeHandler(caplog.handler)


def _state(r) -> str:
    return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def link(c: TestClient, provider: str, next_: str | None = None, headers: dict | None = None):
    """Start a link (?link=1) and complete it at the fake provider. Returns the callback response."""
    params = {"link": "1"}
    if next_ is not None:
        params["next"] = next_
    r = c.get(f"/auth/login/{provider}", params=params, follow_redirects=False)
    assert r.status_code == 302, r.text
    state = _state(r)
    return c.get(
        f"/auth/callback/{provider}",
        params={"code": "fake-code", "state": state},
        headers=headers or {},
        follow_redirects=False,
    )


def uid_of(conn, provider: str, subject: str | None = None) -> int:
    sql, args = "SELECT user_id FROM identities WHERE provider = ?", [provider]
    if subject is not None:
        sql, args = sql + " AND subject = ?", [provider, subject]
    return int(conn.execute(sql, args).fetchone()[0])


def n_sessions(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]


def test_link_github_to_google_user(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        assert sign_in(c, "google").status_code == 303
        token = c.cookies.get("jl_sid")
        uid = uid_of(conn, "google")
        sessions = n_sessions(conn)
        r = link(c, "github")
        assert r.status_code == 303 and r.headers["location"] == "/account"
        assert "jl_sid=" not in ",".join(r.headers.get_list("set-cookie"))  # the current session is kept
        assert c.cookies.get("jl_sid") == token and n_sessions(conn) == sessions
        assert uid_of(conn, "github") == uid
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1
        me = c.get("/api/auth/providers").json()["user"]
        assert me["id"] == uid and sorted(me["providers"]) == ["github", "google"]
        # next is honoured (and guarded)
        fake.people["linkedin"]["sub"] = "li-201"
        r = link(c, "linkedin", next_="/p/1/feed")
        assert r.status_code == 303 and r.headers["location"] == "/p/1/feed"
        fake.people["linkedin"]["sub"] = "li-202"
        assert link(c, "linkedin", next_="//evil.example").headers["location"] == "/account"


def test_link_fills_missing_email_from_verified_provider(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        fake.github_emails = []  # a GitHub account without a verified email: the user has none
        sign_in(c, "github")
        uid = uid_of(conn, "github")
        assert conn.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()[0] is None
        assert link(c, "linkedin").status_code == 303
        assert conn.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()[0] == (
            "asha.fictional@example.org"
        )


def test_link_email_left_alone_when_unverified_or_taken(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        # another user already has the email
        fake.people["google"] = {
            "sub": "g-other",
            "email": "shared.fictional@example.org",
            "email_verified": True,
        }
        sign_in(c, "google")
        c.post("/auth/logout", headers=JSON)
        fake.github_emails = []
        sign_in(c, "github")
        uid = uid_of(conn, "github")
        fake.people["linkedin"] = {
            "sub": "li-9",
            "email": "shared.fictional@example.org",
            "email_verified": True,
        }
        assert link(c, "linkedin").status_code == 303
        assert uid_of(conn, "linkedin") == uid
        assert conn.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()[0] is None
        # an unverified email never fills users.email
        fake.people["google"] = {
            "sub": "g-unverified",
            "email": "new.fictional@example.org",
            "email_verified": False,
        }
        assert link(c, "google").status_code == 303
        assert uid_of(conn, "google", "g-unverified") == uid
        assert conn.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()[0] is None


def test_link_refuses_identity_of_other_user(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        fake.github_emails = []  # no shared verified email, so Google can't link to A by email
        sign_in(c, "github")  # user A owns the GitHub identity
        a = uid_of(conn, "github")
        c.post("/auth/logout", headers=JSON)
        sign_in(c, "google")  # user B
        b = uid_of(conn, "google")
        token = c.cookies.get("jl_sid")
        assert a != b
        r = link(c, "github", headers=JSON)
        assert r.status_code == 409
        assert r.json() == {
            "error": "identity_taken",
            "detail": "That GitHub account is already linked to another JobLens account.",
        }
        assert uid_of(conn, "github") == a  # unchanged
        assert c.cookies.get("jl_sid") == token and store.session_user(conn, token) == b
        r = link(c, "github")  # the HTML error page
        assert r.status_code == 409 and "Traceback" not in r.text
        assert "already linked to another JobLens account" in r.text and "GitHub" in r.text
        assert "fake-access" not in r.text and "fake-code" not in r.text
        # store level
        ident = Identity("github", "300", None, False, None)
        with pytest.raises(store.IdentityTaken):
            store.link_identity(conn, b, ident)


def test_link_same_identity_is_noop(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")
        uid = uid_of(conn, "google")
        before = conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0]
        r = link(c, "google")
        assert r.status_code == 303 and r.headers["location"] == "/account"
        assert conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0] == before
        ident = Identity("google", "g-100", "asha.fictional@example.org", True, "Asha Test")
        assert store.link_identity(conn, uid, ident) == "already"
        assert store.link_identity(conn, uid, Identity("github", "300", None, False, None)) == "linked"
        assert store.link_identity(conn, uid, Identity("github", "300", None, False, None)) == "already"


def test_link_requires_signed_in_session(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        # no session at all
        r = c.get("/auth/login/github?link=1", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/connect"
        assert "jl_oauth" not in ",".join(r.headers.get_list("set-cookie"))
        # a guest session
        token, _ = new_guest_session(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        r = c.get("/auth/login/github?link=1", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/connect"
        assert fake.requests == []
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 0
        # unlink needs a signed-in session too
        r = c.post("/auth/unlink/github", headers=JSON)
        assert r.status_code == 401 and r.json()["error"] == "sign_in"
        r = c.post("/auth/unlink/github", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/connect"
        # unknown provider
        assert c.post("/auth/unlink/myspace", headers=JSON).status_code == 404


def test_link_state_uid_mismatch_rejected(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")  # user A starts linking GitHub
        a = uid_of(conn, "google")
        r = c.get("/auth/login/github", params={"link": "1"}, follow_redirects=False)
        assert r.status_code == 302
        state = _state(r)
        link_cookie = c.cookies.get("jl_oauth")
        # ...then signs out and someone else (user B, LinkedIn with another email) signs in in the same browser
        c.post("/auth/logout", headers=JSON)
        fake.people["linkedin"] = {"sub": "li-b", "email": "bo.fictional@example.org", "email_verified": True}
        sign_in(c, "linkedin")
        b = uid_of(conn, "linkedin")
        assert a != b
        token = c.cookies.get("jl_sid")
        n_requests = len(fake.requests)
        c.cookies.set("jl_oauth", link_cookie, domain="testserver.local", path="/auth/callback")
        r = c.get(
            "/auth/callback/github",
            params={"code": "fake-code", "state": state},
            headers=JSON,
            follow_redirects=False,
        )
        assert r.status_code == 400 and r.json()["error"] == "link_session_changed"
        assert len(fake.requests) == n_requests  # the code was never exchanged
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE provider = 'github'").fetchone()[0] == 0
        assert c.cookies.get("jl_sid") == token and store.session_user(conn, token) == b
        # signed out entirely: rejected too
        c.cookies.delete("jl_sid", domain="testserver.local")
        c.cookies.set("jl_oauth", link_cookie, domain="testserver.local", path="/auth/callback")
        r = c.get("/auth/callback/github", params={"code": "fake-code", "state": state}, headers=JSON)
        assert r.status_code == 400 and r.json()["error"] == "link_session_changed"
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE provider = 'github'").fetchone()[0] == 0


def test_unlink_refuses_last_method(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "github")
        uid = uid_of(conn, "github")
        r = c.post("/auth/unlink/github", headers=JSON)
        assert r.status_code == 409
        assert r.json() == {"error": "last_identity", "detail": "You can't remove your only sign-in method."}
        r = c.post("/auth/unlink/github", follow_redirects=False)
        assert (
            r.status_code == 409 and "remove your only sign-in method" in r.text and "Traceback" not in r.text
        )
        assert uid_of(conn, "github") == uid
        with pytest.raises(store.LastIdentity):
            store.unlink_identity(conn, uid, "github")
        # a provider the user doesn't have: nothing to remove
        r = c.post("/auth/unlink/linkedin", headers=JSON)
        assert r.status_code == 200 and r.json()["unlinked"] is False
        assert store.unlink_identity(conn, uid, "linkedin") is False
        # two methods: one can go (HTML: 303 /account), then the other is the last
        assert link(c, "linkedin").status_code == 303
        # the app's CSRF origin check guards the form post
        r = c.post("/auth/unlink/github", headers={"origin": "https://evil.example"}, follow_redirects=False)
        assert r.status_code == 403 and uid_of(conn, "github") == uid
        r = c.post("/auth/unlink/github", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/account"
        assert c.get("/api/auth/providers").json()["user"]["providers"] == ["linkedin"]
        assert c.post("/auth/unlink/linkedin", headers=JSON).status_code == 409


def test_unlink_removes_every_identity_of_the_provider(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "github")
        uid = uid_of(conn, "github")
        assert store.link_identity(conn, uid, Identity("google", "g-a", None, False, None)) == "linked"
        assert store.link_identity(conn, uid, Identity("google", "g-b", None, False, None)) == "linked"
        r = c.post("/auth/unlink/google", headers=JSON)
        assert r.status_code == 200 and r.json()["unlinked"] is True
        assert r.json()["providers"] == ["github"]
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE provider = 'google'").fetchone()[0] == 0
        # only Google identities left: removing them all would leave none
        assert store.link_identity(conn, uid, Identity("google", "g-c", None, False, None)) == "linked"
        assert store.link_identity(conn, uid, Identity("google", "g-d", None, False, None)) == "linked"
        assert store.unlink_identity(conn, uid, "github") is True
        with pytest.raises(store.LastIdentity):
            store.unlink_identity(conn, uid, "google")
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE user_id = ?", (uid,)).fetchone()[0] == 2


def test_unlink_google_drops_gmail_grant(tmp_path, monkeypatch, fake, caplog):  # noqa: F811
    make_env(monkeypatch)
    fake.google_scope = f"openid email {GMAIL_SCOPE}"
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google", gmail=True)
        uid = uid_of(conn, "google")
        assert c.get("/api/auth/providers").json()["user"]["google_gmail"] is True
        assert link(c, "github").status_code == 303
        with auth_logs(caplog):
            r = c.post("/auth/unlink/google", headers=JSON)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["unlinked"] is True and body["google_revoked"] is True and body["providers"] == ["github"]
        assert conn.execute("SELECT COUNT(*) FROM oauth_grants WHERE user_id = ?", (uid,)).fetchone()[0] == 0
        assert fake.forms("oauth2.googleapis.com", "/revoke") == [{"token": "fake-refresh-token"}]
        me = c.get("/api/auth/providers").json()["user"]
        assert me["id"] == uid and me["providers"] == ["github"] and me["google_gmail"] is False
        assert "fake-refresh-token" not in r.text
        # log lines carry provider names and the uid only, never a token
        lines = [rec for rec in caplog.records if rec.getMessage() == "identity unlinked"]
        assert lines and lines[-1].provider == "google" and lines[-1].user_id == uid
        assert "fake-" not in caplog.text and all("fake-" not in str(vars(rec)) for rec in caplog.records)


def test_link_mode_never_asks_for_gmail(tmp_path, monkeypatch, fake):  # noqa: F811
    """RA4-X: Gmail is its own grant (/auth/login/google?gmail=1). Link mode ignores ?gmail=1: no gmail.readonly,
    no offline access, and nothing a Google link returns is stored as a grant."""
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "github")
        uid = uid_of(conn, "github")
        r = c.get("/auth/login/google", params={"link": "1", "gmail": "1"}, follow_redirects=False)
        assert r.status_code == 302
        query = parse_qs(urlsplit(r.headers["location"]).query)
        assert GMAIL_SCOPE not in query["scope"][0] and "access_type" not in query
        assert query["prompt"] == [
            "select_account"
        ]  # the plain sign-in prompt, not consent for offline access
        fake.google_scope = f"openid email {GMAIL_SCOPE}"  # even a token answer that carries the scope
        r = c.get(
            "/auth/callback/google", params={"code": "fake-code", "state": _state(r)}, follow_redirects=False
        )
        assert r.status_code == 303 and r.headers["location"] == "/account"
        assert uid_of(conn, "google") == uid
        assert conn.execute("SELECT COUNT(*) FROM oauth_grants WHERE user_id = ?", (uid,)).fetchone()[0] == 0


def test_link_never_moves_guest_data_or_mints_a_session(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")
        token = c.cookies.get("jl_sid")
        sid = token_hash(token)
        before = {r[0] for r in conn.execute("SELECT id FROM sessions")}
        assert link(c, "github").status_code == 303
        assert {r[0] for r in conn.execute("SELECT id FROM sessions")} == before and sid in before


def test_linked_identity_signs_into_same_user(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")
        uid = uid_of(conn, "google")
        assert link(c, "github").status_code == 303
        c.post("/auth/logout", headers=JSON)
        assert c.get("/api/auth/providers").json()["user"] is None
        # later, a plain sign-in with the linked GitHub lands on the same user
        r = sign_in(c, "github")
        assert r.status_code == 303 and r.headers["location"] == "/feed"
        assert store.session_user(conn, c.cookies.get("jl_sid")) == uid
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1


# ------------------------------------------------------------------------------------ unlinked stays unlinked (RA4-I1)

UNLINKED_GOOGLE = (
    "This Google account was removed from a JobLens account. Sign in another way, then link it again from your"
    " account."
)


def plain_sign_in(c: TestClient, provider: str, headers: dict | None = None):
    """A normal sign-in (no link mode), optionally asking for JSON."""
    q = login(c, provider)
    return c.get(
        f"/auth/callback/{provider}",
        params={"code": "fake-code", "state": q["state"]},
        headers=headers or {},
        follow_redirects=False,
    )


def n_unlinks(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM identity_unlinks").fetchone()[0]


def test_unlinked_google_does_not_sign_back_in(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        assert sign_in(c, "google").status_code == 303  # users.email = the Google email
        uid = uid_of(conn, "google")
        assert link(c, "github").status_code == 303
        r = c.post("/auth/unlink/google", headers=JSON)
        assert r.status_code == 200 and r.json()["unlinked"] is True
        row = conn.execute("SELECT provider, subject, user_id, unlinked_at FROM identity_unlinks").fetchone()
        assert tuple(row)[:3] == ("google", "g-100", uid) and row[3]
        c.post("/auth/logout", headers=JSON)
        # a guest in this browser tries Google again: refused, no email linking, no new user, no session
        token, guest_sid = new_guest_session(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        sessions = {r[0] for r in conn.execute("SELECT id FROM sessions")}
        r = plain_sign_in(c, "google", headers=JSON)
        assert r.status_code == 409
        assert r.json() == {"error": "identity_unlinked", "detail": UNLINKED_GOOGLE}
        assert "jl_sid=" not in ",".join(r.headers.get_list("set-cookie"))
        assert c.cookies.get("jl_sid") == token and store.session_user(conn, token) is None
        assert {
            r[0] for r in conn.execute("SELECT id FROM sessions")
        } == sessions  # the guest session is untouched
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1
        assert [r[0] for r in conn.execute("SELECT provider FROM identities WHERE user_id = ?", (uid,))] == [
            "github"
        ]
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE provider = 'google'").fetchone()[0] == 0
        # the HTML error page says the same
        r = plain_sign_in(c, "google")
        assert r.status_code == 409 and "Traceback" not in r.text
        assert "This Google account was removed from a JobLens account." in r.text
        assert "fake-access" not in r.text and "fake-code" not in r.text
        # store level: no user, no session
        ident = Identity("google", "g-100", "asha.fictional@example.org", True, "Asha Test")
        with pytest.raises(store.UnlinkedIdentity):
            store.sign_in(conn, ident, None)
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1
        assert {r[0] for r in conn.execute("SELECT id FROM sessions")} == sessions
        # the linked GitHub still signs in
        assert sign_in(c, "github").status_code == 303
        assert store.session_user(conn, c.cookies.get("jl_sid")) == uid


def test_relinking_clears_the_unlink_tombstone(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")
        uid = uid_of(conn, "google")
        assert link(c, "github").status_code == 303
        assert c.post("/auth/unlink/google", headers=JSON).json()["unlinked"] is True
        assert n_unlinks(conn) == 1
        # the signed-in owner links Google again: the tombstone goes
        r = link(c, "google")
        assert r.status_code == 303 and r.headers["location"] == "/account"
        assert uid_of(conn, "google") == uid and n_unlinks(conn) == 0
        c.post("/auth/logout", headers=JSON)
        r = plain_sign_in(c, "google")
        assert r.status_code == 303
        assert store.session_user(conn, c.cookies.get("jl_sid")) == uid
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1


def test_unlinked_identity_never_auto_links_by_email(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")  # users.email = asha.fictional@example.org, LinkedIn's verified email too
        uid = uid_of(conn, "google")
        assert link(c, "linkedin").status_code == 303
        assert c.post("/auth/unlink/linkedin", headers=JSON).json()["unlinked"] is True
        assert [tuple(r) for r in conn.execute("SELECT provider, subject FROM identity_unlinks")] == [
            ("linkedin", "li-200")
        ]
        c.post("/auth/logout", headers=JSON)
        r = plain_sign_in(c, "linkedin", headers=JSON)
        assert r.status_code == 409
        assert r.json() == {
            "error": "identity_unlinked",
            "detail": "This LinkedIn account was removed from a JobLens account. Sign in another way, then link it"
            " again from your account.",
        }
        assert c.cookies.get("jl_sid") is None
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE provider = 'linkedin'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 1
        # find_or_create_user refuses before the EMAIL_LINKING email match
        ident = Identity("linkedin", "li-200", "asha.fictional@example.org", True, "Asha T")
        with transaction(conn), pytest.raises(store.UnlinkedIdentity):
            store.find_or_create_user(conn, ident)
        assert conn.execute("SELECT COUNT(*) FROM identities WHERE user_id = ?", (uid,)).fetchone()[0] == 1


def test_account_delete_drops_unlink_tombstones(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = db(c)
        sign_in(c, "google")
        uid = uid_of(conn, "google")
        assert link(c, "github").status_code == 303
        assert c.post("/auth/unlink/google", headers=JSON).json()["unlinked"] is True
        assert n_unlinks(conn) == 1
        r = c.delete("/api/me")
        assert r.status_code == 200, r.text
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (uid,)).fetchone()[0] == 0
        assert n_unlinks(conn) == 0  # the users-row cascade
        # the Google account is free again: it signs up as a new user
        assert plain_sign_in(c, "google").status_code == 303
        assert store.session_user(conn, c.cookies.get("jl_sid")) == uid_of(conn, "google")
        assert conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0] == 1
