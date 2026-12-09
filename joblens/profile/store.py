"""Guest sessions and profile rows (DR-008).

Sessions: the cookie `jl_sid` carries a random 256-bit token; the sessions table stores only sha256(token) as its
id, so a database leak doesn't hand out live sessions. Guest sessions expire 24 h after creation (no sliding
renewal), and the retention purge deletes them with their profiles and saved jobs.

Profiles: one per guest session, or per signed-in user across all their devices (a new upload replaces the previous
one, and so does a guest's upload brought in at sign-in: drop_owned_profiles; ownership: owned_where, DR-020). Rows
hold the file's sha256, the parsed profile JSON and (DR-013) the extracted resume text for the Stage 3 rerank, never
the file. The text is not kept when the user opted out of the LLM. Deleting a profile (re-upload, the guest upgrade
at sign-in, delete-my-data, the 24 h purge) also deletes its rerank status, its match_cache rerank rows (unless
another live profile has the same text), the llm_cache 'profile' rows its parse and reranks wrote, and the fit
reports made from it (fit_reports.profile_id ON DELETE CASCADE).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.db import transaction
from joblens.match.jdfit.lines import resume_sha256 as text_sha256
from joblens.match.jdfit.rerank import purge_rerank_cache
from joblens.profile.models import SENIORITIES, Preferences, Profile

GUEST_TTL = timedelta(hours=24)
TS = "%Y-%m-%dT%H:%M:%SZ"


def now_utc() -> datetime:
    return datetime.now(UTC)


def ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(TS)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_guest_session(conn: sqlite3.Connection, now: datetime | None = None) -> tuple[str, str]:
    """Create a guest session. Returns (token for the cookie, session id = sha256(token))."""
    now = now or now_utc()
    token = secrets.token_urlsafe(32)
    sid = token_hash(token)
    conn.execute(
        "INSERT INTO sessions(id, user_id, created_at, expires_at) VALUES (?, NULL, ?, ?)",
        (sid, ts(now), ts(now + GUEST_TTL)),
    )
    return token, sid


def session_for_token(conn: sqlite3.Connection, token: str | None, now: datetime | None = None) -> str | None:
    """The live session id for a cookie token, or None (missing, unknown or expired)."""
    if not token or len(token) > 200:
        return None
    sid = token_hash(token)
    row = conn.execute(
        "SELECT id FROM sessions WHERE id = ? AND expires_at > ?", (sid, ts(now or now_utc()))
    ).fetchone()
    return row[0] if row else None


def owned_where(session_id: str, alias: str = "") -> tuple[str, tuple[str, str]]:
    """SQL predicate for rows (profiles, fit_reports) the session owns (DR-020): the row's session is this one, or
    the row belongs to a user and that user is the session's. A guest owns by session only; a signed-in user owns
    by user, so every device signed in at once reaches the same rows. Returns (sql, args)."""
    p = f"{alias}." if alias else ""
    return (
        f"({p}session_id = ? OR ({p}user_id IS NOT NULL AND {p}user_id = (SELECT user_id FROM sessions WHERE id = ?)))",
        (session_id, session_id),
    )


def latest_profile_id(conn: sqlite3.Connection, session_id: str) -> int | None:
    """The newest profile the session owns (a signed-in session: the user's), or None."""
    where, args = owned_where(session_id)
    row = conn.execute(f"SELECT id FROM profiles WHERE {where} ORDER BY id DESC LIMIT 1", args).fetchone()
    return int(row[0]) if row else None


def drop_owned_profiles(conn: sqlite3.Connection, session_id: str, keep_shas: set[str] | None = None) -> None:
    """Delete every profile the session owns (owned_where: a guest's, or all of a signed-in user's) because a newer
    upload replaces it: a re-upload (insert_profile) or a guest's upload brought in at sign-in (auth.store, R11).
    Their cache rows go first (_drop_profile_cache; `keep_shas`: resume-text hashes the newcomer still needs), and
    the fit reports made from them go with them (fit_reports.profile_id ON DELETE CASCADE, R12: their citations
    point at lines of the replaced resume). Call inside the replacing transaction."""
    where, args = owned_where(session_id)
    old = [r[0] for r in conn.execute(f"SELECT id FROM profiles WHERE {where}", args)]
    _drop_profile_cache(conn, old, keep_shas=keep_shas)
    if old:
        marks = ",".join("?" * len(old))
        conn.execute(f"DELETE FROM profiles WHERE id IN ({marks})", old)


def kept_preferences(conn: sqlite3.Connection, session_id: str) -> Preferences | None:
    """DR-045: the preferences a new resume inherits. When the session (a signed-in session: the user) already has a
    profile whose preferences the person set themselves (preferences_user_set), a replacing upload keeps them, so
    target titles, places, the salary floor and dealbreakers survive a new resume. None when there is no such
    profile; the fictional /demo sample never passes its preferences on."""
    from joblens.web.demo import demo_sha256

    where, args = owned_where(session_id)
    row = conn.execute(
        f"SELECT preferences_json FROM profiles WHERE {where} AND preferences_user_set = 1"
        " AND resume_sha256 != ? ORDER BY id DESC LIMIT 1",
        (*args, demo_sha256()),
    ).fetchone()
    if row is None:
        return None
    try:
        return Preferences.model_validate_json(row[0])
    except ValueError:
        return None


def insert_profile(
    conn: sqlite3.Connection,
    session_id: str,
    resume_sha256: str,
    profile: Profile,
    preferences: Preferences,
    llm_status: str,
    resume_text: str | None = None,
    use_llm: bool = True,
    preferences_user_set: bool = False,
) -> int:
    """Store a new profile for the session, replacing (and purging) the previous ones it owns: a guest's, or for a
    signed-in session every profile of the user (drop_owned_profiles; DR-020: one current profile on every device).
    `resume_text` is kept only when the user allows the LLM (DR-013); without it the rerank serves Stage 2
    fallbacks. `preferences_user_set`: the preferences are the person's own (kept_preferences, DR-045), so the AI
    resume read must not swap them for its defaults (finish_llm_merge)."""
    text = resume_text if (use_llm and resume_text and resume_text.strip()) else None
    tsha = text_sha256(text) if text else None
    with transaction(conn):
        drop_owned_profiles(conn, session_id, keep_shas={tsha} if tsha else set())
        # user_id: a signed-in session's profile belongs to the user (P6), so the guest purge leaves it alone.
        cur = conn.execute(
            "INSERT INTO profiles(session_id, user_id, resume_sha256, profile_json, preferences_json, parser,"
            " llm_status, resume_text, resume_text_sha256, use_llm, preferences_user_set)"
            " VALUES (?, (SELECT user_id FROM sessions WHERE id = ?), ?, ?, ?, 'rules', ?, ?, ?, ?, ?)",
            (
                session_id,
                session_id,
                resume_sha256,
                profile.model_dump_json(),
                preferences.model_dump_json(),
                llm_status,
                text,
                tsha,
                1 if use_llm else 0,
                1 if preferences_user_set else 0,
            ),
        )
        return int(cur.lastrowid)


def get_rerank_inputs(conn: sqlite3.Connection, profile_id: int) -> sqlite3.Row | None:
    """The fields the background rerank needs (resume text included). No session check: callers check first."""
    return conn.execute(
        "SELECT id, session_id, user_id, profile_json, preferences_json, resume_text, resume_text_sha256, use_llm,"
        " updated_at FROM profiles WHERE id = ?",
        (profile_id,),
    ).fetchone()


def get_profile_row(conn: sqlite3.Connection, profile_id: int, session_id: str) -> sqlite3.Row | None:
    """The profile when the session owns it (owned_where), else None."""
    where, args = owned_where(session_id)
    return conn.execute(
        "SELECT id, profile_json, preferences_json, parser, llm_status, preferences_user_set, created_at,"
        f" updated_at FROM profiles WHERE id = ? AND {where}",
        (profile_id, *args),
    ).fetchone()


def row_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "profile_id": row["id"],
        "profile": json.loads(row["profile_json"]),
        "preferences": json.loads(row["preferences_json"]),
        "status": row["parser"],
        "llm": row["llm_status"],
        "updated_at": row["updated_at"],
    }


def update_preferences(
    conn: sqlite3.Connection, profile_id: int, session_id: str, prefs: Preferences
) -> bool:
    where, args = owned_where(session_id)
    cur = conn.execute(
        "UPDATE profiles SET preferences_json = ?, preferences_user_set = 1,"
        f" updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ? AND {where}",
        (prefs.model_dump_json(), profile_id, *args),
    )
    return cur.rowcount > 0


PROFILE_EDIT_FIELDS = ("titles", "total_years", "seniority", "skills")
MAX_EDIT_TITLES = 20
MAX_EDIT_SKILLS = 80
_UNSET: Any = object()


class ProfileEditError(ValueError):
    """Invalid profile edit; `errors` maps a field name to a message for the user."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


class ProfileBusy(RuntimeError):
    """The background LLM merge is still writing this profile (llm_status = 'pending')."""


def _edit_list(value: Any, field: str, limit: int, errors: dict[str, str]) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        errors[field] = "Use a list of text values."
        return None
    if len(value) > limit:
        errors[field] = f"Keep it to {limit} or fewer."
        return None
    return list(value)


def validate_profile_edit(
    *, titles: Any = _UNSET, total_years: Any = _UNSET, seniority: Any = _UNSET, skills: Any = _UNSET
) -> dict[str, Any]:
    """The validated changes for update_profile_fields (only the given fields). Raises ProfileEditError."""
    errors: dict[str, str] = {}
    changes: dict[str, Any] = {}
    if titles is not _UNSET:
        v = _edit_list(titles, "titles", MAX_EDIT_TITLES, errors)
        if v is not None:
            changes["titles"] = v
    if skills is not _UNSET:
        v = _edit_list(skills, "skills", MAX_EDIT_SKILLS, errors)
        if v is not None:
            changes["skills"] = v
    if total_years is not _UNSET:
        try:
            years = float("nan") if isinstance(total_years, bool) else float(total_years or 0)
        except (TypeError, ValueError):
            years = float("nan")
        if not 0 <= years <= 60:  # also rejects NaN
            errors["total_years"] = "Use a number of years from 0 to 60, for example 6 or 6.5."
        else:
            changes["total_years"] = years
    if seniority is not _UNSET:
        s = str(seniority or "").strip().lower() or None
        if s is not None and s not in SENIORITIES:
            errors["seniority"] = f"Use one of {', '.join(SENIORITIES)}."
        else:
            changes["seniority"] = s
    if errors:
        raise ProfileEditError(errors)
    return changes


def update_profile_fields(
    conn: sqlite3.Connection,
    profile_id: int,
    session_id: str,
    *,
    titles: Any = _UNSET,
    total_years: Any = _UNSET,
    seniority: Any = _UNSET,
    skills: Any = _UNSET,
) -> Profile | None:
    """Edit the user-editable profile fields (titles, total_years, seniority, skills); the others are kept.

    Only the given fields change. Returns the saved Profile, or None when the session doesn't own the profile
    (owned_where).
    Raises ProfileEditError (field -> message) on invalid input and ProfileBusy while the background LLM merge
    may still write the row (the write is also guarded in SQL, so the merge can't be overwritten). The caller
    drops cached feeds for the profile (match.api.invalidate_profile)."""
    changes = validate_profile_edit(
        titles=titles, total_years=total_years, seniority=seniority, skills=skills
    )
    where, args = owned_where(session_id)
    with transaction(conn):
        row = conn.execute(
            f"SELECT profile_json, llm_status FROM profiles WHERE id = ? AND {where}",
            (profile_id, *args),
        ).fetchone()
        if row is None:
            return None
        if row[1] == "pending":
            raise ProfileBusy("the profile is still being read")
        data = json.loads(row[0])
        data.update(changes)
        profile = Profile.model_validate(data)
        conn.execute(
            "UPDATE profiles SET profile_json = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')"
            f" WHERE id = ? AND {where} AND llm_status != 'pending'",
            (profile.model_dump_json(), profile_id, *args),
        )
    return profile


def finish_llm_merge(
    conn: sqlite3.Connection,
    profile_id: int,
    merged: Profile | None,
    default_prefs: Preferences | None,
    meta: dict[str, Any],
) -> bool:
    """Write the background result. Returns False when the profile was deleted meanwhile."""
    meta_json = json.dumps({k: v for k, v in meta.items() if k != "text"})
    with transaction(conn):
        row = conn.execute("SELECT preferences_user_set FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        if row is None:
            return False
        if merged is None:
            conn.execute(
                "UPDATE profiles SET llm_status = 'failed', llm_meta_json = ?,"
                " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
                (meta_json, profile_id),
            )
            return True
        conn.execute(
            "UPDATE profiles SET profile_json = ?, parser = 'hybrid', llm_status = 'done', llm_meta_json = ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
            (merged.model_dump_json(), meta_json, profile_id),
        )
        if not row[0] and default_prefs is not None:
            conn.execute(
                "UPDATE profiles SET preferences_json = ? WHERE id = ?",
                (default_prefs.model_dump_json(), profile_id),
            )
        return True


def _drop_profile_cache(
    conn: sqlite3.Connection, profile_ids: list[int], keep_shas: set[str] | None = None
) -> tuple[int, int]:
    """Delete what these (about to be deleted) profiles left in the caches: the cached LLM parse and the llm_cache
    'profile' rows their reranks wrote (both hold personal data), their rerank status rows, and their match_cache
    rerank rows unless another surviving profile (or `keep_shas`) has the same resume text.
    Returns (llm_cache rows, match_cache rerank rows) deleted. Call inside the deleting transaction."""
    if not profile_ids:
        return 0, 0
    keys: set[str] = set()
    shas: set[str] = set()
    marks = ",".join("?" * len(profile_ids))
    for row in conn.execute(
        f"SELECT llm_meta_json, resume_text_sha256 FROM profiles WHERE id IN ({marks})", profile_ids
    ):
        key = json.loads(row[0] or "{}").get("cache_key")
        if key:
            keys.add(key)
        if row[1]:
            shas.add(row[1])
    for row in conn.execute(
        f"SELECT llm_keys_json, resume_text_sha256 FROM rerank_jobs WHERE profile_id IN ({marks})",
        profile_ids,
    ):
        keys.update(k for k in json.loads(row[0] or "[]") if isinstance(k, str))
        if row[1]:
            shas.add(row[1])
    n_llm = 0
    for key in keys:
        n_llm += conn.execute("DELETE FROM llm_cache WHERE key = ? AND kind = 'profile'", (key,)).rowcount
    conn.execute(f"DELETE FROM rerank_jobs WHERE profile_id IN ({marks})", profile_ids)
    still_used = {
        r[0]
        for r in conn.execute(
            f"SELECT DISTINCT resume_text_sha256 FROM profiles WHERE id NOT IN ({marks})"
            " AND resume_text_sha256 IS NOT NULL",
            profile_ids,
        )
    } | (keep_shas or set())
    n_rerank = purge_rerank_cache(conn, sorted(shas - still_used))
    return n_llm, n_rerank


PAIRING_CODE_LABEL = "code:pending"  # joblens.pairing.store.CODE_LABEL (pairing imports this module)


def _p6_where(session_id: str, user_id: int | None) -> dict[str, tuple[str, tuple[Any, ...]]]:
    """Owner predicates for the P6 tables (userjobs.store.Owner semantics: a signed-in user owns by user_id, a guest
    by session_id with user_id NULL; guest-private jobs carry owner_user_id 0)."""
    if user_id is not None:
        return {
            "user_jobs": ("user_id = ?", (user_id,)),
            "private_jobs": ("owner_user_id = ?", (user_id,)),
            "pairing": ("user_id = ?", (user_id,)),
            "sync_runs": ("user_id = ?", (user_id,)),
        }
    return {
        "user_jobs": ("session_id = ? AND user_id IS NULL", (session_id,)),
        "private_jobs": ("owner_user_id = 0 AND owner_session_id = ?", (session_id,)),
        "pairing": ("session_id = ? AND user_id IS NULL", (session_id,)),
        "sync_runs": ("session_id = ? AND user_id IS NULL", (session_id,)),
    }


def p6_counts(conn: sqlite3.Connection, session_id: str, user_id: int | None = None) -> dict[str, int]:
    """What delete-my-data removes from P6: brought-in job links (alerts, extension, pasted links), private job
    rows, paired browsers (unrevoked extension tokens; pending pairing codes are not browsers) and sync runs."""
    w = _p6_where(session_id, user_id)

    def n(sql: str, key: str) -> int:
        where, args = w[key]
        return int(conn.execute(sql.format(where=where), args).fetchone()[0])

    return {
        "user_jobs": n("SELECT COUNT(*) FROM user_jobs WHERE {where}", "user_jobs"),
        "private_jobs": n("SELECT COUNT(*) FROM jobs WHERE {where}", "private_jobs"),
        "paired_browsers": int(
            conn.execute(
                f"SELECT COUNT(*) FROM pairing_tokens WHERE {w['pairing'][0]} AND label <> ? AND revoked_at IS NULL",
                (*w["pairing"][1], PAIRING_CODE_LABEL),
            ).fetchone()[0]
        ),
        "sync_runs": n("SELECT COUNT(*) FROM sync_runs WHERE {where}", "sync_runs"),
    }


def delete_p6_data(conn: sqlite3.Connection, session_id: str, user_id: int | None = None) -> dict[str, int]:
    """Delete an owner's P6 rows explicitly (call inside a transaction). The session/user cascades would remove them
    too; deleting here makes the counts exact and doesn't depend on the cascade. Links go first, so links to the
    owner's private jobs are counted before the job rows cascade them away."""
    counts = p6_counts(conn, session_id, user_id)
    w = _p6_where(session_id, user_id)
    conn.execute(f"DELETE FROM user_jobs WHERE {w['user_jobs'][0]}", w["user_jobs"][1])
    conn.execute(f"DELETE FROM jobs WHERE {w['private_jobs'][0]}", w["private_jobs"][1])
    conn.execute(f"DELETE FROM pairing_tokens WHERE {w['pairing'][0]}", w["pairing"][1])
    conn.execute(f"DELETE FROM sync_runs WHERE {w['sync_runs'][0]}", w["sync_runs"][1])
    return counts


def session_data_counts(conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    """The delete-my-data confirm page's counts for this session (a signed-in session counts the user's data)."""
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    uid = int(row[0]) if row and row[0] is not None else None
    if uid is not None:
        profiles = conn.execute(
            "SELECT COUNT(*) FROM profiles WHERE user_id = ? OR session_id IN (SELECT id FROM sessions WHERE"
            " user_id = ?)",
            (uid, uid),
        ).fetchone()[0]
        saved = conn.execute("SELECT COUNT(*) FROM saved_jobs WHERE user_id = ?", (uid,)).fetchone()[0]
    else:
        profiles = conn.execute(
            "SELECT COUNT(*) FROM profiles WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        saved = conn.execute(
            "SELECT COUNT(*) FROM saved_jobs WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
    return {
        "signed_in": uid is not None,
        "profiles": int(profiles),
        "saved": int(saved),
        **p6_counts(conn, session_id, uid),
    }


EMPTY_DELETE = {
    "profiles": 0,
    "saved_jobs": 0,
    "sessions": 0,
    "llm_cache": 0,
    "rerank_cache": 0,
    "user_jobs": 0,
    "private_jobs": 0,
    "paired_browsers": 0,
    "sync_runs": 0,
}


def delete_session_data(conn: sqlite3.Connection, session_id: str) -> dict[str, int]:
    """Delete-my-data for a guest: the session's profiles (with their resume text, cached LLM parses and reranks,
    rerank status), saved jobs, the jobs it brought in (user_jobs links and its private job rows), paired browsers
    (extension tokens and pending codes), sync runs and the session."""
    with transaction(conn):
        pids = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (session_id,))]
        cache, rerank = _drop_profile_cache(conn, pids)
        profiles = conn.execute("DELETE FROM profiles WHERE session_id = ?", (session_id,)).rowcount
        saved = conn.execute("DELETE FROM saved_jobs WHERE session_id = ?", (session_id,)).rowcount
        p6 = delete_p6_data(conn, session_id)
        sessions = conn.execute(
            "DELETE FROM sessions WHERE id = ? AND user_id IS NULL", (session_id,)
        ).rowcount
    return {
        "profiles": profiles,
        "saved_jobs": saved,
        "sessions": sessions,
        "llm_cache": cache,
        "rerank_cache": rerank,
        **p6,
    }
