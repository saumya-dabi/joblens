"""Accounts: users and identities, signed-in sessions, the guest-to-user upgrade, sign-out and delete-my-data.

Sessions (DR-008): the jl_sid cookie carries a random token; sessions.id = sha256(token). A sign-in always mints a
NEW session (no session fixation) with user_id set and a 30-day expiry; the guest session it replaces is deleted
after its data has moved to the user:
  * profiles      -> user_id = <user>, session_id = <new session>. A signed-in session owns every profile of
                     its user (profile.store.owned_where, DR-020), so all devices signed in at once share it;
                     session_id is bookkeeping (sign-out detaches it, the next sign-in re-attaches). One profile
                     per user: a guest's profile first replaces the user's, like a re-upload
                     (profile.store.drop_owned_profiles, which takes the fit reports made from the replaced ones
                     too); a guest without an upload leaves the user's profile alone. A guest's /demo profile is not
                     an upload and never the user's data (web.demo.is_demo_profile, R11b): it replaces nothing, isn't
                     moved, and goes with the guest session (its rerank status and the reports made from it too);
  * fit_reports   -> user_id = <user>, session_id = <new session> (sign-out detaches them, session_id NULL; every
                     device of the user sees them, match.jdfit.report.owns), except those made from the /demo
                     profile, which stay with it;
  * saved_jobs    -> user_id = <user>, session_id NULL (the tracker keys signed-in rows by user only);
  * private jobs  -> owner_user_id = <user>, owner_session_id NULL, fingerprint suffix :s<sid> -> :u<user>
                     (a duplicate of one of the user's own private jobs is merged into it);
  * user_jobs, sync_runs, pairing_tokens -> user_id = <user>, session_id NULL.
Delete-my-data for a signed-in user deletes the fit reports, profiles (with their caches), saved jobs and the users
row, which cascades to identities, identity_unlinks, oauth_grants and sessions (user_jobs, private jobs, pairing
tokens and sync_runs are deleted explicitly first, profile.store.delete_p6_data, so their counts are exact; so are the
alerts-inbox addresses, alert_inboxes).

Signed-in sessions slide (Plan A, task A3): touch() renews a session with under 15 days left to 30 days from now and
notes the visit in users.last_seen_at / prev_seen_at (prev_seen, for "new since your last visit"). The app's
SessionTouch middleware (joblens.main) calls it at most once a minute per session (TouchThrottle), off the event
loop, on a connection of its own (touch_session), and re-sets the same cookie on renewal. Guests keep a fixed 24 h.

Linked sign-in methods (Plan A, task A4, DR-021): link_identity attaches another provider identity to a signed-in
user (never one that belongs to someone else: IdentityTaken), unlink_identity removes a provider's identities but
never the last way in (LastIdentity). Neither touches sessions or data. An unlinked method stays unlinked (RA4-I1):
unlink_identity leaves a tombstone per removed identity (identity_unlinks, migration 0014), and a sign-in with a
tombstoned identity is refused (UnlinkedIdentity) instead of email-linking back to the same user; only the owner
linking it again (link_identity) clears the tombstone, and deleting the user drops them.
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from joblens.auth.providers import EMAIL_LINKING, Identity
from joblens.db import transaction
from joblens.profile.store import (
    _drop_profile_cache,
    delete_p6_data,
    drop_owned_profiles,
    now_utc,
    session_for_token,
    token_hash,
    ts,
)
from joblens.web.demo import is_demo_profile

log = logging.getLogger("joblens.auth")

USER_TTL = timedelta(days=30)
# Sliding sessions and last seen (touch)
RENEW_BELOW = timedelta(days=15)  # a signed-in session with less than this left is renewed to now + USER_TTL
SEEN_EVERY = timedelta(hours=1)  # users.last_seen_at is written at most this often per user
NEW_VISIT_AFTER = timedelta(hours=6)  # a longer gap since last_seen_at is a new visit (prev_seen_at moves)
TOUCH_EVERY_S = 60.0  # the middleware touches a session at most this often (TouchThrottle)
TOUCH_THROTTLE_MAX = 10_000  # sessions the throttle remembers at most; past it the oldest go first
TOUCH_BUSY_TIMEOUT_MS = 250  # touch_session's connection gives up on a held write lock after this


def find_or_create_user(conn: sqlite3.Connection, ident: Identity) -> tuple[int, bool]:
    """(user id, created). Known identity -> its user. An identity its owner unlinked (a tombstone in
    identity_unlinks) -> UnlinkedIdentity: no email linking, no new user. Else a verified Google/LinkedIn email links
    to the user with that email. Else a new user. Call inside a transaction."""
    row = conn.execute(
        "SELECT user_id FROM identities WHERE provider = ? AND subject = ?", (ident.provider, ident.subject)
    ).fetchone()
    if row:
        uid = int(row[0])
        if ident.name:
            conn.execute(
                "UPDATE users SET display_name = COALESCE(display_name, ?) WHERE id = ?", (ident.name, uid)
            )
        return uid, False
    if conn.execute(
        "SELECT 1 FROM identity_unlinks WHERE provider = ? AND subject = ?", (ident.provider, ident.subject)
    ).fetchone():
        raise UnlinkedIdentity(ident.provider)
    uid = None
    if ident.email and ident.email_verified and ident.provider in EMAIL_LINKING:
        row = conn.execute("SELECT id FROM users WHERE email = ? AND id <> 0", (ident.email,)).fetchone()
        uid = int(row[0]) if row else None
    created = uid is None
    if uid is None:
        email = ident.email if ident.email and ident.email_verified else None
        if email and conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            email = None  # taken by another account (e.g. GitHub, which never links by email)
        uid = int(
            conn.execute(
                "INSERT INTO users(email, display_name) VALUES (?, ?)", (email, ident.name)
            ).lastrowid
        )
    conn.execute(
        "INSERT INTO identities(provider, subject, user_id) VALUES (?, ?, ?)",
        (ident.provider, ident.subject, uid),
    )
    return uid, created


def get_identity(conn: sqlite3.Connection, provider: str, subject: str) -> dict[str, Any] | None:
    """The identity row for (provider, subject), or None."""
    row = conn.execute(
        "SELECT user_id, provider, subject FROM identities WHERE provider = ? AND subject = ?",
        (provider, subject),
    ).fetchone()
    if row is None:
        return None
    return {"user_id": int(row[0]), "provider": str(row[1]), "subject": str(row[2])}


# ------------------------------------------------------------------------------------ linked sign-in methods


class IdentityTaken(Exception):
    """The identity (provider account) already belongs to another JobLens user."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider)
        self.provider = provider


class UnlinkedIdentity(Exception):
    """The identity was unlinked by its owner (identity_unlinks): it can't sign in until the owner links it again."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider)
        self.provider = provider


class LastIdentity(Exception):
    """Removing the provider would leave the user without a way to sign in."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider)
        self.provider = provider


def link_identity(conn: sqlite3.Connection, uid: int, ident: Identity) -> str:
    """Attach a sign-in method to the signed-in user `uid` (DR-021): "linked", or "already" when it is the user's
    already. Raises IdentityTaken when the identity belongs to another user (it is never moved). A verified
    Google/LinkedIn email fills users.email when the user has none and no other user has it. A user may hold more
    than one identity of a provider (R13). Linking clears the identity's unlink tombstone, so it signs in again.
    Sessions and data are untouched."""
    with transaction(conn):
        row = conn.execute(
            "SELECT user_id FROM identities WHERE provider = ? AND subject = ?",
            (ident.provider, ident.subject),
        ).fetchone()
        if row:
            if int(row[0]) == uid:
                return "already"
            raise IdentityTaken(ident.provider)
        conn.execute(
            "INSERT INTO identities(provider, subject, user_id) VALUES (?, ?, ?)",
            (ident.provider, ident.subject, uid),
        )
        conn.execute(
            "DELETE FROM identity_unlinks WHERE provider = ? AND subject = ?", (ident.provider, ident.subject)
        )
        if ident.email and ident.email_verified and ident.provider in EMAIL_LINKING:
            conn.execute(
                "UPDATE users SET email = ? WHERE id = ? AND email IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM users WHERE email = ?)",
                (ident.email, uid, ident.email),
            )
        if ident.name:
            conn.execute(
                "UPDATE users SET display_name = COALESCE(display_name, ?) WHERE id = ?", (ident.name, uid)
            )
    return "linked"


def unlink_identity(conn: sqlite3.Connection, uid: int, provider: str) -> bool:
    """Remove every identity of `provider` from the user (R13). False when the user has none. Raises LastIdentity
    when none would remain. Each removed identity leaves a tombstone (identity_unlinks), so a later sign-in with it
    is refused (UnlinkedIdentity) instead of email-linking back to this user. Unlinking Google also deletes the
    user's Gmail grant (POST /auth/unlink/google reads the grant's token first and revokes it at Google afterwards,
    best effort, as POST /api/gmail/disconnect does). Sessions stay signed in."""
    with transaction(conn):
        counts = dict(
            conn.execute(
                "SELECT provider = ?, COUNT(*) FROM identities WHERE user_id = ? GROUP BY provider = ?",
                (provider, uid, provider),
            ).fetchall()
        )
        if not counts.get(1):
            return False
        if not counts.get(0):
            raise LastIdentity(provider)
        conn.execute(
            "INSERT OR REPLACE INTO identity_unlinks(provider, subject, user_id, unlinked_at)"
            " SELECT provider, subject, user_id, ? FROM identities WHERE user_id = ? AND provider = ?",
            (ts(now_utc()), uid, provider),
        )
        conn.execute("DELETE FROM identities WHERE user_id = ? AND provider = ?", (uid, provider))
        if provider == "google":
            conn.execute("DELETE FROM oauth_grants WHERE user_id = ? AND provider = 'google'", (uid,))
    return True


# ------------------------------------------------------------------------------------ sign-in


def _move_guest_data(conn: sqlite3.Connection, guest_sid: str, uid: int, new_sid: str) -> dict[str, int]:
    moved: dict[str, int] = {}
    # One profile per user (DR-020, R11): a guest's upload is the newest one, so like a re-upload it first replaces
    # every profile of the user (new_sid already belongs to the user), with their caches and the fit reports made
    # from them. The /demo sample is not an upload and never the user's data (R11b): a guest's demo profile replaces
    # nothing and isn't moved; it stays on the guest session and goes with it below. A guest without an upload leaves
    # the user's profiles alone.
    guest = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (guest_sid,))]
    uploads = [pid for pid in guest if not is_demo_profile(conn, pid)]
    moved["profiles"] = 0
    moved["held"] = 0
    if uploads and _differs_from_account(conn, uploads, uid):
        # DR-045: the account already has a different resume, so nothing is replaced silently. The upload stays on
        # the guest session (its fit reports with it, below) until the person picks one (resolve_held); unpicked,
        # it goes with the guest session in the 24-hour purge.
        moved["held"] = len(uploads)
    elif uploads:
        drop_owned_profiles(conn, new_sid)
        marks = ",".join("?" * len(uploads))
        moved["profiles"] = conn.execute(
            f"UPDATE profiles SET user_id = ?, session_id = ? WHERE id IN ({marks})", (uid, new_sid, *uploads)
        ).rowcount
    moved["saved_jobs"] = conn.execute(
        "UPDATE OR IGNORE saved_jobs SET user_id = ?, session_id = NULL WHERE session_id = ? AND user_id IS NULL",
        (uid, guest_sid),
    ).rowcount
    conn.execute("DELETE FROM saved_jobs WHERE session_id = ?", (guest_sid,))  # already saved by the user
    jobs = conn.execute(
        "SELECT id, fingerprint FROM jobs WHERE owner_user_id = 0 AND owner_session_id = ?", (guest_sid,)
    ).fetchall()
    n_jobs = 0
    suffix = f":s{guest_sid}"
    for job_id, fp in jobs:
        new_fp = (fp[: -len(suffix)] if fp.endswith(suffix) else fp) + f":u{uid}"
        dup = conn.execute(
            "SELECT id FROM jobs WHERE fingerprint = ? AND owner_user_id = ?", (new_fp, uid)
        ).fetchone()
        if dup:  # the user already has this private job: point the guest's links at it and drop the copy
            conn.execute(
                "UPDATE OR IGNORE user_jobs SET job_id = ? WHERE job_id = ? AND session_id = ?",
                (dup[0], job_id, guest_sid),
            )
            conn.execute(
                "UPDATE OR IGNORE saved_jobs SET job_id = ? WHERE job_id = ? AND user_id = ?",
                (dup[0], job_id, uid),
            )
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        else:
            taken = conn.execute("SELECT 1 FROM jobs WHERE fingerprint = ?", (new_fp,)).fetchone()
            conn.execute(
                "UPDATE jobs SET owner_user_id = ?, owner_session_id = NULL, fingerprint = ? WHERE id = ?",
                (uid, fp if taken else new_fp, job_id),
            )
        n_jobs += 1
    moved["private_jobs"] = n_jobs
    moved["user_jobs"] = conn.execute(
        "UPDATE OR IGNORE user_jobs SET user_id = ?, session_id = NULL WHERE session_id = ? AND user_id IS NULL",
        (uid, guest_sid),
    ).rowcount
    conn.execute("DELETE FROM user_jobs WHERE session_id = ? AND user_id IS NULL", (guest_sid,))
    conn.execute(
        "UPDATE sync_runs SET user_id = ?, session_id = NULL WHERE session_id = ? AND user_id IS NULL",
        (uid, guest_sid),
    )
    conn.execute(
        "UPDATE pairing_tokens SET user_id = ?, session_id = NULL WHERE session_id = ? AND user_id IS NULL",
        (uid, guest_sid),
    )
    # before the guest session goes: its delete trigger drops reports that still have no user. The reports made from
    # a profile that stays on the guest session (the demo, R11b) stay with it and go too.
    moved["fit_reports"] = conn.execute(
        "UPDATE fit_reports SET user_id = ?, session_id = ? WHERE session_id = ? AND user_id IS NULL"
        " AND (profile_id IS NULL OR profile_id NOT IN (SELECT id FROM profiles WHERE session_id = ?))",
        (uid, new_sid, guest_sid, guest_sid),
    ).rowcount
    return moved


def _differs_from_account(conn: sqlite3.Connection, uploads: list[int], uid: int) -> bool:
    """True when the user already has a resume of their own (the /demo sample is not one, R11b) and it was read from
    a different file than the guest's upload."""
    from joblens.web.demo import demo_sha256

    mine = {r[0] for r in conn.execute("SELECT resume_sha256 FROM profiles WHERE user_id = ?", (uid,))}
    mine.discard(demo_sha256())
    if not mine:
        return False
    marks = ",".join("?" * len(uploads))
    theirs = {
        r[0] for r in conn.execute(f"SELECT resume_sha256 FROM profiles WHERE id IN ({marks})", uploads)
    }
    return not theirs <= mine


@dataclass(frozen=True)
class Held:
    """A guest upload held at sign-in (DR-045): the guest session it waits on and its newest profile."""

    guest_sid: str
    profile_id: int


def held_upload(conn: sqlite3.Connection, held_token: str | None) -> Held | None:
    """The upload behind a jl_held cookie: a live guest session's newest non-demo profile, else None."""
    gsid = session_for_token(conn, held_token)
    if gsid is None:
        return None
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (gsid,)).fetchone()
    if row is None or row[0] is not None:
        return None
    for (pid,) in conn.execute("SELECT id FROM profiles WHERE session_id = ? ORDER BY id DESC", (gsid,)):
        if not is_demo_profile(conn, pid):
            return Held(gsid, int(pid))
    return None


def resolve_held(conn: sqlite3.Connection, held: Held, uid: int, sid: str, use_upload: bool) -> int | None:
    """Settle a held upload for the signed-in session `sid` of user `uid`. use_upload: the upload replaces the
    account's resume, as an upload while signed in would (DR-020); it keeps its own preferences when the guest set
    them, else the account's when the person set those (DR-045). Otherwise the upload and its fit reports are
    deleted. Either way the guest session ends. Returns the profile the user now has, or None."""
    from joblens.profile.models import Preferences

    with transaction(conn):
        if use_upload:
            mine = conn.execute(
                "SELECT preferences_json FROM profiles WHERE user_id = ? AND preferences_user_set = 1"
                " ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            theirs = conn.execute(
                "SELECT preferences_user_set FROM profiles WHERE id = ?", (held.profile_id,)
            ).fetchone()
            drop_owned_profiles(conn, sid)
            conn.execute(
                "UPDATE profiles SET user_id = ?, session_id = ? WHERE id = ?", (uid, sid, held.profile_id)
            )
            if mine is not None and theirs is not None and not theirs[0]:
                prefs = Preferences.model_validate_json(mine[0])
                conn.execute(
                    "UPDATE profiles SET preferences_json = ?, preferences_user_set = 1 WHERE id = ?",
                    (prefs.model_dump_json(), held.profile_id),
                )
            conn.execute(
                "UPDATE fit_reports SET user_id = ?, session_id = ? WHERE session_id = ? AND user_id IS NULL"
                " AND profile_id = ?",
                (uid, sid, held.guest_sid, held.profile_id),
            )
        drop_owned_profiles(conn, held.guest_sid)  # what is left on the guest session: the upload, or a demo
        conn.execute("DELETE FROM sessions WHERE id = ?", (held.guest_sid,))
    row = conn.execute(
        "SELECT id FROM profiles WHERE user_id = ? ORDER BY id DESC LIMIT 1", (uid,)
    ).fetchone()
    return int(row[0]) if row else None


def sign_in(
    conn: sqlite3.Connection, ident: Identity, old_token: str | None, now: datetime | None = None
) -> tuple[int, str, dict[str, Any]]:
    """Find/create the user, mint a signed-in session, and upgrade the caller's guest session into it.
    Returns (user id, cookie token, info {created, moved})."""
    now = now or now_utc()
    old_sid = session_for_token(conn, old_token, now)
    token = secrets.token_urlsafe(32)
    sid = token_hash(token)
    with transaction(conn):
        uid, created = find_or_create_user(conn, ident)
        conn.execute(
            "INSERT INTO sessions(id, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (sid, uid, ts(now), ts(now + USER_TTL)),
        )
        moved: dict[str, int] = {}
        if old_sid:
            row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (old_sid,)).fetchone()
            if row and row[0] is None:
                moved = _move_guest_data(conn, old_sid, uid, sid)
            else:  # an earlier signed-in session in this browser (same or another user): detach, then end it
                conn.execute(
                    "UPDATE profiles SET session_id = NULL WHERE session_id = ? AND user_id IS NOT NULL",
                    (old_sid,),
                )
            if not moved.get(
                "held"
            ):  # a held upload keeps its guest session until the person chooses (DR-045)
                conn.execute("DELETE FROM sessions WHERE id = ?", (old_sid,))
        # Ownership is by user (profile.store.owned_where, DR-020), so this is only bookkeeping: it keeps the
        # user's profiles attached to a live session, so deleting the user's dead sessions below (profiles cascade
        # with their session) can't take a profile with it.
        conn.execute("UPDATE profiles SET session_id = ? WHERE user_id = ?", (sid, uid))
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND expires_at <= ?", (uid, ts(now))
        )  # this user's dead sessions
    return uid, token, {"created": created, "moved": moved}


def sign_out(conn: sqlite3.Connection, token: str | None) -> bool:
    """End a signed-in session; its profiles and fit reports stay with the user (detached, session_id NULL), so the
    user's other devices keep them. A guest session is left alone (the guest's data is only reachable through it;
    delete-my-data removes it). True when a session ended."""
    sid = session_for_token(conn, token)
    if sid is None:
        return False
    with transaction(conn):
        row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
        if not row or row[0] is None:
            return False
        conn.execute(
            "UPDATE profiles SET session_id = NULL WHERE session_id = ? AND user_id IS NOT NULL", (sid,)
        )
        conn.execute(
            "UPDATE fit_reports SET session_id = NULL WHERE session_id = ? AND user_id IS NOT NULL", (sid,)
        )
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    return True


def session_user(conn: sqlite3.Connection, token: str | None) -> int | None:
    """The signed-in user behind a jl_sid token, or None (guest, unknown, expired)."""
    sid = session_for_token(conn, token)
    if sid is None:
        return None
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return int(row[0]) if row and row[0] is not None else None


# ------------------------------------------------------------------------------------ sliding sessions, last seen


@dataclass(frozen=True)
class Touch:
    """What touch() did. user_id: the session's signed-in user (None: a guest, unknown or expired session). renewed:
    the session now expires 30 days from now (the middleware re-sets the cookie). new_visit: the user came back after
    more than 6 hours, so the previous last_seen_at moved to prev_seen_at."""

    user_id: int | None
    renewed: bool
    new_visit: bool


def _is_lock_error(exc: sqlite3.OperationalError) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def touch(conn: sqlite3.Connection, session_id: str, now: datetime | None = None) -> Touch:
    """Keep a returning signed-in user signed in and note the visit.

    A signed-in session with less than RENEW_BELOW (15 days) left is renewed to now + USER_TTL (30 days).
    users.last_seen_at is written at most once per SEEN_EVERY (an hour) per user, whichever device; when the previous
    value is more than NEW_VISIT_AFTER (6 hours) old it first moves to prev_seen_at (a new visit, see prev_seen). A
    guest session (fixed 24 h, DR-008) and an unknown or expired one cost one read and are never written; an expired
    session is never revived.

    One read decides. Only a due write takes the write lock (BEGIN IMMEDIATE), and its conditions make a concurrent
    touch of the same session or user a no-op. A lock or busy error skips the touch with a debug log; how long it
    waits first is the connection's busy timeout (the middleware passes touch_session's: 250 ms). Other errors
    raise."""
    now = now or now_utc()
    now_s, renew_before, hour_ago = ts(now), ts(now + RENEW_BELOW), ts(now - SEEN_EVERY)
    uid: int | None = None
    try:
        row = conn.execute(
            "SELECT s.user_id, s.expires_at, u.last_seen_at FROM sessions s LEFT JOIN users u ON u.id = s.user_id"
            " WHERE s.id = ? AND s.expires_at > ?",
            (session_id, now_s),
        ).fetchone()
        if row is None or row[0] is None:
            return Touch(user_id=None, renewed=False, new_visit=False)
        uid, expires, last = int(row[0]), row[1], row[2]
        renew = expires < renew_before
        see = last is None or last <= hour_ago
        renewed = new_visit = False
        if renew or see:
            with transaction(conn):
                if renew:
                    renewed = (
                        conn.execute(
                            "UPDATE sessions SET expires_at = ? WHERE id = ? AND user_id IS NOT NULL"
                            " AND expires_at > ? AND expires_at < ?",
                            (ts(now + USER_TTL), session_id, now_s, renew_before),
                        ).rowcount
                        == 1
                    )
                if see:
                    # SET expressions read the row as it was, so prev_seen_at gets the old last_seen_at
                    gap = ts(now - NEW_VISIT_AFTER)
                    seen = conn.execute(
                        "UPDATE users SET"
                        " prev_seen_at = CASE WHEN last_seen_at < ? THEN last_seen_at ELSE prev_seen_at END,"
                        " last_seen_at = ? WHERE id = ? AND (last_seen_at IS NULL OR last_seen_at <= ?)",
                        (gap, now_s, uid, hour_ago),
                    ).rowcount
                    new_visit = seen == 1 and last is not None and last < gap
        return Touch(user_id=uid, renewed=renewed, new_visit=new_visit)
    except sqlite3.OperationalError as exc:
        if not _is_lock_error(exc):
            raise
        log.debug("session touch skipped", extra={"user_id": uid, "error": str(exc)})
        return Touch(user_id=uid, renewed=False, new_visit=False)


def prev_seen(conn: sqlite3.Connection, uid: int) -> str | None:
    """Roughly when the user's previous visit ended (users.prev_seen_at, a ts() string: the last_seen_at a return
    after more than 6 hours moved aside), for "new since your last visit" (Plan C). None until the user comes back
    for a second visit, and for an unknown user."""
    row = conn.execute("SELECT prev_seen_at FROM users WHERE id = ?", (uid,)).fetchone()
    return row[0] if row else None


class TouchThrottle:
    """The SessionTouch middleware's in-process throttle: a session is touched at most once per `every_s` seconds,
    so a page and its assets cost one touch, not one read each.

    Keyed by sessions.id (the token's sha256), never the cookie token. Guests and unknown ids are remembered too, so
    a guest costs at most one read a minute and never a write. Bounded: entries older than the window are pruned on
    every miss, and past `max_entries` the oldest go first (an evicted session costs one extra read, nothing more).
    A lock guards it, so request threads can share it."""

    def __init__(
        self,
        every_s: float = TOUCH_EVERY_S,
        max_entries: int = TOUCH_THROTTLE_MAX,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.every_s = every_s
        self.max_entries = max_entries
        self.clock = clock
        self._lock = threading.Lock()
        # session id -> clock() of its last touch, oldest first
        self._last: OrderedDict[str, float] = OrderedDict()

    def due(self, session_id: str) -> bool:
        """True when the session wasn't touched in the last `every_s` seconds; it then counts as touched now."""
        with self._lock:
            now = self.clock()
            last = self._last.get(session_id)
            if last is not None and now - last < self.every_s:
                return False
            self._last[session_id] = now
            self._last.move_to_end(session_id)
            while self._last:
                oldest = next(iter(self._last.values()))
                if len(self._last) <= self.max_entries and now - oldest < self.every_s:
                    break
                self._last.popitem(last=False)
            return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._last)


def touch_session(db_path: Path | str, shared: sqlite3.Connection, session_id: str) -> Touch:
    """touch() for the SessionTouch middleware (joblens.main), which runs it in a worker thread.

    Not on the shared app.state.db: SQLite holds that handle's mutex through a write's busy wait (30 s) behind
    ingest's write lock, which would stall every request (QA-05). Instead a short-lived connection of its own with a
    TOUCH_BUSY_TIMEOUT_MS busy timeout, so a held write lock skips the touch quickly. A ":memory:" database can't be
    opened twice: it uses `shared`, which no other process can lock."""
    from joblens.db import use_libsql

    if str(db_path) == ":memory:" or use_libsql(
        db_path
    ):  # Turso has no file lock to dodge: the shared client
        return touch(shared, session_id)
    conn = sqlite3.connect(
        f"file:{quote(str(Path(db_path).resolve()))}?mode=rw",  # never creates a database
        uri=True,
        timeout=TOUCH_BUSY_TIMEOUT_MS / 1000,
        isolation_level=None,
    )
    try:
        conn.execute(f"PRAGMA busy_timeout={TOUCH_BUSY_TIMEOUT_MS}")
        return touch(conn, session_id)
    finally:
        conn.close()


def user_info(conn: sqlite3.Connection, uid: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT id, email, display_name FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        return None
    from joblens.auth.tokens import has_gmail_grant

    return {
        "id": row[0],
        "display_name": row[2],
        "email": row[1],
        "google_gmail": has_gmail_grant(conn, uid),
        "providers": [
            r[0] for r in conn.execute("SELECT provider FROM identities WHERE user_id = ?", (uid,))
        ],
    }


def delete_user_data(conn: sqlite3.Connection, uid: int) -> dict[str, int]:
    """Delete-my-data for a signed-in user: everything goes, via explicit deletes and the users-row cascade."""
    if uid == 0:
        raise ValueError("refusing to delete the sentinel user")
    with transaction(conn):
        pids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM profiles WHERE user_id = ? OR session_id IN (SELECT id FROM sessions WHERE user_id = ?)",
                (uid, uid),
            )
        ]
        # fit reports first, so the count is exact (the profile and users cascades would take them too)
        fit_reports = conn.execute(
            "DELETE FROM fit_reports WHERE user_id = ? OR session_id IN (SELECT id FROM sessions WHERE user_id = ?)",
            (uid, uid),
        ).rowcount
        # interview prep packs (DR-035; the users-row cascade would take them too)
        conn.execute("DELETE FROM interview_preps WHERE user_id = ?", (uid,))
        cache, rerank = _drop_profile_cache(conn, pids)
        marks = ",".join("?" * len(pids))
        profiles = conn.execute(f"DELETE FROM profiles WHERE id IN ({marks})", pids).rowcount if pids else 0
        saved = conn.execute("DELETE FROM saved_jobs WHERE user_id = ?", (uid,)).rowcount
        # brought-in job links (counted before the private rows cascade theirs away), private jobs, paired
        # browsers and sync runs
        p6 = delete_p6_data(conn, "", uid)
        grants = conn.execute("DELETE FROM oauth_grants WHERE user_id = ?", (uid,)).rowcount
        # forwarding addresses, live and turned off (counted here; the users-row cascade would take them silently)
        alert_inboxes = conn.execute("DELETE FROM alert_inboxes WHERE user_id = ?", (uid,)).rowcount
        sessions = conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,)).rowcount
        identities = conn.execute("DELETE FROM identities WHERE user_id = ?", (uid,)).rowcount
        users = conn.execute("DELETE FROM users WHERE id = ?", (uid,)).rowcount
    return {
        "profiles": profiles,
        "saved_jobs": saved,
        "sessions": sessions,
        "llm_cache": cache,
        "rerank_cache": rerank,
        "private_jobs": p6["private_jobs"],
        "user_jobs": p6["user_jobs"],
        "paired_browsers": p6["paired_browsers"],
        "sync_runs": p6["sync_runs"],
        "fit_reports": fit_reports,
        "oauth_grants": grants,
        "alert_inboxes": alert_inboxes,
        "identities": identities,
        "users": users,
    }
