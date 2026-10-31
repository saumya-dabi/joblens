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
row, which cascades to identities, oauth_grants and sessions (user_jobs, private jobs, pairing tokens and sync_runs
are deleted explicitly first, profile.store.delete_p6_data, so their counts are exact).
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any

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

USER_TTL = timedelta(days=30)


def find_or_create_user(conn: sqlite3.Connection, ident: Identity) -> tuple[int, bool]:
    """(user id, created). Known identity -> its user. Else a verified Google/LinkedIn email links to the user with
    that email. Else a new user. Call inside a transaction."""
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
    if uploads:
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
        cache, rerank = _drop_profile_cache(conn, pids)
        marks = ",".join("?" * len(pids))
        profiles = conn.execute(f"DELETE FROM profiles WHERE id IN ({marks})", pids).rowcount if pids else 0
        saved = conn.execute("DELETE FROM saved_jobs WHERE user_id = ?", (uid,)).rowcount
        # brought-in job links (counted before the private rows cascade theirs away), private jobs, paired
        # browsers and sync runs
        p6 = delete_p6_data(conn, "", uid)
        grants = conn.execute("DELETE FROM oauth_grants WHERE user_id = ?", (uid,)).rowcount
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
        "identities": identities,
        "users": users,
    }
