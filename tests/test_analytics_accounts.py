"""B4: account, data and connect events (spec 5, 5.1, 6.1). Sign-in never sends $identify (a guest is followed into
its account only through `prev_guest`), the user's email is never sent, Delete my data queues the PostHog deletion
and forgets the id, and the Gmail / alert / paste / extension flows each send one event. Providers are fakes over
httpx.MockTransport (tests/test_auth.py); every account, email and job is fictional."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens import analytics
from joblens.alerts import parse as alert_parse
from joblens.analytics import identity
from joblens.auth import gmail, http
from joblens.auth.providers import GMAIL_SCOPE
from joblens.config import get_settings
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.profile.store import new_guest_session, token_hash
from tests.test_auth import (
    FakeProviders,
    _guest_with_data,
    _revoke_handler,
    login,
    make_client,
    make_env,
    sign_in,
)
from tests.test_gmail_sync import _email, _fake_parse

EMAIL = "asha.fictional@example.org"
FORBIDDEN = ("$identify", "$create_alias", "$merge_dangerously")
ALERTS = Path(__file__).parent / "fixtures" / "alerts"


@pytest.fixture
def providers(monkeypatch):
    f = FakeProviders()
    http.set_transport(httpx.MockTransport(_revoke_handler(f)))
    yield f
    gmail.wait_idle(10)
    http.set_transport(None)
    get_settings.cache_clear()


def _uid_hex(conn, provider: str) -> str:
    return conn.execute(
        "SELECT u.uid FROM users u JOIN identities i ON i.user_id = u.id WHERE i.provider = ?", (provider,)
    ).fetchone()[0]


def _one(rec, name: str) -> dict:
    found = rec.by(name)
    assert len(found) == 1, [e["event"] for e in rec.events]
    return found[0]


def _no_content(rec) -> None:
    dump = json.dumps(rec.events)
    assert EMAIL not in dump and "Asha" not in dump and "fake-access" not in dump and "fake-code" not in dump
    assert not [e for e in rec.events if e["event"] in FORBIDDEN]


def test_sign_in_sends_signed_in_with_prev_guest_and_never_identify(
    tmp_path, monkeypatch, providers, ph_events
):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        token, guest_sid, _ = _guest_with_data(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        guest = identity.guest_id(guest_sid)
        assert sign_in(c, "google").status_code == 303
        uid = _uid_hex(conn, "google")

        started = _one(ph_events, "signin_started")
        assert started["distinct_id"] == guest
        assert {k: started["properties"][k] for k in ("provider", "gmail", "link_mode")} == {
            "provider": "google",
            "gmail": False,
            "link_mode": False,
        }
        ev = _one(ph_events, "signed_in")
        assert ev["distinct_id"] == f"u_{uid}"
        p = ev["properties"]
        assert p["provider"] == "google" and p["new_user"] is True and p["gmail_granted"] is False
        assert p["moved_guest_data"] is True and p["prev_guest"] == guest
        assert p["signed_in"] is True and p["app"] == "joblens" and "$process_person_profile" not in p
        assert p["$set_once"] == {
            "signup_provider": "google",
            "signup_date": datetime.now(UTC).date().isoformat(),
        }
        assert p["$set"] == {
            "last_provider": "google",
            "gmail_connected": False,
            "providers_linked": ["google"],
        }

        # signed in again from a signed-in session: no prev_guest, not a new user, no $set_once
        assert sign_in(c, "google").status_code == 303
        again = ph_events.by("signed_in")[1]
        assert again["distinct_id"] == f"u_{uid}" and again["properties"]["new_user"] is False
        assert "prev_guest" not in again["properties"] and "$set_once" not in again["properties"]
        assert again["properties"]["moved_guest_data"] is False

        sid = token_hash(c.cookies.get("jl_sid"))
        r = c.post("/auth/logout", headers={"accept": "application/json"})
        assert r.json() == {"signed_out": True}
        out = _one(ph_events, "signed_out")
        assert out["distinct_id"] == f"u_{uid}" and sid
        # a second logout ends nothing and sends nothing
        c.post("/auth/logout", headers={"accept": "application/json"})
        assert len(ph_events.by("signed_out")) == 1
    _no_content(ph_events)


def test_internal_email_sets_the_internal_person_flag_without_the_email(
    tmp_path, monkeypatch, providers, ph_events
):
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_INTERNAL_EMAILS", "someone.else@example.org, ASHA.Fictional@example.org")
    with make_client(tmp_path) as c:
        assert sign_in(c, "google").status_code == 303
        ev = _one(ph_events, "signed_in")
        assert ev["properties"]["$set"]["$internal_or_test_user"] is True
        assert "prev_guest" not in ev["properties"]  # no session before: nothing to follow
    _no_content(ph_events)
    assert "ASHA" not in json.dumps(ph_events.events)


def test_not_internal_email_has_no_flag(tmp_path, monkeypatch, providers, ph_events):
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_INTERNAL_EMAILS", "someone.else@example.org")
    with make_client(tmp_path) as c:
        sign_in(c, "github")
        ev = _one(ph_events, "signed_in")
        assert "$internal_or_test_user" not in ev["properties"]["$set"]
        assert ev["properties"]["$set_once"]["signup_provider"] == "github"
    _no_content(ph_events)


def test_signin_failed_reasons(tmp_path, monkeypatch, providers, ph_events):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        q = login(c, "linkedin")
        r = c.get("/auth/callback/linkedin", params={"error": "access_denied", "state": q["state"]})
        assert r.status_code == 400
        q = login(c, "google")
        c.cookies.clear()  # the state cookie is gone (another browser, or more than 10 minutes)
        r = c.get("/auth/callback/google", params={"code": "fake-code", "state": q["state"]})
        assert r.status_code == 400
        q = login(c, "google")
        r = c.get("/auth/callback/google", params={"code": "fake-code", "state": "forged"})
        assert r.status_code == 400
        failed = [
            (e["properties"]["provider"], e["properties"]["reason"]) for e in ph_events.by("signin_failed")
        ]
        assert failed == [
            ("linkedin", "cancelled"),
            ("google", "state_expired"),
            ("google", "state_mismatch"),
        ]
        assert all(e["distinct_id"].startswith("v_") for e in ph_events.by("signin_failed"))
        assert ph_events.by("signed_in") == []
    _no_content(ph_events)


def test_unlinked_identity_and_link_mode(tmp_path, monkeypatch, providers, ph_events):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        sign_in(c, "google")
        uid = _uid_hex(conn, "google")
        # link GitHub (DR-021): not a sign-in, so no signed_in (spec 6.1 has no event for a completed link)
        r = c.get("/auth/login/github", params={"link": "1"}, follow_redirects=False)
        state = dict(httpx.URL(r.headers["location"]).params)["state"]
        started = ph_events.by("signin_started")[-1]
        assert started["properties"]["link_mode"] is True and started["distinct_id"] == f"u_{uid}"
        r = c.get(
            "/auth/callback/github", params={"code": "fake-code", "state": state}, follow_redirects=False
        )
        assert r.status_code == 303
        assert len(ph_events.by("signed_in")) == 1 and ph_events.by("signin_failed") == []
        # a link whose session changed before the provider answered
        r = c.get("/auth/login/linkedin", params={"link": "1"}, follow_redirects=False)
        state = dict(httpx.URL(r.headers["location"]).params)["state"]
        c.post("/auth/logout", headers={"accept": "application/json"})
        r = c.get("/auth/callback/linkedin", params={"code": "fake-code", "state": state})
        assert r.status_code == 400
        assert ph_events.by("signin_failed")[-1]["properties"]["reason"] == "link_session_changed"
        sign_in(c, "google")
        # unlink GitHub, sign out, then try to sign in with it again: refused (RA4-I1)
        assert c.post("/auth/unlink/github", headers={"accept": "application/json"}).status_code == 200
        c.post("/auth/logout", headers={"accept": "application/json"})
        r = sign_in(c, "github")
        assert r.status_code == 409
        fail = ph_events.by("signin_failed")[-1]
        assert (
            fail["properties"]["reason"] == "identity_unlinked" and fail["properties"]["provider"] == "github"
        )
    _no_content(ph_events)


def test_account_delete_queues_posthog_deletion_and_forgets_the_id(
    tmp_path, monkeypatch, providers, ph_events
):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        sign_in(c, "google")
        uid = _uid_hex(conn, "google")
        r = c.delete("/api/me")
        assert r.status_code == 200 and r.json()["deleted"]["users"] == 1
        ev = _one(ph_events, "data_deleted")
        assert ev["distinct_id"].startswith("d_") and len(ev["distinct_id"]) == 18
        assert ev["distinct_id"] != f"u_{uid}"
        p = ev["properties"]
        assert p["scope"] == "account" and p["$process_person_profile"] is False and p["signed_in"] is False
        row = conn.execute("SELECT distinct_id, attempts, found_at FROM analytics_deletions").fetchall()
        assert [tuple(x) for x in row] == [(f"u_{uid}", 0, None)]
        n = len(ph_events.events)
        analytics.track("job_saved", distinct_id=f"u_{uid}")
        assert len(ph_events.events) == n  # forgotten: dropped

        # a guest's Delete my data: one personless event, nothing queued (guests have no PostHog person)
        g = TestClient(c.app, base_url="https://testserver")
        token, _ = new_guest_session(conn)
        g.cookies.set("jl_sid", token)
        assert g.post("/delete", follow_redirects=False).status_code in (200, 303)
        guest_ev = ph_events.by("data_deleted")[-1]
        assert guest_ev["properties"]["scope"] == "guest" and guest_ev["distinct_id"].startswith("d_")
        assert guest_ev["distinct_id"] != ev["distinct_id"]
        assert conn.execute("SELECT COUNT(*) FROM analytics_deletions").fetchone()[0] == 1
    _no_content(ph_events)


def _public(conn, source: str, ext: str, title: str, company: str, url: str) -> None:
    ensure_source(conn, source, "ats")
    raw = RawJob(source_id=source, external_id=ext, title=title, company_name=company, source_url=url)
    upsert_jobs(conn, [normalize(raw)])


def _ext_job(i: int) -> dict:
    return {
        "external_id": f"40{i:08d}",
        "title": f"Backend Engineer {i}",
        "company": "Fictional Payments Pvt Ltd",
        "location": "Pune, Maharashtra, India (Hybrid)",
        "url": f"https://www.linkedin.com/jobs/view/40{i:08d}/",
        "description": "Build Python services. FICTIONAL test posting.",
    }


def test_gmail_alerts_paste_and_extension_events(tmp_path, monkeypatch, providers, ph_events):
    make_env(monkeypatch)
    providers.google_scope = f"openid email {GMAIL_SCOPE}"
    providers.gmail_messages = {"m1": _email(2, "a"), "m2": _email(1, "b")}
    monkeypatch.setattr(alert_parse, "parse_alert_email", _fake_parse)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        assert sign_in(c, "google", gmail=True).status_code == 303
        uid = _uid_hex(conn, "google")
        me = f"u_{uid}"
        assert _one(ph_events, "signed_in")["properties"]["gmail_granted"] is True
        assert _one(ph_events, "signed_in")["properties"]["$set"]["gmail_connected"] is True
        assert ph_events.by("signin_started")[0]["properties"]["gmail"] is True

        # Gmail sync (background): the account's id, no request data
        assert c.post("/api/gmail/sync").status_code == 202
        assert gmail.wait_idle(20)
        ev = _one(ph_events, "gmail_sync_finished")
        assert ev["distinct_id"] == me
        p = ev["properties"]
        assert (p["status"], p["items_seen"], p["items_new"]) == ("ok", 3, 3)
        assert p["$geoip_disable"] is True and "$ip" not in p and "$raw_user_agent" not in p

        # a pasted alert email
        data = (ALERTS / "linkedin_cards.eml").read_bytes()
        r = c.post("/api/alerts/import", files={"file": ("alert.eml", data, "message/rfc822")})
        assert r.status_code == 200, r.text
        ev = _one(ph_events, "alerts_imported")
        assert ev["distinct_id"] == me
        assert {k: ev["properties"][k] for k in ("platform", "seen", "added")} == {
            "platform": "linkedin",
            "seen": 4,
            "added": 4,
        }

        # a pasted link (already indexed: nothing fetched), then a refused one; the URL is never sent
        lever = "https://jobs.lever.co/tallowcraft/4f1d2c3b-aaaa-4bbb-8ccc-123456789abc"
        _public(conn, "lever", "tallowcraft:4f1d", "Product Designer", "Tallowcraft", lever)
        r = c.post("/api/paste", json={"url": lever + "/apply?lever-source=x"})
        assert r.status_code == 200, r.text
        r = c.post("/api/paste", json={"url": "ftp://files.fictional.example/job"})
        assert r.status_code == 422
        pasted = ph_events.by("link_pasted")
        assert [(e["properties"]["outcome"], e["properties"].get("public")) for e in pasted] == [
            ("linked", True),
            ("unsupported_url", None),
        ]
        assert all(e["distinct_id"] == me for e in pasted)

        # the browser extension: paired, then a batch, both under the owner's id (the extension has no cookie)
        code = c.post("/api/pairing").json()["code"]
        ext = TestClient(c.app, base_url="https://testserver")
        r = ext.post("/api/ext/pair", json={"code": code, "label": "Fictional laptop"})
        assert r.status_code == 201, r.text
        bearer = r.json()["token"]
        assert _one(ph_events, "extension_paired")["distinct_id"] == me
        r = ext.post(
            "/api/ext/jobs",
            json={"platform": "linkedin", "jobs": [_ext_job(1), _ext_job(2)]},
            headers={"Authorization": f"Bearer {bearer}"},
        )
        assert r.status_code == 200, r.text
        ev = _one(ph_events, "extension_jobs_received")
        assert ev["distinct_id"] == me
        assert {k: ev["properties"][k] for k in ("seen", "added")} == {"seen": 2, "added": 2}
        # a wrong pairing code sends nothing
        assert ext.post("/api/ext/pair", json={"code": "ABCD-2345"}).status_code == 400
        assert len(ph_events.by("extension_paired")) == 1

    dump = json.dumps(ph_events.events)
    assert "tallowcraft" not in dump and "files.fictional.example" not in dump and bearer not in dump
    assert code not in dump and "Fictionix" not in dump and "FICTIONAL-PRIVATE" not in dump
    _no_content(ph_events)


def test_guest_extension_and_alerts_use_the_guest_id(tmp_path, monkeypatch, providers, ph_events):
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        token, sid = new_guest_session(conn)
        c.cookies.set("jl_sid", token, domain="testserver.local")
        code = c.post("/api/pairing").json()["code"]
        ext = TestClient(c.app, base_url="https://testserver")
        assert ext.post("/api/ext/pair", json={"code": code}).status_code == 201
        ev = _one(ph_events, "extension_paired")
        assert ev["distinct_id"] == identity.guest_id(sid)
        assert ev["properties"]["$process_person_profile"] is False


def test_a_failing_posthog_deletion_queue_never_blocks_delete_my_data(
    tmp_path, monkeypatch, providers, ph_events
):
    """I4: queueing the PostHog deletion is best effort; the user's own deletion always goes ahead."""
    from joblens.analytics import deletions
    from joblens.auth import api as auth_api

    def broken(conn, did):
        raise sqlite3.OperationalError("database is locked")

    errors: list[tuple] = []
    monkeypatch.setattr(deletions, "queue", broken)
    monkeypatch.setattr(auth_api.log, "error", lambda msg, *a, **k: errors.append((msg, a, k)))
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        conn = c.app.state.db
        sign_in(c, "google")
        uid = _uid_hex(conn, "google")
        r = c.delete("/api/me")
        assert r.status_code == 200 and r.json()["deleted"]["users"] == 1
        assert conn.execute("SELECT COUNT(*) FROM users WHERE uid = ?", (uid,)).fetchone()[0] == 0
        assert [e[0] for e in errors] == ["analytics deletion not queued"]
        assert uid not in repr(errors)
