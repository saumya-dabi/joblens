"""B1: analytics core. Settings, the PostHog client wrapper, opaque ids and the test recorder (spec 5, 5.1, 6.1, 8)."""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from joblens import analytics
from joblens.analytics import client as ph_client
from joblens.analytics import identity
from joblens.analytics.testing import Recorder
from joblens.config import Settings
from joblens.db import connect, migrate
from tests.conftest import create_app

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
T0 = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def _request(ip: str = "203.0.113.7", ua: str = UA, cookies: str | None = None, app=None) -> Request:
    headers = [(b"user-agent", ua.encode())]
    if cookies:
        headers.append((b"cookie", cookies.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": headers,
        "client": (ip, 40000),
    }
    if app is not None:
        scope["app"] = app
    return Request(scope)


def _settings(tmp_path, **env) -> Settings:
    return Settings(JOBLENS_DB_PATH=tmp_path / "a.db", **env)


@pytest.fixture(autouse=True)
def _clean_analytics():
    analytics.use(None)
    yield
    analytics.shutdown(0.5)
    analytics.use(None)


# --- the switch ---------------------------------------------------------------------------------------------------


def test_settings_defaults(tmp_path):
    s = _settings(tmp_path)
    assert s.posthog_token is None
    assert s.posthog_host == "https://us.i.posthog.com"
    assert s.analytics_enabled is True
    assert s.posthog_delete_key is None
    assert s.posthog_project_id == 712125
    assert s.internal_ips == "80.225.247.159,127.0.0.1,::1"
    assert s.internal_emails == ""


def test_track_is_silent_without_a_token(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(identity, "for_request", lambda r: calls.append(r) or "v_x")
    analytics.init(_settings(tmp_path))
    assert analytics.enabled() is False
    assert analytics.track("x") is None
    assert analytics.track("x", request=_request()) is None
    assert calls == []  # ruling 8: disabled means no DB query and no hashing


def test_kill_switch_wins_over_a_token(tmp_path):
    analytics.init(_settings(tmp_path, JOBLENS_POSTHOG_TOKEN="phc_fake", JOBLENS_ANALYTICS="0"))
    assert analytics.enabled() is False


def test_track_never_raises_when_the_client_raises():
    class Boom:
        def capture(self, *a, **k):
            raise RuntimeError("resume text line that must not escape")

    analytics.use(Boom())
    assert analytics.track("x", distinct_id="g_" + "0" * 20) is None
    assert analytics.track("x", request=_request()) is None


def test_track_never_raises_when_identity_fails(ph_events, monkeypatch):
    def broken(request):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(identity, "for_request", broken)
    assert analytics.track("x", request=_request()) is None
    assert ph_events.events == []


# --- common properties ----------------------------------------------------------------------------------------------


def test_common_properties(ph_events):
    analytics.track("feed_viewed", request=_request(ip="203.0.113.7"))
    analytics.track("feed_viewed", request=_request(ip="80.225.247.159"))
    outside, inside = ph_events.by("feed_viewed")
    for e in (outside, inside):
        p = e["properties"]
        assert p["app"] == "joblens"
        assert isinstance(p["release"], str) and p["release"]
        assert p["signed_in"] is False
        assert p["is_demo"] is False
        assert p["$raw_user_agent"] == UA
        assert p["$process_person_profile"] is False
        assert re.fullmatch(r"v_[0-9a-f]{16}", e["distinct_id"])
        uuid.UUID(p["$session_id"])
    assert outside["properties"]["internal"] is False
    assert outside["properties"]["$ip"] == "203.0.113.7"
    assert inside["properties"]["internal"] is True


def test_signed_in_and_demo_flags(ph_events):
    req = _request()
    req.state.analytics_id = "u_" + "a" * 32
    req.state.analytics_is_demo = True
    analytics.track("job_viewed", request=req, set_props={"gmail_connected": True})
    (e,) = ph_events.events
    assert e["distinct_id"] == "u_" + "a" * 32
    assert e["properties"]["signed_in"] is True
    assert e["properties"]["is_demo"] is True
    assert "$process_person_profile" not in e["properties"]
    assert e["properties"]["$set"] == {"gmail_connected": True}
    analytics.track("job_viewed", request=req, props={"is_demo": False})
    assert ph_events.events[-1]["properties"]["is_demo"] is False  # the caller's value wins


def test_person_properties_only_for_accounts(ph_events):
    analytics.track("x", distinct_id="g_" + "1" * 20, set_props={"a": 1}, set_once={"b": 2})
    (e,) = ph_events.events
    assert "$set" not in e["properties"] and "$set_once" not in e["properties"]


def test_background_events_use_the_bound_id_else_the_server_id(ph_events):
    with analytics.bind("g_" + "2" * 20):
        analytics.track("deep_check_completed", props={"status": "done"})
    analytics.track("deep_check_completed")
    bound, server = ph_events.events
    assert bound["distinct_id"] == "g_" + "2" * 20
    assert server["distinct_id"] == "joblens-server"
    for e in (bound, server):
        assert e["properties"]["$geoip_disable"] is True
        assert e["properties"]["$process_person_profile"] is False
        assert "$ip" not in e["properties"]
    assert bound["properties"]["status"] == "done"


def test_background_events_of_ids_seen_on_internal_ips_are_internal(ph_events):
    gid = "g_" + "3" * 20
    analytics.track("resume_uploaded", request=_request(ip="127.0.0.1"), distinct_id=gid)
    analytics.track("deep_check_completed", distinct_id=gid)
    analytics.track("deep_check_completed", distinct_id="g_" + "4" * 20)
    seen, bg_internal, bg_other = ph_events.events
    assert seen["properties"]["internal"] is True
    assert bg_internal["properties"]["internal"] is True
    assert bg_other["properties"]["internal"] is False
    # Background events reuse the last $session_id recorded for their id (spec 5).
    assert bg_internal["properties"]["$session_id"] == seen["properties"]["$session_id"]


def test_internal_id_map_is_bounded(ph_events, monkeypatch):
    monkeypatch.setattr(analytics, "INTERNAL_IDS_MAX", 3)
    for i in range(5):
        analytics.track("x", request=_request(ip="127.0.0.1"), distinct_id=f"g_{i:020d}")
    assert len(analytics._internal_ids) == 3


# --- scrub ------------------------------------------------------------------------------------------------------------


def test_scrub_drops_denied_keys_and_content_values():
    msg = {
        "event": "x",
        "distinct_id": "g_" + "5" * 20,
        "properties": {
            "email": "a@b.co",
            "resume_text": "x",
            "note": "x",
            "rid": "abc",
            "who": "someone@example.com",
            "link": "https://joblens.club/fit/abcdef",
            "long": "y" * 121,
            "ok_120": "z" * 120,
            "count": 3,
            "fields": ["target_titles", "me@example.com"],
            "$raw_user_agent": "U" * 250,
            "$set": {"name": "Ann", "signup_provider": "google"},
        },
    }
    out = ph_client.scrub(msg)
    p = out["properties"]
    for k in ("email", "resume_text", "note", "rid", "who", "link", "long"):
        assert k not in p, k
    assert p["ok_120"] == "z" * 120
    assert p["count"] == 3
    assert p["fields"] == ["target_titles"]
    assert p["$raw_user_agent"] == "U" * 250
    assert p["$set"] == {"signup_provider": "google"}


def test_scrub_drops_the_servers_own_os_and_python_context():
    # The real client adds $os/$python_* of the server; they would mask the browser's OS from $raw_user_agent.
    out = ph_client.scrub(
        {"event": "x", "distinct_id": "v_1", "properties": {"$os": "Linux", "$python_version": "3"}}
    )
    assert out["properties"] == {}


def test_recorder_runs_scrub():
    rec = Recorder()
    rec.capture("x", distinct_id="g_" + "6" * 20, properties={"email": "a@b.co", "n": 1})
    assert rec.events == [{"event": "x", "distinct_id": "g_" + "6" * 20, "properties": {"n": 1}}]
    assert rec.by("x") == rec.events and rec.by("y") == []


def test_forget_drops_later_events(ph_events):
    uid = "u_" + "b" * 32
    analytics.track("x", distinct_id=uid)
    analytics.forget(uid)
    analytics.track("x", distinct_id=uid)
    analytics.track("x", distinct_id="u_" + "c" * 32)
    assert [e["distinct_id"] for e in ph_events.events] == [uid, "u_" + "c" * 32]
    assert ph_client.scrub({"event": "x", "distinct_id": uid, "properties": {}}) is None


def test_use_none_resets_all_state(ph_events):
    analytics.forget("u_" + "d" * 32)
    analytics.track("x", request=_request(ip="127.0.0.1"), distinct_id="g_" + "7" * 20)
    identity.visitor_id("1.2.3.4", UA)
    analytics.use(None)
    assert not ph_client._denied and not analytics._internal_ids and not analytics._last_session
    assert not identity._day_keys and not identity._sessions


# --- identity ---------------------------------------------------------------------------------------------------------


def test_guest_id_is_stable_and_never_the_raw_sid(monkeypatch):
    monkeypatch.setenv("JOBLENS_SECRET_KEY", "k" * 40)
    sid = "f" * 64
    a, b, other = identity.guest_id(sid), identity.guest_id(sid), identity.guest_id("e" * 64)
    assert a == b and a != other
    assert re.fullmatch(r"g_[0-9a-f]{20}", a)
    assert sid[:20] not in a
    analytics.use(None)  # a restart: same secret, same id (stable across restarts and midnight)
    assert identity.guest_id(sid) == a


def test_guest_id_without_a_secret_key_is_process_random():
    a = identity.guest_id("f" * 64)
    assert re.fullmatch(r"g_[0-9a-f]{20}", a)
    analytics.use(None)
    assert identity.guest_id("f" * 64) != a


def test_user_id():
    assert identity.user_id("ab" * 16) == "u_" + "ab" * 16


def test_visitor_id_changes_with_the_utc_day_and_only_two_keys_are_kept():
    day1 = identity.visitor_id("203.0.113.7", UA, now=T0)
    assert re.fullmatch(r"v_[0-9a-f]{16}", day1)
    assert identity.visitor_id("203.0.113.7", UA, now=T0 + timedelta(hours=11)) == day1  # 23:00 same day
    assert identity.visitor_id("203.0.113.8", UA, now=T0) != day1
    day2 = identity.visitor_id("203.0.113.7", UA, now=T0 + timedelta(days=1))
    assert day2 != day1
    identity.visitor_id("203.0.113.7", UA, now=T0 + timedelta(days=2))
    assert len(identity._day_keys) == 2
    assert T0.date() not in identity._day_keys
    # Day 1's key is gone: nobody can recompute day 1's id any more.
    assert identity.visitor_id("203.0.113.7", UA, now=T0) != day1


def test_midnight_keeps_the_guest_id_and_changes_the_visitor_id(monkeypatch):
    monkeypatch.setenv("JOBLENS_SECRET_KEY", "k" * 40)
    before = T0.replace(hour=23, minute=59)
    after = before + timedelta(minutes=2)
    assert identity.visitor_id("203.0.113.7", UA, now=before) != identity.visitor_id(
        "203.0.113.7", UA, now=after
    )
    g = identity.guest_id("a" * 64)
    assert identity.guest_id("a" * 64) == g


def test_session_id_reused_within_30_minutes_then_rotated():
    req = _request()
    first = identity.session_id(req, now=T0)
    assert uuid.UUID(first).version == 7
    assert identity.session_id(req, now=T0 + timedelta(minutes=29)) == first
    assert identity.session_id(req, now=T0 + timedelta(minutes=58)) == first  # 29 min idle again
    rotated = identity.session_id(req, now=T0 + timedelta(minutes=89))  # 31 min idle
    assert rotated != first and uuid.UUID(rotated).version == 7
    assert identity.session_id(_request(ip="198.51.100.1"), now=T0) != first


def test_session_map_is_bounded(monkeypatch):
    monkeypatch.setattr(identity, "SESSIONS_MAX", 3)
    for i in range(5):
        identity.session_id(_request(ip=f"198.51.100.{i}"), now=T0)
    assert len(identity._sessions) == 3


def test_uuid7_is_time_ordered():
    a = identity.uuid7(T0)
    b = identity.uuid7(T0 + timedelta(milliseconds=5))
    assert uuid.UUID(a).version == 7 and uuid.UUID(a).variant == uuid.RFC_4122
    assert a < b


def _db(tmp_path) -> sqlite3.Connection:
    conn = connect(tmp_path / "id.db")
    migrate(conn)
    conn.execute("INSERT INTO users(id, email, uid) VALUES (1, 'a@b.co', ?)", ("c" * 32,))
    conn.execute(
        "INSERT INTO sessions(id, user_id, expires_at) VALUES ('guest', NULL, '2999-01-01T00:00:00Z')"
    )
    conn.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('acct', 1, '2999-01-01T00:00:00Z')")
    conn.execute(
        "INSERT INTO profiles(id, session_id, user_id, resume_sha256, profile_json, parser) "
        "VALUES (1, 'guest', NULL, 'h', '{}', 'rules'), (2, 'acct', 1, 'h', '{}', 'rules')"
    )
    conn.commit()
    return conn


def test_for_session_and_for_profile(tmp_path):
    conn = _db(tmp_path)
    assert identity.for_session(conn, "guest") == identity.guest_id("guest")
    assert identity.for_session(conn, "acct") == "u_" + "c" * 32
    assert identity.for_session(conn, "missing") is None
    assert identity.for_session(conn, None) is None
    assert identity.for_profile(conn, 1) == identity.guest_id("guest")
    assert identity.for_profile(conn, 2) == "u_" + "c" * 32
    assert identity.for_profile(conn, 99) is None


def test_for_request_prefers_state_then_cookie_then_visitor(tmp_path):
    from joblens.profile.store import new_guest_session

    conn = _db(tmp_path)
    token, sid = new_guest_session(conn)
    conn.commit()

    class App:
        class state:
            db = conn

    req = _request(cookies=f"jl_sid={token}", app=App)
    assert identity.for_request(req) == identity.guest_id(sid)
    req.state.analytics_id = "u_" + "e" * 32
    assert identity.for_request(req) == "u_" + "e" * 32
    assert identity.for_request(_request(cookies="jl_sid=unknown", app=App)) == identity.visitor_id(
        "203.0.113.7", UA
    )
    assert identity.for_request(_request()) == identity.visitor_id("203.0.113.7", UA)


# --- release ----------------------------------------------------------------------------------------------------------


def test_release_from_the_release_directory():
    assert analytics.release_for(Path("/srv/joblens/releases/abc1234/joblens/__init__.py")) == "abc1234"
    assert analytics.release_for(Path("/home/opc/projects/joblens/joblens/__init__.py")) == "dev"


# --- lifecycle --------------------------------------------------------------------------------------------------------


def test_cli_import_never_creates_a_client(monkeypatch, capsys):
    from joblens import cli

    monkeypatch.setenv("JOBLENS_POSTHOG_TOKEN", "phc_fake_never_used")
    assert cli.main(["stats"]) == 0
    assert analytics.enabled() is False


def test_lifespan_owns_the_client(tmp_path):
    s = _settings(
        tmp_path, JOBLENS_POSTHOG_TOKEN="phc_fake_never_used", JOBLENS_POSTHOG_HOST="http://127.0.0.1:9"
    )
    with TestClient(create_app(s)):
        assert analytics.enabled() is True
    assert analytics.enabled() is False


def test_lifespan_leaves_an_installed_test_client_alone(ph_events, client):
    # conftest's `client` app has no token: its lifespan must not replace or shut down the recorder.
    assert analytics.enabled() is True
    analytics.track("x", distinct_id="g_" + "8" * 20)
    assert len(ph_events.events) == 1


def test_track_and_shutdown_are_fast_when_posthog_is_unreachable(tmp_path):
    analytics.init(
        _settings(
            tmp_path,
            JOBLENS_POSTHOG_TOKEN="phc_fake_never_used",
            JOBLENS_POSTHOG_HOST="http://10.255.255.1:9",
        )
    )
    assert analytics.enabled() is True
    t = time.monotonic()
    for _ in range(20):
        analytics.track("x", request=_request())
    assert time.monotonic() - t < 0.05 * 20
    t = time.monotonic()
    analytics.track("x", distinct_id="g_" + "9" * 20)
    assert time.monotonic() - t < 0.05
    t = time.monotonic()
    analytics.shutdown()
    assert time.monotonic() - t < 4
    assert analytics.enabled() is False
