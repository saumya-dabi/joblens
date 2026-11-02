"""Restore user data from Supabase into local SQLite (Plan A Task A9).

- import_bundle: restores user, identities, profiles, saved_jobs, user_jobs (and private jobs), fit_reports.
- maybe_restore_on_sign_in: checks remote on OAuth sign-in when identity is locally unknown; skips on error/timeout.
- restore_all: pulls all user UIDs and imports each bundle (disaster recovery / server rebuild).
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import Fernet

from joblens.auth import store
from joblens.db import transaction
from joblens.ingest.dedupe import normalize_title
from joblens.ingest.store import ensure_source, now_iso
from joblens.match.jdfit.lines import resume_sha256 as compute_text_sha
from joblens.supa import crypto
from joblens.supa.remote import Remote

log = logging.getLogger("joblens.supa.restore")


def _to_iso(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=UTC)
        return val.isoformat()
    return str(val)


def import_bundle(local_conn: sqlite3.Connection, bundle: dict[str, Any], box: Fernet) -> int:
    """Insert user (uid), identities, profiles (session_id=NULL), saved jobs (re-linked or placeholder),

    user jobs (including private jobs), and fit reports from a Supabase user bundle.

    Idempotent: records whose uid (or primary key) already exists locally are skipped.
    Returns the count of restored rows.

    Atomic (audit SA-8): everything runs in one BEGIN IMMEDIATE transaction on `local_conn`, so a failure half-way
    leaves no partial account (and no outbox rows for one). `local_conn` must have no transaction open.
    """
    user_row = bundle.get("user")
    if not user_row or not user_row.get("uid"):
        return 0
    with transaction(local_conn):
        return _import_bundle_rows(local_conn, bundle, user_row, box)


def _import_bundle_rows(
    local_conn: sqlite3.Connection, bundle: dict[str, Any], user_row: dict[str, Any], box: Fernet
) -> int:
    user_uid = str(user_row["uid"])
    restored_count = 0
    cur = local_conn.cursor()

    # 1. User
    cur.execute("SELECT id FROM users WHERE uid = ?;", (user_uid,))
    existing = cur.fetchone()
    if existing is not None:
        local_user_id = existing[0]
    else:
        email = user_row.get("email")
        if email:
            cur.execute("SELECT 1 FROM users WHERE email = ?;", (email,))
            if cur.fetchone():
                email = None  # email taken locally by another account

        now_ts = now_iso()
        created_at = _to_iso(user_row.get("created_at")) or now_ts
        last_seen_at = _to_iso(user_row.get("last_seen_at")) or now_ts

        cur.execute(
            """
            INSERT INTO users (uid, email, display_name, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?);
            """,
            (user_uid, email, user_row.get("display_name"), created_at, last_seen_at),
        )
        local_user_id = cur.lastrowid
        restored_count += 1

    # 2. Identities
    for ident in bundle.get("identities") or []:
        provider = ident.get("provider")
        subject = ident.get("subject")
        if not provider or not subject:
            continue
        cur.execute(
            "SELECT 1 FROM identities WHERE provider = ? AND subject = ?;",
            (provider, subject),
        )
        if cur.fetchone():
            continue
        cur.execute(
            "INSERT INTO identities (provider, subject, user_id) VALUES (?, ?, ?);",
            (provider, subject, local_user_id),
        )
        restored_count += 1

    # 3. Identity unlinks
    for iu in bundle.get("identity_unlinks") or []:
        provider = iu.get("provider")
        subject = iu.get("subject")
        if not provider or not subject:
            continue
        cur.execute(
            "SELECT 1 FROM identity_unlinks WHERE provider = ? AND subject = ?;",
            (provider, subject),
        )
        if cur.fetchone():
            continue
        unlinked_at = _to_iso(iu.get("unlinked_at")) or now_iso()
        cur.execute(
            "INSERT INTO identity_unlinks (provider, subject, user_id, unlinked_at) VALUES (?, ?, ?, ?);",
            (provider, subject, local_user_id, unlinked_at),
        )
        restored_count += 1

    # 4. Profiles
    for prof in bundle.get("profiles") or []:
        prof_uid = prof.get("uid")
        if not prof_uid:
            continue
        cur.execute("SELECT 1 FROM profiles WHERE uid = ?;", (prof_uid,))
        if cur.fetchone():
            continue

        enc_data: dict[str, Any] = {}
        if prof.get("enc"):
            try:
                enc_data = crypto.unseal(box, prof["enc"])
            except Exception:
                enc_data = {}

        resume_text = enc_data.get("resume_text")
        profile_json = enc_data.get("profile_json") or "{}"
        if not isinstance(profile_json, str):
            profile_json = json.dumps(profile_json)

        preferences_json = enc_data.get("preferences_json") or "{}"
        if not isinstance(preferences_json, str):
            preferences_json = json.dumps(preferences_json)

        resume_sha256 = prof.get("resume_sha256") or "unknown"
        parser = prof.get("parser") or "rules"
        llm_status = prof.get("llm_status") or "done"
        now_ts = now_iso()
        created_at = _to_iso(prof.get("created_at")) or now_ts
        updated_at = _to_iso(prof.get("updated_at")) or now_ts

        resume_text_sha256 = compute_text_sha(resume_text) if resume_text else None
        use_llm = 1 if resume_text else 0

        cur.execute(
            """
            INSERT INTO profiles (
                uid, user_id, session_id, resume_sha256, profile_json, preferences_json,
                parser, llm_status, resume_text, resume_text_sha256, use_llm,
                created_at, updated_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                prof_uid,
                local_user_id,
                resume_sha256,
                profile_json,
                preferences_json,
                parser,
                llm_status,
                resume_text,
                resume_text_sha256,
                use_llm,
                created_at,
                updated_at,
            ),
        )
        restored_count += 1

    # 5. Saved jobs
    for sj in bundle.get("saved_jobs") or []:
        sj_uid = sj.get("uid")
        if not sj_uid:
            continue
        cur.execute("SELECT 1 FROM saved_jobs WHERE uid = ?;", (sj_uid,))
        if cur.fetchone():
            continue

        enc_data = {}
        if sj.get("enc"):
            try:
                enc_data = crypto.unseal(box, sj["enc"])
            except Exception:
                enc_data = {}

        note = enc_data.get("note")
        title = enc_data.get("title") or "Restored saved job"
        company = enc_data.get("company") or "Unknown"
        location = enc_data.get("location")
        apply_url = enc_data.get("apply_url")
        source_keys = enc_data.get("source_keys") or []

        matched_job_id: int | None = None
        for sk in source_keys:
            if isinstance(sk, (list, tuple)) and len(sk) >= 2:
                cur.execute(
                    "SELECT job_id FROM job_sources WHERE source_id = ? AND external_id = ?;",
                    (sk[0], sk[1]),
                )
                row = cur.fetchone()
                if row:
                    matched_job_id = row[0]
                    break

        if matched_job_id is None:
            placeholder_fp = f"restored:{user_uid}:{sj_uid}"
            cur.execute("SELECT id FROM jobs WHERE fingerprint = ?;", (placeholder_fp,))
            row = cur.fetchone()
            if row:
                matched_job_id = row[0]
            else:
                now_ts = now_iso()
                cur.execute(
                    """
                    INSERT INTO jobs (
                        fingerprint, title, company_name, location_raw, apply_url,
                        owner_user_id, owner_session_id, closed_at, title_key,
                        first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?);
                    """,
                    (
                        placeholder_fp,
                        title,
                        company,
                        location,
                        apply_url,
                        local_user_id,
                        now_ts,
                        normalize_title(title),
                        now_ts,
                        now_ts,
                    ),
                )
                matched_job_id = cur.lastrowid

        updated_at = _to_iso(sj.get("updated_at")) or now_iso()
        status = sj.get("status") or "saved"
        cur.execute(
            """
            INSERT OR IGNORE INTO saved_jobs (
                uid, user_id, session_id, job_id, status, note, updated_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?);
            """,
            (
                sj_uid,
                local_user_id,
                matched_job_id,
                status,
                note,
                updated_at,
            ),
        )
        if cur.rowcount > 0:
            restored_count += 1

    # 6. User jobs
    for uj in bundle.get("user_jobs") or []:
        uj_uid = uj.get("uid")
        if not uj_uid:
            continue
        cur.execute("SELECT 1 FROM user_jobs WHERE uid = ?;", (uj_uid,))
        if cur.fetchone():
            continue

        enc_data = {}
        if uj.get("enc"):
            try:
                enc_data = crypto.unseal(box, uj["enc"])
            except Exception:
                enc_data = {}

        title = enc_data.get("title") or "Restored user job"
        company = enc_data.get("company") or "Unknown"
        location = enc_data.get("location")
        apply_url = enc_data.get("apply_url")
        description_text = enc_data.get("description_text")
        external_ref = enc_data.get("external_ref")
        via = uj.get("via") or "paste"
        platform = uj.get("platform")
        added_at = _to_iso(uj.get("added_at")) or now_iso()

        job_id: int | None = None
        if apply_url:
            cur.execute(
                """
                SELECT id FROM jobs
                WHERE (canonical_url = ? OR apply_url = ?) AND owner_user_id IS NULL AND closed_at IS NULL
                ORDER BY id LIMIT 1;
                """,
                (apply_url, apply_url),
            )
            row = cur.fetchone()
            if row:
                job_id = row[0]

        if job_id is None:
            priv_fp = f"restored:{user_uid}:{uj_uid}"
            cur.execute("SELECT id FROM jobs WHERE fingerprint = ?;", (priv_fp,))
            row = cur.fetchone()
            if row:
                job_id = row[0]
            else:
                source_id = f"user_{via}"
                ensure_source(local_conn, source_id, "user")
                cur.execute(
                    """
                    INSERT INTO jobs (
                        fingerprint, canonical_url, title, company_name, location_raw,
                        description_text, apply_url, owner_user_id, owner_session_id,
                        title_key, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?);
                    """,
                    (
                        priv_fp,
                        apply_url,
                        title,
                        company,
                        location,
                        description_text,
                        apply_url,
                        local_user_id,
                        normalize_title(title),
                        added_at,
                        added_at,
                    ),
                )
                job_id = cur.lastrowid
                cur.execute(
                    """
                    INSERT OR IGNORE INTO job_sources (job_id, source_id, external_id, source_url, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (job_id, source_id, priv_fp, apply_url, added_at, added_at),
                )

        cur.execute(
            """
            INSERT OR IGNORE INTO user_jobs (
                uid, user_id, session_id, job_id, via, platform, external_ref, added_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?);
            """,
            (
                uj_uid,
                local_user_id,
                job_id,
                via,
                platform,
                external_ref,
                added_at,
            ),
        )
        if cur.rowcount > 0:
            restored_count += 1

    # 7. Fit reports
    for fr in bundle.get("fit_reports") or []:
        fr_id = fr.get("id")
        if not fr_id:
            continue
        cur.execute("SELECT 1 FROM fit_reports WHERE id = ?;", (fr_id,))
        if cur.fetchone():
            continue

        enc_data = {}
        if fr.get("enc"):
            try:
                enc_data = crypto.unseal(box, fr["enc"])
            except Exception:
                enc_data = {}

        title = enc_data.get("title") or ""
        company = enc_data.get("company")
        source_url = enc_data.get("source_url")
        jd_text = enc_data.get("jd_text") or ""
        stage2_json = enc_data.get("stage2_json") or "{}"
        if not isinstance(stage2_json, str):
            stage2_json = json.dumps(stage2_json)
        result_json = enc_data.get("result_json")
        if result_json is not None and not isinstance(result_json, str):
            result_json = json.dumps(result_json)

        status = fr.get("status") or "done"
        created_at = _to_iso(fr.get("created_at")) or now_iso()
        finished_at = _to_iso(fr.get("finished_at"))

        cur.execute(
            "SELECT id FROM profiles WHERE user_id = ? ORDER BY id DESC LIMIT 1;",
            (local_user_id,),
        )
        row = cur.fetchone()
        profile_id = row[0] if row else None

        cur.execute(
            """
            INSERT INTO fit_reports (
                id, session_id, user_id, profile_id, resume_source, title, company,
                source_url, jd_text, status, stage2_json, result_json, created_at, finished_at
            ) VALUES (?, NULL, ?, ?, 'profile', ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                fr_id,
                local_user_id,
                profile_id,
                title,
                company,
                source_url,
                jd_text,
                status,
                stage2_json,
                result_json,
                created_at,
                finished_at,
            ),
        )
        restored_count += 1

    return restored_count


def maybe_restore_on_sign_in(
    local_conn: sqlite3.Connection,
    remote_factory: Callable[[], Remote] | None,
    box: Fernet | None,
    provider: str,
    subject: str,
    timeout_s: float = 6.0,
) -> int | None:
    """Check remote by identity before sign_in if no local identity matches.

    If remote is unconfigured, unreachable, or times out, logs `restore_skipped` and returns None.
    If restored, returns the integer user_id.
    """
    if store.get_identity(local_conn, provider, subject) is not None:
        return None

    if remote_factory is None or box is None:
        log.info("restore_skipped", extra={"reason": "unconfigured", "provider": provider})
        return None

    def _fetch() -> dict[str, Any] | None:
        remote: Any
        if callable(remote_factory) and not hasattr(remote_factory, "user_bundle_by_identity"):
            remote = remote_factory()
        else:
            remote = remote_factory
        try:
            return remote.user_bundle_by_identity(provider, subject)
        finally:
            if hasattr(remote, "close") and callable(remote.close):
                with contextlib.suppress(Exception):
                    remote.close()

    bundle: dict[str, Any] | None = None
    # Not a `with` block (audit SA-7): its exit joins the worker thread, so a hung fetch would hold the sign-in long
    # past `timeout_s`. On timeout the stuck thread is abandoned; it only talks to the remote (never local_conn), and
    # the remote's own connect/statement timeouts end it.
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="supa-restore")
    try:
        fut = ex.submit(_fetch)
        bundle = fut.result(timeout=timeout_s)
    except concurrent.futures.TimeoutError:
        log.warning("restore_skipped", extra={"reason": "timeout", "provider": provider})
        return None
    except Exception as exc:
        log.warning(
            "restore_skipped",
            extra={"reason": "error", "error": type(exc).__name__, "provider": provider},
        )
        return None
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    if not bundle:
        log.info("restore_skipped", extra={"reason": "not_found", "provider": provider})
        return None

    try:
        import_bundle(local_conn, bundle, box)
        cur = local_conn.cursor()
        cur.execute("SELECT id FROM users WHERE uid = ?;", (bundle["user"]["uid"],))
        row = cur.fetchone()
        return int(row[0]) if row else None
    except Exception as exc:
        log.warning(
            "restore_skipped",
            extra={"reason": "import_failed", "error": type(exc).__name__, "provider": provider},
        )
        return None


def restore_all(local_conn: sqlite3.Connection, remote: Remote, box: Fernet) -> dict[str, int]:
    """Pull all user UIDs from remote and import each bundle.

    Returns {"users": int, "restored_records": int}.
    """
    uids = remote.all_user_uids()
    total_restored = 0
    for uid in uids:
        bundle = remote.user_bundle(uid)
        if bundle:
            total_restored += import_bundle(local_conn, bundle, box)
    return {"users": len(uids), "restored_records": total_restored}
