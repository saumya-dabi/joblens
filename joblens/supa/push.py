"""Push local sync_outbox batches to Supabase Remote (Plan A Task A7; audit SA-6).

A batch is coalesced by (table, key) to its last op and applied in one remote transaction: user deletes first (they
cascade remotely), then child deletes, then upserts in TABLE_ORDER (users before children). Each upsert re-reads the
current local row (`serialize.snapshot`), so a row deleted locally since it was queued becomes a remote delete.

Identity moves (audit SA-9): an identity key whose batch holds a delete and then an upsert (unlinked from U, linked to
V) keeps BOTH ops, the delete first, so the remote X -> U row is gone before the identity-conflict check looks at it.
A real conflict (the remote binds X to another user and nothing deletes it) is skipped on the remote as before and
recorded durably in `sync_conflicts` (local uid, remote uid, key; /healthz `supa.conflicts`), not only logged.

Robustness (audit SA-6):
- A child row whose user is not upserted earlier in the same remote transaction first upserts its parent `users`
  row from the local snapshot, so a child op queued ahead of its user's op (or with no user op at all) lands.
- When the batch transaction fails, a heartbeat first probes the remote. If that fails it is an outage: nothing is
  counted and the batch error is re-raised (the worker backs off and the rows wait). Otherwise every op is retried in
  a transaction of its own. Ops that commit leave the outbox. An op that fails with a row error gets one attempt
  counted (sync_attempts); at DEAD_AFTER attempts its outbox rows move to `sync_dead` (last_error = exception class
  name only). The first connection-type failure (`is_connection_error`) stops the retries: it counts against no row,
  and it is raised after the committed ops are recorded.
- The worker backs off after any pass with a failed op (review AF2 Important 2), so DEAD_AFTER attempts take
  5 + 10 + 20 + 40 s at least, not 5 loops of 3 s. `joblens supa requeue-dead` (verify.requeue_dead) moves dead rows,
  deletes included, back to the outbox once the cause is fixed.

Upserts are grouped per table (`Remote.upsert_many`: one executemany in PgRemote, audit SA-21); the per-op fallback
above isolates a failing row.

The outbox rows of an op are deleted only after its remote transaction committed.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from cryptography.fernet import Fernet

from joblens.db import transaction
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
CHILD_TABLES = TABLE_ORDER[1:]

# Consecutive failed attempts (remote reachable) after which an op's outbox rows move to sync_dead. Fixed on purpose,
# independent of any setting (brief AF2 item 4).
DEAD_AFTER = 5


@dataclass
class _Op:
    tbl: str
    key: str
    op: str
    ids: list[int] = field(default_factory=list)


@dataclass
class _Counts:
    pushed: int = 0
    deleted: int = 0
    conflicts: list[tuple[str, str, str | None, str | None]] = field(default_factory=list)


def _coalesce(rows: Sequence[Any]) -> list[_Op]:
    """Coalesce outbox rows by (tbl, key) to the LAST op, ordered by TABLE_ORDER (unknown tables last).

    Exception (audit SA-9): an `identities` key with a delete before its last op (an upsert) becomes two ops, the
    delete (carrying the outbox ids up to the last delete) and then the upsert, so a moved identity is first removed
    remotely and then re-bound. Deletes run before upserts in `_apply`, and per-op retries keep this order."""
    by_key: dict[tuple[str, str], list[_Op]] = {}
    for row_id, tbl, key, op in rows:
        segs = by_key.setdefault((tbl, key), [])
        if not segs:
            segs.append(_Op(tbl, key, op))
        elif tbl == "identities" and op == "upsert" and segs[-1].op == "delete":
            segs.append(_Op(tbl, key, op))  # delete then upsert: keep both, delete first
        elif tbl == "identities" and op == "delete" and len(segs) == 2:
            segs[0].ids.extend(segs.pop().ids)  # delete, upsert, delete: one delete again
        entry = segs[-1]
        entry.op = op
        entry.ids.append(int(row_id))
    rank = {t: i for i, t in enumerate(TABLE_ORDER)}
    ops = [o for segs in by_key.values() for o in segs]
    return sorted(ops, key=lambda o: rank.get(o.tbl, len(TABLE_ORDER)))


def _remote_delete(remote: Remote, tbl: str, key: str) -> bool:
    if tbl == "users":
        remote.delete_user(key)
        return True
    if tbl in ("identities", "identity_unlinks"):
        if "|" not in key:
            return False
        prov, subj = key.split("|", 1)
        remote.delete(tbl, {"provider": prov, "subject": subj})
        return True
    if tbl not in CHILD_TABLES:
        raise ValueError(f"unknown sync outbox table: {tbl}")
    remote.delete(tbl, {("id" if tbl == "fit_reports" else "uid"): key})
    return True


def _identity_conflict(remote: Remote, row: dict[str, Any]) -> str | None:
    """The remote user uid when the remote binds this identity to a different user, else None."""
    prov, subj = row["provider"], row["subject"]
    existing = remote.user_bundle_by_identity(prov, subj)
    remote_uid = (existing or {}).get("user", {}).get("uid")
    if existing and remote_uid != row.get("user_uid"):
        log.warning(
            "identity_conflict",
            extra={"provider": prov, "remote_user_uid": remote_uid, "local_user_uid": row.get("user_uid")},
        )
        return str(remote_uid) if remote_uid is not None else ""
    return None


def _apply(local_conn: sqlite3.Connection, remote: Remote, box: Fernet, ops: Sequence[_Op]) -> _Counts:
    """Apply `ops` (already in TABLE_ORDER) inside the caller's remote transaction."""
    counts = _Counts()
    for o in ops:  # user deletes first: they cascade on the remote
        if o.tbl == "users" and o.op == "delete":
            remote.delete_user(o.key)
            counts.deleted += 1
    for o in ops:
        if o.tbl != "users" and o.op == "delete" and _remote_delete(remote, o.tbl, o.key):
            counts.deleted += 1

    # Upserts are grouped per table (audit SA-21): one `upsert_many` per table instead of a round trip per row.
    parents: set[str] = set()  # user uids upserted in this remote transaction
    tables = list(dict.fromkeys(o.tbl for o in ops if o.op == "upsert"))  # TABLE_ORDER (ops are sorted)
    for tbl in tables:
        rows: list[dict[str, Any]] = []
        parent_rows: list[dict[str, Any]] = []
        for o in ops:
            if o.tbl != tbl or o.op != "upsert":
                continue
            row = snapshot(local_conn, o.tbl, o.key, box)
            if (
                row is None
            ):  # deleted locally (or no longer signed-in) since it was queued: delete on the remote
                if _remote_delete(remote, o.tbl, o.key):
                    counts.deleted += 1
                continue
            if o.tbl == "identities":
                remote_uid = _identity_conflict(remote, row)
                if remote_uid is not None:
                    counts.conflicts.append((o.tbl, o.key, row.get("user_uid"), remote_uid or None))
                    continue
            if o.tbl in CHILD_TABLES:
                parent_uid = row.get("user_uid")
                if parent_uid and parent_uid not in parents:
                    parent = snapshot(local_conn, "users", parent_uid, box)
                    if parent is not None:
                        parent_rows.append(parent)
                        parents.add(parent_uid)
            elif o.tbl == "users":
                parents.add(o.key)
            rows.append(row)
        _upsert_rows(remote, "users", parent_rows)  # parents before their children
        _upsert_rows(remote, tbl, rows)
        counts.pushed += len(rows)
    return counts


def _upsert_rows(remote: Remote, table: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    many = getattr(remote, "upsert_many", None)
    if callable(many):
        many(table, rows)
    else:  # a Remote without grouped upserts
        for row in rows:
            remote.upsert(table, row)


# Exception class names (as RemoteError carries them, "<what>: <Class>") that mean the connection, not the row,
# failed. QueryCanceled (statement timeout) is deliberately absent: a row too slow to write is a row problem.
_CONNECTION_CLASSES = frozenset(
    {
        "OperationalError",
        "InterfaceError",
        "AdminShutdown",
        "CrashShutdown",
        "CannotConnectNow",
        "ConnectionTimeout",
    }
)


def is_connection_error(exc: BaseException) -> bool:
    """True when `exc` says the link to the remote failed (connect, dropped connection), not the row itself.

    A connection-type failure never counts as a row attempt (review AF2 Important 1)."""
    if isinstance(exc, OSError):  # ConnectionError, TimeoutError, socket errors
        return True
    msg = str(exc)
    if msg.startswith("connect failed"):
        return True
    return msg.rsplit(": ", 1)[-1].strip() in _CONNECTION_CLASSES


def _apply_alone(
    local_conn: sqlite3.Connection,
    remote: Remote,
    box: Fernet,
    o: _Op,
    total: _Counts,
    done_ids: list[int],
) -> Exception | None:
    """Apply one op in a remote transaction of its own; on commit add to `total`/`done_ids`, else return the error."""
    try:
        with remote.transaction():
            counts = _apply(local_conn, remote, box, [o])
    except Exception as exc:
        return exc
    total.pushed += counts.pushed
    total.deleted += counts.deleted
    total.conflicts.extend(counts.conflicts)
    done_ids.extend(o.ids)
    return None


def _reachable(remote: Remote) -> bool:
    try:
        remote.heartbeat()
    except Exception:
        return False
    return True


def _record(
    local_conn: sqlite3.Connection,
    done_ids: list[int],
    failed: list[tuple[_Op, str]],
    conflicts: Sequence[tuple[str, str, str | None, str | None]] = (),
) -> int:
    """Delete committed outbox rows, record identity conflicts, count an attempt for each failed op, dead-letter ops
    at DEAD_AFTER.

    Returns the number of outbox rows moved to sync_dead."""
    dead = 0
    with transaction(local_conn):
        for tbl, key, local_uid, remote_uid in conflicts:
            local_conn.execute(
                "INSERT INTO sync_conflicts (tbl, key, local_user_uid, remote_user_uid) VALUES (?, ?, ?, ?);",
                (tbl, key, local_uid, remote_uid),
            )
        if done_ids:
            marks = ",".join("?" for _ in done_ids)
            local_conn.execute(f"DELETE FROM sync_outbox WHERE id IN ({marks});", done_ids)
        for o, err in failed:
            marks = ",".join("?" for _ in o.ids)
            for oid in o.ids:
                local_conn.execute(
                    "INSERT INTO sync_attempts (outbox_id, attempts, last_error) VALUES (?, 1, ?)"
                    " ON CONFLICT(outbox_id) DO UPDATE SET attempts = attempts + 1, last_error = excluded.last_error;",
                    (oid, err),
                )
            attempts = int(
                local_conn.execute(
                    f"SELECT COALESCE(MAX(attempts), 0) FROM sync_attempts WHERE outbox_id IN ({marks});",
                    o.ids,
                ).fetchone()[0]
            )
            log.warning("sync op failed", extra={"tbl": o.tbl, "attempts": attempts, "error": err})
            if attempts >= DEAD_AFTER:
                cur = local_conn.execute(
                    "INSERT OR REPLACE INTO sync_dead (id, tbl, key, op, queued_at, attempts, last_error)"
                    f" SELECT id, tbl, key, op, queued_at, ?, ? FROM sync_outbox WHERE id IN ({marks});",
                    (attempts, err, *o.ids),
                )
                dead += cur.rowcount
                local_conn.execute(f"DELETE FROM sync_outbox WHERE id IN ({marks});", o.ids)
                log.error("sync op dead-lettered", extra={"tbl": o.tbl, "attempts": attempts, "error": err})
    return dead


def _pending(local_conn: sqlite3.Connection) -> int:
    return int(local_conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0])


def push_once(
    local_conn: sqlite3.Connection,
    remote: Remote,
    box: Fernet,
    batch: int = 200,
) -> dict[str, int]:
    """Process up to `batch` outbox rows.

    Returns {"pushed", "deleted", "pending", "committed", "failed", "dead"}: rows upserted / deleted remotely, outbox
    rows left, outbox rows removed after a remote commit, ops that failed this call, outbox rows dead-lettered this
    call. `committed > 0` means a real remote round trip succeeded. Raises when the remote is unreachable."""
    rows = local_conn.execute(
        "SELECT id, tbl, key, op FROM sync_outbox ORDER BY id ASC LIMIT ?;", (batch,)
    ).fetchall()
    if not rows:
        return {
            "pushed": 0,
            "deleted": 0,
            "pending": _pending(local_conn),
            "committed": 0,
            "failed": 0,
            "dead": 0,
        }

    ops = _coalesce(rows)
    total = _Counts()
    done_ids: list[int] = []
    failed: list[tuple[_Op, str]] = []
    batch_error: Exception | None = None
    outage: Exception | None = None
    try:
        with remote.transaction():
            total = _apply(local_conn, remote, box, ops)
        done_ids = [i for o in ops for i in o.ids]
    except Exception as exc:
        batch_error = exc

    if batch_error is not None:
        # One probe BEFORE any per-op retry: during an outage each retry would wait out a connect timeout (10 s in
        # PgRemote), so a 200-op batch would take ~33 min to give up (review AF2 Important 1).
        if not _reachable(remote):
            raise batch_error  # an outage, not bad rows: count nothing, keep the outbox
        failed_identity_deletes: set[str] = set()
        for o in ops:  # isolate the bad op(s): one remote transaction per op
            if o.tbl == "identities" and o.op == "upsert" and o.key in failed_identity_deletes:
                # Its delete (an identity move, SA-9) failed just above: applying the upsert now would see the old
                # binding and record a false conflict, and the move would be lost. Not attempted, not counted: both
                # stay queued and go again together (review AF3 Minor 1).
                continue
            exc = batch_error if len(ops) == 1 else _apply_alone(local_conn, remote, box, o, total, done_ids)
            if exc is None:
                continue
            if is_connection_error(exc):  # the link dropped: stop here, never count it against a row
                outage = exc
                break
            failed.append((o, type(exc).__name__))
            if o.tbl == "identities" and o.op == "delete":
                failed_identity_deletes.add(o.key)

    dead = _record(local_conn, done_ids, failed, total.conflicts)
    if outage is not None:
        raise outage  # committed ops are already off the outbox; the worker backs off and the rest wait
    return {
        "pushed": total.pushed,
        "deleted": total.deleted,
        "pending": _pending(local_conn),
        "committed": len(done_ids),
        "failed": len(failed),
        "dead": dead,
    }
