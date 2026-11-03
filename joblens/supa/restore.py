"""Restore user data from Supabase into local SQLite (Plan A Task A9; made safe by fix batch AF3).

- import_bundle: restores user, identities, profiles, saved_jobs, user_jobs (and private jobs), fit_reports.
- maybe_restore_on_sign_in: checks remote on OAuth sign-in when identity is locally unknown; skips on error/timeout.
- restore_all: pulls all user UIDs and imports each bundle (disaster recovery / server rebuild).

Safety rules (AF3). Every refusal logs `restore_skipped` with a `reason` and writes nothing:
- `pending` (audit SA-1): the sign-in path refuses while the outbox or sync_dead holds ANY row for the identity key or
  for a key of the bundle (its user uid included): that is a deletion (or change) the remote has not seen yet, e.g.
  "Delete my data" a moment ago. The operator path skips the whole bundle when its users delete is pending and skips
  each row whose own delete is pending. So a restore never resurrects what was deleted locally.
- `tombstone` (SA-2): the sign-in path refuses when the identity has a local `identity_unlinks` tombstone, and
  import_bundle never inserts a tombstoned identity (tombstones in the bundle are imported first and count too).
- `user_exists` (SA-2): the sign-in path never merges into a user that already exists locally (its uid is present).
  Merging (adding missing rows to an existing user) belongs to the operator `restore --uid/--email/--all` only.
- `key` (SA-3): a sealed column that does not open (InvalidToken) aborts the WHOLE import inside its transaction
  (KeyMismatch), so no placeholder is ever written; callers also open the remote key canary first (canary.py).
- Outbox (SA-11): rows written by the import do not re-enter sync_outbox. The import deletes the outbox rows its own
  INSERTs queued (ids above the mark taken when its BEGIN IMMEDIATE transaction started), in the same transaction:
  SQLite has one writer, so every outbox row with a higher id was written by this import. Chosen over a "restoring"
  flag in the 0015/0017 trigger WHEN clauses because it needs no trigger rewrite and cannot leave sync switched off
  by a stuck flag. The remote already holds these rows verbatim; re-pushing them could only lose information
  (an email that collided locally, a re-linked job's snapshot, a placeholder's source keys).
- Placeholders (SA-11): a saved job whose public job is not local is linked to a private placeholder job, and its
  original `source_keys` are kept in `restored_job_keys` (migration 0018), so a later push re-sends them and a later
  restore can still re-link the save.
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

from cryptography.fernet import Fernet, InvalidToken

from joblens.auth import store
from joblens.db import transaction
from joblens.ingest.dedupe import normalize_title
from joblens.ingest.store import ensure_source, now_iso
from joblens.match.jdfit.lines import resume_sha256 as compute_text_sha
from joblens.supa import crypto
from joblens.supa.canary import KeyMismatch, check_key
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


class RestoreRefused(Exception):
    """The sign-in restore was refused for `reason` (pending | tombstone | user_exists); nothing was written."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _bundle_keys(bundle: dict[str, Any]) -> list[tuple[str, str]]:
    """Every (outbox tbl, outbox key) the bundle would write."""
    keys = [("users", str(bundle["user"]["uid"]))]
    for tbl in ("identities", "identity_unlinks"):
        keys += [
            (tbl, f"{r['provider']}|{r['subject']}")
            for r in bundle.get(tbl) or []
            if r.get("provider") and r.get("subject")
        ]
    for tbl in ("profiles", "saved_jobs", "user_jobs"):
        keys += [(tbl, str(r["uid"])) for r in bundle.get(tbl) or [] if r.get("uid")]
    keys += [("fit_reports", str(r["id"])) for r in bundle.get("fit_reports") or [] if r.get("id")]
    return keys


def _queued(conn: sqlite3.Connection, tbl: str, key: str, *, deletes_only: bool = False) -> bool:
    """True when sync_outbox or sync_dead holds a row (a delete, with `deletes_only`) for (tbl, key) that the remote
    has not seen. sync_dead counts: a dead-lettered delete never reached Supabase either."""
    op = " AND op = 'delete'" if deletes_only else ""
    for table in ("sync_outbox", "sync_dead"):
        if conn.execute(
            f"SELECT 1 FROM {table} WHERE tbl = ? AND key = ?{op} LIMIT 1;", (tbl, key)
        ).fetchone():
            return True
    return False


def _tombstoned(conn: sqlite3.Connection, provider: str, subject: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM identity_unlinks WHERE provider = ? AND subject = ?;", (provider, subject)
        ).fetchone()
        is not None
    )


def _sign_in_refusal(conn: sqlite3.Connection, provider: str, subject: str) -> str | None:
    """The reason to refuse a sign-in restore for (provider, subject) known before any remote call, or None."""
    if _tombstoned(conn, provider, subject):
        return "tombstone"
    key = f"{provider}|{subject}"
    if _queued(conn, "identities", key) or _queued(conn, "identity_unlinks", key):
        return "pending"
    return None


def _unseal(box: Fernet, token: str) -> dict[str, Any]:
    """Open a sealed column; a token that does not open aborts the whole import (audit SA-3), never a placeholder."""
    try:
        data = crypto.unseal(box, token)
    except InvalidToken:
        raise KeyMismatch("a sealed column does not open with JOBLENS_SECRET_KEY") from None
    return data if isinstance(data, dict) else {}


def import_bundle(
    local_conn: sqlite3.Connection,
    bundle: dict[str, Any],
    box: Fernet,
    *,
    sign_in: tuple[str, str] | None = None,
) -> int:
    """Insert user (uid), identities, profiles (session_id=NULL), saved jobs (re-linked or placeholder),

    user jobs (including private jobs), and fit reports from a Supabase user bundle.

    Idempotent: records whose uid (or primary key) already exists locally are skipped (the operator path merges the
    missing ones into an existing user). Returns the count of restored rows.

    `sign_in=(provider, subject)` is the restore-on-sign-in path: it raises RestoreRefused (writing nothing) on a
    tombstone for that identity, any pending outbox/dead row for the identity or the bundle, or a user that already
    exists locally. Raises KeyMismatch (writing nothing, logged `restore_skipped reason=key`) when a sealed column
    does not open. The rows the import writes are not left in sync_outbox (module docstring, SA-11).

    Atomic (audit SA-8): everything runs in one BEGIN IMMEDIATE transaction on `local_conn`, so a failure half-way
    leaves no partial account (and no outbox rows for one). `local_conn` must have no transaction open.
    """
    user_row = bundle.get("user")
    if not user_row or not user_row.get("uid"):
        return 0
    try:
        with transaction(local_conn):
            mark = local_conn.execute("SELECT COALESCE(MAX(id), 0) FROM sync_outbox;").fetchone()[0]
            if sign_in is not None:
                _check_sign_in(local_conn, bundle, sign_in)
            elif _queued(local_conn, "users", str(user_row["uid"]), deletes_only=True):
                log.info("restore_skipped", extra={"reason": "pending"})
                return 0
            n = _import_bundle_rows(local_conn, bundle, user_row, box)
            local_conn.execute("DELETE FROM sync_outbox WHERE id > ?;", (mark,))  # SA-11: not re-pushed
            return n
    except KeyMismatch:
        log.warning("restore_skipped", extra={"reason": "key"})
        raise


def _check_sign_in(conn: sqlite3.Connection, bundle: dict[str, Any], identity: tuple[str, str]) -> None:
    """Inside the import transaction (so a concurrent delete/unlink either committed before it or waits): refuse the
    sign-in restore on a tombstone, any pending row for the identity or the bundle, or an existing local user."""
    reason = _sign_in_refusal(conn, *identity)
    if reason is None and any(_queued(conn, tbl, key) for tbl, key in _bundle_keys(bundle)):
        reason = "pending"
    if (
        reason is None
        and conn.execute("SELECT 1 FROM users WHERE uid = ?;", (str(bundle["user"]["uid"]),)).fetchone()
    ):
        reason = "user_exists"
    if reason is not None:
        raise RestoreRefused(reason)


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

    # 2. Identity unlinks first: a tombstone (local or in the bundle) keeps its identity out (audit SA-2)
    for iu in bundle.get("identity_unlinks") or []:
        provider = iu.get("provider")
        subject = iu.get("subject")
        if not provider or not subject:
            continue
        if _tombstoned(local_conn, provider, subject) or _queued(
            local_conn, "identity_unlinks", f"{provider}|{subject}", deletes_only=True
        ):
            continue
        unlinked_at = _to_iso(iu.get("unlinked_at")) or now_iso()
        cur.execute(
            "INSERT INTO identity_unlinks (provider, subject, user_id, unlinked_at) VALUES (?, ?, ?, ?);",
            (provider, subject, local_user_id, unlinked_at),
        )
        restored_count += 1

    # 3. Identities: never one with a tombstone or a pending delete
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
        if _tombstoned(local_conn, provider, subject) or _queued(
            local_conn, "identities", f"{provider}|{subject}", deletes_only=True
        ):
            continue
        cur.execute(
            "INSERT INTO identities (provider, subject, user_id) VALUES (?, ?, ?);",
            (provider, subject, local_user_id),
        )
        restored_count += 1

    # 4. Profiles
    for prof in bundle.get("profiles") or []:
        prof_uid = prof.get("uid")
        if not prof_uid:
            continue
        cur.execute("SELECT 1 FROM profiles WHERE uid = ?;", (prof_uid,))
        if cur.fetchone() or _queued(local_conn, "profiles", prof_uid, deletes_only=True):
            continue

        enc_data: dict[str, Any] = _unseal(box, prof["enc"]) if prof.get("enc") else {}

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
        if cur.fetchone() or _queued(local_conn, "saved_jobs", sj_uid, deletes_only=True):
            continue

        enc_data = _unseal(box, sj["enc"]) if sj.get("enc") else {}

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
            # keep the original keys: a later push re-sends them, a later restore re-links (SA-11). Keep the
            # remote job_closed too: the placeholder itself is always closed (migration 0019).
            job_closed = enc_data.get("job_closed")
            if source_keys or job_closed is not None:
                cur.execute(
                    "INSERT OR IGNORE INTO restored_job_keys (job_id, source_keys, job_closed) VALUES (?, ?, ?);",
                    (
                        matched_job_id,
                        json.dumps(source_keys, separators=(",", ":")),
                        None if job_closed is None else int(bool(job_closed)),
                    ),
                )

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
        if cur.fetchone() or _queued(local_conn, "user_jobs", uj_uid, deletes_only=True):
            continue

        enc_data = _unseal(box, uj["enc"]) if uj.get("enc") else {}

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
        if cur.fetchone() or _queued(local_conn, "fit_reports", str(fr_id), deletes_only=True):
            continue

        enc_data = _unseal(box, fr["enc"]) if fr.get("enc") else {}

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

    If remote is unconfigured, unreachable, or times out, logs `restore_skipped` and returns None. Also None, with
    `restore_skipped` and nothing written, for the AF3 refusals (module docstring): `tombstone`, `pending`,
    `user_exists`, `key` (the remote key canary or a sealed column does not open).
    If restored, returns the integer user_id.
    """
    if store.get_identity(local_conn, provider, subject) is not None:
        return None

    # Local refusals first: no remote call is needed to know the answer (audit SA-1, SA-2).
    reason = _sign_in_refusal(local_conn, provider, subject)
    if reason is not None:
        log.info("restore_skipped", extra={"reason": reason, "provider": provider})
        return None

    if remote_factory is None or box is None:
        log.info("restore_skipped", extra={"reason": "unconfigured", "provider": provider})
        return None

    def _fetch() -> tuple[dict[str, Any] | None, str | None]:
        remote: Any
        if callable(remote_factory) and not hasattr(remote_factory, "user_bundle_by_identity"):
            remote = remote_factory()
        else:
            remote = remote_factory
        try:
            found = remote.user_bundle_by_identity(provider, subject)
            if not found:
                return None, None
            try:
                check_key(remote, box)  # the key canary, before anything is imported (audit SA-3)
            except KeyMismatch:
                return found, "key"
            return found, None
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
        bundle, refused = fut.result(timeout=timeout_s)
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
    if refused is not None:
        log.warning("restore_skipped", extra={"reason": refused, "provider": provider})
        return None

    try:
        import_bundle(local_conn, bundle, box, sign_in=(provider, subject))
        cur = local_conn.cursor()
        cur.execute("SELECT id FROM users WHERE uid = ?;", (bundle["user"]["uid"],))
        row = cur.fetchone()
        return int(row[0]) if row else None
    except RestoreRefused as exc:
        log.info("restore_skipped", extra={"reason": exc.reason, "provider": provider})
        return None
    except KeyMismatch:
        return None  # import_bundle logged restore_skipped reason=key
    except Exception as exc:
        log.warning(
            "restore_skipped",
            extra={"reason": "import_failed", "error": type(exc).__name__, "provider": provider},
        )
        return None


def restore_all(
    local_conn: sqlite3.Connection, remote: Remote, box: Fernet, *, include_orphans: bool = False
) -> dict[str, Any]:
    """Pull all user UIDs from remote and import each bundle (the operator path: merges into existing users).

    Refuses (raises KeyMismatch, nothing written) when the remote key canary does not open with `box`; a bundle with a
    sealed column that does not open also raises KeyMismatch (earlier bundles stay imported, each is atomic).
    Users with no identities (audit SA-19: nobody can sign into them) are reported and skipped unless
    `include_orphans`.

    Returns {"users": remote users, "restored_records": n, "orphans": {"count", "uids", "restored"}}.
    """
    check_key(remote, box)
    uids = remote.all_user_uids()
    total_restored = 0
    bundles_done = 0
    orphans: list[str] = []
    for uid in uids:
        bundle = remote.user_bundle(uid)
        if not bundle:
            continue
        if not bundle.get("identities"):
            orphans.append(uid)
            if not include_orphans:
                continue
        try:
            total_restored += import_bundle(local_conn, bundle, box)
        except KeyMismatch as exc:  # the CLI says how many bundles were restored before (AF3 fix round 1)
            exc.restored_bundles, exc.total_bundles = bundles_done, len(uids)
            raise
        bundles_done += 1
    return {
        "users": len(uids),
        "restored_records": total_restored,
        "orphans": {"count": len(orphans), "uids": orphans, "restored": bool(include_orphans and orphans)},
    }
