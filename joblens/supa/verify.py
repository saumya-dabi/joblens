"""Supabase backfill and verify utilities (Plan A Task A8).

- backfill: enqueues all signed-in user-owned rows into sync_outbox (ignores guests).
- verify: checks row counts and decrypted snapshot content hashes between local SQLite and remote Supabase.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from joblens.supa import crypto
from joblens.supa.push import TABLE_ORDER
from joblens.supa.remote import Remote
from joblens.supa.serialize import snapshot


def backfill(local_conn: sqlite3.Connection) -> int:
    """Enqueue all signed-in user-owned rows into sync_outbox. Ignores guest rows."""
    cur = local_conn.cursor()

    total_enqueued = 0

    # 1. users (signed-in only: id > 0, excluding sentinel user 0)
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'users', uid, 'upsert'
        FROM users
        WHERE uid IS NOT NULL AND id > 0;
        """
    )
    total_enqueued += cur.rowcount

    # 2. identities
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'identities', i.provider || '|' || i.subject, 'upsert'
        FROM identities i
        JOIN users u ON u.id = i.user_id
        WHERE u.id > 0;
        """
    )
    total_enqueued += cur.rowcount

    # 3. identity_unlinks
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'identity_unlinks', iu.provider || '|' || iu.subject, 'upsert'
        FROM identity_unlinks iu
        JOIN users u ON u.id = iu.user_id
        WHERE u.id > 0;
        """
    )
    total_enqueued += cur.rowcount

    # 4. profiles (signed-in only)
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'profiles', uid, 'upsert'
        FROM profiles
        WHERE user_id > 0 AND uid IS NOT NULL;
        """
    )
    total_enqueued += cur.rowcount

    # 5. saved_jobs (signed-in only)
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'saved_jobs', uid, 'upsert'
        FROM saved_jobs
        WHERE user_id > 0 AND uid IS NOT NULL;
        """
    )
    total_enqueued += cur.rowcount

    # 6. user_jobs (signed-in only)
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'user_jobs', uid, 'upsert'
        FROM user_jobs
        WHERE user_id > 0 AND uid IS NOT NULL;
        """
    )
    total_enqueued += cur.rowcount

    # 7. fit_reports (signed-in only)
    cur.execute(
        """
        INSERT INTO sync_outbox (tbl, key, op)
        SELECT 'fit_reports', id, 'upsert'
        FROM fit_reports
        WHERE user_id > 0;
        """
    )
    total_enqueued += cur.rowcount

    local_conn.commit()
    return total_enqueued


TIMESTAMP_FIELDS: frozenset[str] = frozenset(
    {"created_at", "finished_at", "unlinked_at", "added_at", "last_seen_at", "updated_at"}
)


def _normalize_timestamp(val: Any) -> Any:
    if isinstance(val, datetime):
        dt = val
        dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        dt = dt.replace(microsecond=0)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(val, str):
        try:
            s = val[:-1] + "+00:00" if val.endswith(("Z", "z")) else val
            dt = datetime.fromisoformat(s)
            dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            dt = dt.replace(microsecond=0)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, TypeError):
            return val
    return val


def _normalize_row(row: dict[str, Any], box: Fernet, tbl: str | None = None) -> dict[str, Any]:
    norm: dict[str, Any] = {}
    for k, v in row.items():
        if k == "enc":
            if v is not None:
                try:
                    norm["_decrypted"] = crypto.unseal(box, v)
                except InvalidToken:
                    norm["_decrypted"] = "__INVALID_TOKEN__"
            else:
                norm["_decrypted"] = None
        else:
            if k in TIMESTAMP_FIELDS:
                norm[k] = _normalize_timestamp(v)
            else:
                norm[k] = v

    if tbl == "users" and "updated_at" in norm:
        del norm["updated_at"]

    return norm


def _row_hash(norm: dict[str, Any]) -> str:
    canonical = json.dumps(norm, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _get_local_keys(local_conn: sqlite3.Connection) -> dict[str, list[str]]:
    cur = local_conn.cursor()
    keys: dict[str, list[str]] = {}

    cur.execute("SELECT uid FROM users WHERE uid IS NOT NULL AND id > 0 ORDER BY uid;")
    keys["users"] = [r[0] for r in cur.fetchall()]

    cur.execute(
        "SELECT i.provider || '|' || i.subject FROM identities i JOIN users u ON u.id = i.user_id WHERE u.id > 0 ORDER BY 1;"
    )
    keys["identities"] = [r[0] for r in cur.fetchall()]

    cur.execute(
        "SELECT iu.provider || '|' || iu.subject FROM identity_unlinks iu JOIN users u ON u.id = iu.user_id WHERE u.id > 0 ORDER BY 1;"
    )
    keys["identity_unlinks"] = [r[0] for r in cur.fetchall()]

    cur.execute("SELECT uid FROM profiles WHERE user_id > 0 AND uid IS NOT NULL ORDER BY uid;")
    keys["profiles"] = [r[0] for r in cur.fetchall()]

    cur.execute("SELECT uid FROM saved_jobs WHERE user_id > 0 AND uid IS NOT NULL ORDER BY uid;")
    keys["saved_jobs"] = [r[0] for r in cur.fetchall()]

    cur.execute("SELECT uid FROM user_jobs WHERE user_id > 0 AND uid IS NOT NULL ORDER BY uid;")
    keys["user_jobs"] = [r[0] for r in cur.fetchall()]

    cur.execute("SELECT id FROM fit_reports WHERE user_id > 0 ORDER BY id;")
    keys["fit_reports"] = [r[0] for r in cur.fetchall()]

    return keys


def _get_remote_rows(remote: Remote) -> dict[str, dict[str, dict[str, Any]]]:
    remote_rows: dict[str, dict[str, dict[str, Any]]] = {t: {} for t in TABLE_ORDER}
    rows_fn = getattr(remote, "rows", None)
    if callable(rows_fn):
        for tbl in TABLE_ORDER:
            res_rows = rows_fn(tbl)
            if isinstance(res_rows, list):
                for r in res_rows:
                    if tbl == "users":
                        k = r["uid"]
                    elif tbl in ("identities", "identity_unlinks"):
                        k = f"{r['provider']}|{r['subject']}"
                    elif tbl == "fit_reports":
                        k = r["id"]
                    else:
                        k = r["uid"]
                    remote_rows[tbl][k] = r
    else:
        for uid in remote.all_user_uids():
            bundle = remote.user_bundle(uid)
            if not bundle:
                continue
            u = bundle.get("user")
            if u:
                remote_rows["users"][u["uid"]] = u
            for ident in bundle.get("identities", []):
                remote_rows["identities"][f"{ident['provider']}|{ident['subject']}"] = ident
            for unlink in bundle.get("identity_unlinks", []):
                remote_rows["identity_unlinks"][f"{unlink['provider']}|{unlink['subject']}"] = unlink
            for prof in bundle.get("profiles", []):
                remote_rows["profiles"][prof["uid"]] = prof
            for sj in bundle.get("saved_jobs", []):
                remote_rows["saved_jobs"][sj["uid"]] = sj
            for uj in bundle.get("user_jobs", []):
                remote_rows["user_jobs"][uj["uid"]] = uj
            for fr in bundle.get("fit_reports", []):
                remote_rows["fit_reports"][fr["id"]] = fr
    return remote_rows


def verify(local_conn: sqlite3.Connection, remote: Remote, box: Fernet) -> dict[str, Any]:
    """Check row counts and decrypted snapshot content hashes between local and remote per table.

    Returns an empty dict if everything matches, or a dict describing discrepancies per table.
    """
    local_keys = _get_local_keys(local_conn)
    remote_rows = _get_remote_rows(remote)

    local_hashes: dict[str, dict[str, str]] = {t: {} for t in TABLE_ORDER}
    remote_hashes: dict[str, dict[str, str]] = {t: {} for t in TABLE_ORDER}

    for tbl in TABLE_ORDER:
        for k in local_keys[tbl]:
            snap = snapshot(local_conn, tbl, k, box)
            if snap is not None:
                local_hashes[tbl][k] = _row_hash(_normalize_row(snap, box, tbl=tbl))

        for k, r in remote_rows[tbl].items():
            remote_hashes[tbl][k] = _row_hash(_normalize_row(r, box, tbl=tbl))

    discrepancies: dict[str, Any] = {}
    for tbl in TABLE_ORDER:
        l_keys = set(local_hashes[tbl].keys())
        r_keys = set(remote_hashes[tbl].keys())

        local_count = len(l_keys)
        remote_count = len(r_keys)

        missing_remote = sorted(l_keys - r_keys)
        missing_local = sorted(r_keys - l_keys)
        hash_mismatches = sorted(
            k for k in (l_keys & r_keys) if local_hashes[tbl][k] != remote_hashes[tbl][k]
        )

        if missing_remote or missing_local or hash_mismatches or local_count != remote_count:
            discrepancies[tbl] = {
                "local_count": local_count,
                "remote_count": remote_count,
                "missing_remote": missing_remote,
                "missing_local": missing_local,
                "hash_mismatches": hash_mismatches,
            }

    return discrepancies
