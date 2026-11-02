"""Push local sync_outbox batches to Supabase Remote (Plan A Task A7).

Applies coalesced operations in one remote transaction: users before children for upserts,
and deletes executed cleanly (delete_user cascades on remote). Deletes processed outbox
IDs only after the remote transaction commits.
"""

from __future__ import annotations

import logging
import sqlite3

from cryptography.fernet import Fernet

from joblens.supa.remote import Remote
from joblens.supa.serialize import snapshot

log = logging.getLogger("joblens.supa.push")

TABLE_ORDER = (
    "users",
    "identities",
    "identity_unlinks",
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
)


def push_once(
    local_conn: sqlite3.Connection,
    remote: Remote,
    box: Fernet,
    batch: int = 200,
) -> dict[str, int]:
    """Process up to `batch` outbox rows. Returns {"pushed", "deleted", "pending"}."""
    cur = local_conn.cursor()
    cur.execute(
        "SELECT id, tbl, key, op FROM sync_outbox ORDER BY id ASC LIMIT ?;",
        (batch,),
    )
    rows = cur.fetchall()
    if not rows:
        cur.execute("SELECT count(*) FROM sync_outbox;")
        return {"pushed": 0, "deleted": 0, "pending": cur.fetchone()[0]}

    processed_ids = [r[0] for r in rows]

    # Coalesce by (tbl, key) keeping the LAST operation seen in this batch
    coalesced: dict[tuple[str, str], str] = {}
    for _, tbl, key, op in rows:
        coalesced[(tbl, key)] = op

    # Sort operations: users first for upsert, child tables first for delete (unless user delete)
    ops: list[tuple[str, str, str]] = []
    for tbl in TABLE_ORDER:
        for (t, key), op in list(coalesced.items()):
            if t == tbl:
                ops.append((t, key, op))

    pushed_count = 0
    deleted_count = 0

    with remote.transaction():
        # First handle user deletes if any (they cascade on remote)
        for tbl, key, op in ops:
            if tbl == "users" and op == "delete":
                remote.delete_user(key)
                deleted_count += 1

        # Now handle non-user deletes
        for tbl, key, op in ops:
            if tbl != "users" and op == "delete":
                if tbl in ("identities", "identity_unlinks"):
                    if "|" in key:
                        prov, subj = key.split("|", 1)
                        remote.delete(tbl, {"provider": prov, "subject": subj})
                        deleted_count += 1
                else:
                    key_col = "id" if tbl == "fit_reports" else "uid"
                    remote.delete(tbl, {key_col: key})
                    deleted_count += 1

        # Now handle upserts in table order (users first, then children)
        for tbl, key, op in ops:
            if op == "upsert":
                row = snapshot(local_conn, tbl, key, box)
                if row is None:
                    # Row was deleted locally before push: delete on remote
                    if tbl == "users":
                        remote.delete_user(key)
                        deleted_count += 1
                    elif tbl in ("identities", "identity_unlinks"):
                        if "|" in key:
                            prov, subj = key.split("|", 1)
                            remote.delete(tbl, {"provider": prov, "subject": subj})
                            deleted_count += 1
                    else:
                        key_col = "id" if tbl == "fit_reports" else "uid"
                        remote.delete(tbl, {key_col: key})
                        deleted_count += 1
                else:
                    if tbl == "identities":
                        prov, subj = row["provider"], row["subject"]
                        existing_bundle = remote.user_bundle_by_identity(prov, subj)
                        if existing_bundle and existing_bundle.get("user", {}).get("uid") != row.get(
                            "user_uid"
                        ):
                            log.warning(
                                "identity_conflict",
                                extra={
                                    "provider": prov,
                                    "remote_user_uid": existing_bundle.get("user", {}).get("uid"),
                                    "local_user_uid": row.get("user_uid"),
                                },
                            )
                            continue
                    remote.upsert(tbl, row)
                    pushed_count += 1

    # Remote committed successfully: remove the processed IDs from outbox
    placeholders = ",".join("?" for _ in processed_ids)
    cur.execute(f"DELETE FROM sync_outbox WHERE id IN ({placeholders});", processed_ids)
    local_conn.commit()

    cur.execute("SELECT count(*) FROM sync_outbox;")
    pending = cur.fetchone()[0]
    return {"pushed": pushed_count, "deleted": deleted_count, "pending": pending}
