"""Opaque analytics ids (spec 5, 5.1). `v_` = HMAC(daily in-memory key, IP|UA), `g_` = HMAC(key from
JOBLENS_SECRET_KEY, sessions.id), `u_` = users.uid. No id is stored on the device, no id carries content, and a `g_`
id is never merged into a person ($identify is never sent)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta

from starlette.requests import Request

from joblens.config import Settings, get_settings

SESSION_IDLE = timedelta(minutes=30)
SESSIONS_MAX = 50_000

_lock = threading.Lock()
_day_keys: dict[date, bytes] = {}
_sessions: OrderedDict[str, tuple[str, datetime]] = (
    OrderedDict()
)  # visitor fingerprint -> ($session_id, last seen)
_guest_key: bytes | None = None
_guest_secret: bytes | None = (
    None  # the JOBLENS_SECRET_KEY _guest_key was derived from (None = process-random)
)
_settings: Settings | None = None


def configure(settings: Settings) -> None:
    """Use these settings' JOBLENS_SECRET_KEY for `g_` ids (else `get_settings()` on first use). The key is kept when
    the secret is unchanged, so ids computed before and after a restart of the app in one process still match."""
    global _settings, _guest_key
    from joblens.auth.crypto import secret_key

    with _lock:
        _settings = settings
        if _guest_key is not None and secret_key(settings) != _guest_secret:
            _guest_key = None


def reset() -> None:
    global _settings, _guest_key, _guest_secret
    with _lock:
        _day_keys.clear()
        _sessions.clear()
        _settings, _guest_key, _guest_secret = None, None, None


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def day_key(now: datetime | None = None) -> bytes:
    """32 random bytes per UTC day, in memory only; today's and yesterday's are kept, older ones dropped."""
    day = _now(now).date()
    with _lock:
        key = _day_keys.get(day)
        if key is None:
            key = secrets.token_bytes(32)
            latest = max([day, *_day_keys])
            if day >= latest - timedelta(days=1):
                _day_keys[day] = key
            for d in [d for d in _day_keys if d < latest - timedelta(days=1)]:
                del _day_keys[d]
        return key


def _hmac(key: bytes, msg: bytes) -> str:
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def visitor_id(ip: str | None, ua: str, *, now: datetime | None = None) -> str:
    return "v_" + _hmac(day_key(now), f"{ip or ''}|{ua}".encode())[:16]


def _key() -> bytes:
    global _guest_key, _guest_secret
    with _lock:
        if _guest_key is None:
            from joblens.auth.crypto import secret_key

            _guest_secret = secret_key(_settings or get_settings())
            _guest_key = (
                hmac.new(_guest_secret, b"joblens-analytics-v1", hashlib.sha256).digest()
                if _guest_secret
                else secrets.token_bytes(32)
            )
        return _guest_key


def guest_id(sid: str) -> str:
    return "g_" + _hmac(_key(), b"g|" + sid.encode())[:20]


def user_id(uid_hex: str) -> str:
    return "u_" + uid_hex


def _from_row(row) -> str | None:
    if row is None:
        return None
    sid, owner, uid = row
    if owner is not None:
        return user_id(uid) if uid else None
    return guest_id(sid) if sid else None


def for_session(conn: sqlite3.Connection, sid: str | None) -> str | None:
    """The id of a live or stored session: `u_` when it is signed in, else `g_`. None for no session."""
    if not sid:
        return None
    row = conn.execute(
        "SELECT s.id, s.user_id, u.uid FROM sessions s LEFT JOIN users u ON u.id = s.user_id WHERE s.id = ?",
        (sid,),
    ).fetchone()
    return _from_row(row)


def for_profile(conn: sqlite3.Connection, profile_id: int) -> str | None:
    """The owner's id for a profile (background work): `u_` for an account's profile, else the session's `g_`."""
    row = conn.execute(
        "SELECT p.session_id, p.user_id, u.uid FROM profiles p LEFT JOIN users u ON u.id = p.user_id WHERE p.id = ?",
        (profile_id,),
    ).fetchone()
    return _from_row(row)


def _ip(request: Request) -> str | None:
    from joblens.main import client_ip  # lazy: joblens.main imports joblens.analytics

    return client_ip(request)


def _ua(request: Request) -> str:
    return request.headers.get("user-agent", "")


def for_request(request: Request) -> str:
    """`request.state.analytics_id` when a handler set it, else the session cookie's id, else the visitor id."""
    set_by_handler = getattr(request.state, "analytics_id", None)
    if set_by_handler:
        return set_by_handler
    app = request.scope.get("app")
    if app is not None:
        from joblens.profile.api import COOKIE
        from joblens.profile.store import session_for_token

        token = request.cookies.get(COOKIE)
        if token:
            conn = app.state.db
            found = for_session(conn, session_for_token(conn, token))
            if found:
                return found
    return visitor_id(_ip(request), _ua(request))


def uuid7(now: datetime | None = None) -> str:
    """A UUIDv7 (RFC 9562): 48-bit Unix ms, version 7, 74 random bits. Python 3.12 has no uuid.uuid7."""
    ms = int(_now(now).timestamp() * 1000) if now else time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (
        (ms & ((1 << 48) - 1)) << 80
        | 0x7 << 76
        | (rand >> 68 & 0xFFF) << 64
        | 0b10 << 62
        | rand & ((1 << 62) - 1)
    )
    h = f"{value:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def session_id(request: Request, *, now: datetime | None = None) -> str:
    """One `$session_id` per browser visit (spec 5): keyed by the visitor fingerprint, rotated after 30 idle minutes."""
    at = _now(now)
    fp = visitor_id(_ip(request), _ua(request), now=at)
    with _lock:
        hit = _sessions.get(fp)
        sid = hit[0] if hit and at - hit[1] <= SESSION_IDLE else uuid7(at)
        _sessions[fp] = (sid, at)
        _sessions.move_to_end(fp)
        while len(_sessions) > SESSIONS_MAX:
            _sessions.popitem(last=False)
    return sid
