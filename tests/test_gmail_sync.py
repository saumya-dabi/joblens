"""P6 Gmail job-alert sync over fake Google token + Gmail endpoints (httpx.MockTransport) on a tmp DB.

The alert parser (joblens.alerts.parse, written in parallel) is replaced by a tiny fake; every email, account and
job here is fictional.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from joblens.alerts import parse as alert_parse
from joblens.auth import gmail, http
from joblens.auth.providers import GMAIL_SCOPE
from joblens.auth.tokens import get_google_access_token
from joblens.config import get_settings
from joblens.ingest.models import RawJob
from tests.test_auth import FakeProviders, _revoke_handler, make_client, make_env, sign_in

BODY_MARKER = "FICTIONAL-PRIVATE-EMAIL-BODY-MARKER"


def _email(n_jobs: int, tag: str) -> bytes:
    return (
        f"From: Fictional Alerts <jobalerts-noreply@linkedin.com>\r\nSubject: {n_jobs} new jobs\r\n\r\n"
        f"{BODY_MARKER} tag={tag} n={n_jobs}\r\n"
    ).encode()


def _fake_parse(raw: bytes | str) -> alert_parse.AlertParse:
    text = raw.decode() if isinstance(raw, bytes) else raw
    tag = text.split("tag=")[1].split()[0]
    n = int(text.split("n=")[1].split()[0])
    jobs = [
        RawJob(
            source_id="x",
            external_id=f"{tag}-{i}",
            title=f"Fictional Role {tag}-{i}",
            company_name="Fictional Alerts Co",
            location_raw="Remote",
            apply_url=f"https://example.org/fictional/{tag}/{i}",
        )
        for i in range(n)
    ]
    return alert_parse.AlertParse(platform="linkedin", jobs=jobs)


@pytest.fixture
def fake(monkeypatch):
    f = FakeProviders()
    f.google_scope = f"openid email {GMAIL_SCOPE}"
    http.set_transport(httpx.MockTransport(_revoke_handler(f)))
    monkeypatch.setattr(alert_parse, "parse_alert_email", _fake_parse)
    yield f
    gmail.wait_idle(10)
    http.set_transport(None)
    get_settings.cache_clear()


def _sync(c) -> dict:
    r = c.post("/api/gmail/sync")
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert gmail.wait_idle(20)
    return c.get(f"/api/gmail/sync/{run_id}").json()


def _gmail_reqs(fake: FakeProviders) -> list[httpx.Request]:
    return [r for r in fake.requests if r.url.host == "gmail.googleapis.com"]


def test_sync_happy_path(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.gmail_messages = {"m1": _email(2, "a"), "m2": _email(1, "b"), "m3": _email(0, "c")}
    with make_client(tmp_path) as c:
        assert sign_in(c, "google", gmail=True).status_code == 303
        uid = c.get("/api/auth/providers").json()["user"]["id"]
        status = _sync(c)
        assert status["status"] == "ok" and status["error"] is None
        assert (status["items_seen"], status["items_new"]) == (3, 3)
        conn = c.app.state.db
        rows = conn.execute(
            "SELECT via, platform, external_ref FROM user_jobs WHERE user_id = ? ORDER BY external_ref",
            (uid,),
        ).fetchall()
        assert [tuple(r) for r in rows] == [("gmail", "linkedin", "m1")] * 2 + [("gmail", "linkedin", "m2")]
        owners = {
            r[0]
            for r in conn.execute("SELECT owner_user_id FROM jobs WHERE id IN (SELECT job_id FROM user_jobs)")
        }
        assert owners == {uid}
        listing = next(r for r in _gmail_reqs(fake) if r.url.path.endswith("/messages"))
        q = parse_qs(listing.url.query.decode())
        assert q["q"][0].startswith("newer_than:30d (") and "from:jobalerts-noreply@linkedin.com" in q["q"][0]
        assert q["maxResults"] == ["100"]
        fetches = [r for r in _gmail_reqs(fake) if "/messages/" in r.url.path]
        assert all(parse_qs(r.url.query.decode())["format"] == ["raw"] for r in fetches)
        assert all(r.headers["authorization"] == "Bearer fake-access-1" for r in _gmail_reqs(fake))
        # Email bodies are never stored
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        blob = (tmp_path / "auth.db").read_bytes()
        assert BODY_MARKER.encode() not in blob
        # A second sync skips the messages that already produced jobs (m3 had none, so it is fetched again)
        n_before = len(fake.requests)
        status = _sync(c)
        assert status["status"] == "ok" and status["items_new"] == 0
        fetched = [
            r.url.path.rsplit("/", 1)[1] for r in fake.requests[n_before:] if "/messages/" in r.url.path
        ]
        assert fetched == ["m3"]


def test_sync_needs_sign_in_and_grant(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.google_scope = "openid email"
    with make_client(tmp_path) as c:
        r = c.post("/api/gmail/sync")
        assert r.status_code == 401 and r.json()["error"] == "sign_in"
        sign_in(c, "github")
        r = c.post("/api/gmail/sync")
        assert r.status_code == 403 and r.json()["error"] == "connect_google"
        sign_in(c, "google")  # signed in with Google but without the Gmail scope
        r = c.post("/api/gmail/sync")
        assert r.status_code == 403 and r.json()["error"] == "connect_google"
        assert c.get("/api/gmail/sync/1").status_code == 404
    assert _gmail_reqs(fake) == []


def test_sync_refreshes_expired_token(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.gmail_messages = {"m1": _email(1, "r")}
    with make_client(tmp_path) as c:
        sign_in(c, "google", gmail=True)
        conn = c.app.state.db
        conn.execute("UPDATE oauth_grants SET access_expires_at = '2020-01-01T00:00:00Z'")
        status = _sync(c)
        assert status["status"] == "ok" and status["items_new"] == 1
        refresh = [
            f for f in fake.forms("oauth2.googleapis.com", "/token") if f["grant_type"] == "refresh_token"
        ]
        assert len(refresh) == 1 and refresh[0]["refresh_token"] == "fake-refresh-token"
        assert all(r.headers["authorization"] == "Bearer fake-access-r2" for r in _gmail_reqs(fake))
        uid = c.get("/api/auth/providers").json()["user"]["id"]
        # the refreshed token is stored (encrypted) and reused while valid
        assert get_google_access_token(conn, uid, c.app.state.settings) == "fake-access-r2"
        assert (
            len(
                [
                    f
                    for f in fake.forms("oauth2.googleapis.com", "/token")
                    if f["grant_type"] == "refresh_token"
                ]
            )
            == 1
        )
        assert "fake-access-r2" not in conn.execute("SELECT access_token_enc FROM oauth_grants").fetchone()[0]


def test_revoked_refresh_token_asks_to_reconnect(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        sign_in(c, "google", gmail=True)
        conn = c.app.state.db
        conn.execute("UPDATE oauth_grants SET access_expires_at = '2020-01-01T00:00:00Z'")
        fake.refresh_error = "invalid_grant"
        status = _sync(c)
        assert status["status"] == "error" and status["error"] == "connect_google"
        assert conn.execute("SELECT COUNT(*) FROM oauth_grants").fetchone()[0] == 0
        assert c.get("/api/auth/providers").json()["user"]["google_gmail"] is False
        assert c.post("/api/gmail/sync").status_code == 403


def test_gmail_api_rejection_ends_run_cleanly(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    fake.gmail_messages = {"m1": _email(1, "z")}
    with make_client(tmp_path) as c:
        sign_in(c, "google", gmail=True)
        c.app.state.db.execute("UPDATE oauth_grants SET access_expires_at = '2999-01-01T00:00:00Z'")
        # a stored access token Google no longer accepts -> 401 from Gmail
        from joblens.auth import crypto

        c.app.state.db.execute(
            "UPDATE oauth_grants SET access_token_enc = ?",
            (crypto.encrypt(c.app.state.settings, "stale-token"),),
        )
        status = _sync(c)
        assert status["status"] == "error" and status["error"] == "connect_google"


def test_disconnect_revokes_and_deletes_grant(tmp_path, monkeypatch, fake):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        sign_in(c, "google", gmail=True)
        r = c.post("/api/gmail/disconnect")
        assert r.json() == {"disconnected": True, "revoked": True}
        assert fake.forms("oauth2.googleapis.com", "/revoke") == [{"token": "fake-refresh-token"}]
        assert c.post("/api/gmail/sync").status_code == 403
