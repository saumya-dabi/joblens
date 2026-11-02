#!/usr/bin/env python3
"""B11 rollback helper: copy signed-in users' data from an EC2 DB snapshot back into the Oracle DB.

After the cutover the Oracle DB is frozen (read-only, ingest/API off), so EC2 is authoritative for everything a
signed-in user did there. Supabase is off at cutover (ruling RB9), so `joblens supa restore` has nothing to restore;
this script is the copy-back. Run it with the EC2 API stopped (snapshot via sqlite3 `.backup`) and BEFORE Oracle's
read-only flag goes off (docs/cutover-runbook.md, Rollback).

What it does, in one transaction on the Oracle DB:
  1. Delete Oracle's signed-in rows (user_id > 0) that are gone on EC2 (delete-my-data, unlinks, removed saves...).
  2. Upsert EC2's signed-in rows, parents first: users, sessions, identities, identity_unlinks, oauth_grants,
     pairing_tokens, profiles, saved_jobs, user_jobs, fit_reports, sync_runs.
  3. Jobs those rows point at (and users' private jobs) are copied when Oracle lacks them, matched by fingerprint.
A foreign key whose target is missing on Oracle is set to NULL when nullable, else the row is skipped and reported.
Guest (session-only) data is not copied: it expires within 24 h anyway.

Guard (B11 fix round 2): Oracle must not have accepted user writes after the cutover, else step 1/2 would delete or
overwrite them (a user created on Oracle takes the same next id EC2 handed out). --cutover-at ISO (the moment Oracle
went read-only, logs/cutover-at) is required with --apply: any Oracle row of the user tables whose created/updated
timestamp (WRITE_COLS) is after it, and that is not the identical row from the EC2 snapshot (a re-run), makes --apply
refuse with exit 2 before any write. A dry run reports those rows (counts per table) and goes on. Visit bookkeeping a
read-only Oracle still writes on GETs (users.last_seen_at/prev_seen_at, sessions.expires_at) is not counted.

Default is a dry run (everything done, then rolled back). --apply commits. Exit 0 ok, 1 FK check failed, 2 refused
(schema mismatch, missing file, missing/bad --cutover-at, Oracle written after the cutover). Prints counts only,
never row contents.

Usage: copy_back_users.py --from EC2_SNAPSHOT.db --to /home/opc/projects/joblens/data/joblens.db
                          [--cutover-at 2026-11-04T08:00:00Z] [--apply]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

USER_TABLES = (
    "users",
    "sessions",
    "identities",
    "identity_unlinks",
    "oauth_grants",
    "pairing_tokens",
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
    "sync_runs",
)


# Columns that only a user's write sets (created/updated). Not last_seen_at/prev_seen_at/expires_at/last_used_at:
# a read-only Oracle still notes visits on GETs. identities has no timestamp: a new one comes with a new user/session.
WRITE_COLS = {
    "users": ("created_at",),
    "sessions": ("created_at",),
    "identity_unlinks": ("unlinked_at",),
    "oauth_grants": ("created_at", "updated_at"),
    "pairing_tokens": ("created_at", "revoked_at"),
    "profiles": ("created_at", "updated_at"),
    "saved_jobs": ("updated_at",),
    "user_jobs": ("added_at",),
    "fit_reports": ("created_at", "finished_at"),
    "sync_runs": ("started_at", "finished_at"),
}


def parse_cutover(value: str) -> str:
    """ISO 8601 with a timezone -> 'YYYY-MM-DDTHH:MM:SSZ' (UTC, the DB's format). ValueError otherwise."""
    dt = datetime.fromisoformat(value.strip())
    if dt.tzinfo is None:
        raise ValueError("no timezone")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def written_after(src: sqlite3.Connection, dst: sqlite3.Connection, cutover: str) -> dict[str, int]:
    """{table: n} of Oracle user rows created/updated after `cutover` that are not the EC2 snapshot's identical row."""
    out: dict[str, int] = {}
    for table, wcols in WRITE_COLS.items():
        have = {c for c, _nn, _p in _cols(dst, table)}
        wcols = tuple(c for c in wcols if c in have)
        if not wcols:
            continue
        pk = [c for c, _nn, p in sorted(_cols(dst, table), key=lambda x: x[2]) if p]
        after = " OR ".join(f"julianday({c}) > julianday(?)" for c in wcols)
        sel = ", ".join(pk + list(wcols))
        rows = dst.execute(
            f"SELECT {sel} FROM {table} WHERE {_owner_filter(table)} AND ({after})", (cutover,) * len(wcols)
        ).fetchall()
        where = " AND ".join(f"{c} = ?" for c in pk)
        n = 0
        for r in rows:
            twin = src.execute(f"SELECT {sel} FROM {table} WHERE {where}", tuple(r)[: len(pk)]).fetchone()
            if twin is None or tuple(twin) != tuple(r):
                n += 1
        if n:
            out[table] = n
    return out


def _cols(conn: sqlite3.Connection, table: str) -> list[tuple[str, bool, int]]:
    """[(name, notnull, pk_position)] of a table."""
    return [(r[1], bool(r[3]), r[5]) for r in conn.execute(f"PRAGMA table_info({table})")]


def _fks(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, str]]:
    """[(target_table, from_col, to_col)]."""
    return [(r[2], r[3], r[4] or "rowid") for r in conn.execute(f"PRAGMA foreign_key_list({table})")]


def _owner_filter(table: str) -> str:
    return "id > 0" if table == "users" else "user_id > 0"


def _schema(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]


class CopyBack:
    def __init__(self, src: sqlite3.Connection, dst: sqlite3.Connection):
        self.src, self.dst = src, dst
        self.job_map: dict[int, int | None] = {}
        self.company_map: dict[int, int | None] = {}
        self.stats: dict[str, dict[str, int]] = {}

    def _stat(self, table: str, key: str, n: int = 1) -> None:
        self.stats.setdefault(table, {}).setdefault(key, 0)
        self.stats[table][key] += n

    def _exists(self, table: str, col: str, value) -> bool:
        return (
            self.dst.execute(f"SELECT 1 FROM {table} WHERE {col} = ? LIMIT 1", (value,)).fetchone()
            is not None
        )

    def _insert(self, table: str, row: dict, pk: list[str]) -> None:
        cols = list(row)
        sets = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in pk) or None
        sql = f"INSERT INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        sql += (
            f" ON CONFLICT({', '.join(pk)}) DO UPDATE SET {sets}"
            if sets
            else f" ON CONFLICT({', '.join(pk)}) DO NOTHING"
        )
        self.dst.execute(sql, [row[c] for c in cols])

    def company(self, src_id: int | None) -> int | None:
        if src_id is None:
            return None
        if src_id in self.company_map:
            return self.company_map[src_id]
        r = self.src.execute("SELECT * FROM companies WHERE id = ?", (src_id,)).fetchone()
        out = None
        if r is not None:
            row = dict(r)
            same = self.dst.execute(
                "SELECT id FROM companies WHERE normalized_name = ?", (row["normalized_name"],)
            )
            hit = same.fetchone()
            if hit:
                out = hit[0]
            else:
                if self._exists("companies", "id", src_id):
                    row.pop("id")
                try:
                    out = self.dst.execute(
                        f"INSERT INTO companies({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        list(row.values()),
                    ).lastrowid
                    self._stat("companies", "inserted")
                except sqlite3.IntegrityError:
                    out = None
        self.company_map[src_id] = out
        return out

    def job(self, src_id: int | None) -> int | None:
        """Oracle's id for EC2 job `src_id`, copying the job when Oracle lacks it (matched by fingerprint)."""
        if src_id is None:
            return None
        if src_id in self.job_map:
            return self.job_map[src_id]
        r = self.src.execute("SELECT * FROM jobs WHERE id = ?", (src_id,)).fetchone()
        out = None
        if r is not None:
            row = dict(r)
            hit = self.dst.execute(
                "SELECT id FROM jobs WHERE fingerprint = ?", (row["fingerprint"],)
            ).fetchone()
            if hit:
                out = hit[0]
            else:
                if self._exists("jobs", "id", src_id):
                    row.pop("id")
                row["company_id"] = self.company(row.get("company_id"))
                if row.get("owner_session_id") and not self._exists(
                    "sessions", "id", row["owner_session_id"]
                ):
                    row["owner_session_id"] = None
                if row.get("owner_user_id") and not self._exists("users", "id", row["owner_user_id"]):
                    row["owner_user_id"] = None
                out = self.dst.execute(
                    f"INSERT INTO jobs({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                    list(row.values()),
                ).lastrowid
                self._stat("jobs", "inserted")
        self.job_map[src_id] = out
        return out

    def run(self) -> None:
        # 1. deletes (cascades take children along)
        for table in USER_TABLES:
            pk = [c for c, _nn, p in sorted(_cols(self.dst, table), key=lambda x: x[2]) if p]
            keep = {
                tuple(r)
                for r in self.src.execute(f"SELECT {', '.join(pk)} FROM {table} WHERE {_owner_filter(table)}")
            }
            for r in self.dst.execute(
                f"SELECT {', '.join(pk)} FROM {table} WHERE {_owner_filter(table)}"
            ).fetchall():
                if tuple(r) not in keep:
                    where = " AND ".join(f"{c} = ?" for c in pk)
                    self.dst.execute(f"DELETE FROM {table} WHERE {where}", tuple(r))
                    self._stat(table, "deleted")
        # 2. upserts parent -> child; users' private jobs once their owners (users, sessions) exist
        for table in USER_TABLES:
            if table == "identities":
                for (jid,) in self.src.execute("SELECT id FROM jobs WHERE owner_user_id > 0").fetchall():
                    self.job(jid)
            cols = _cols(self.src, table)
            pk = [c for c, _nn, p in sorted(cols, key=lambda x: x[2]) if p]
            notnull = {c for c, nn, _p in cols if nn}
            fks = _fks(self.src, table)
            for r in self.src.execute(f"SELECT * FROM {table} WHERE {_owner_filter(table)}").fetchall():
                row = dict(r)
                ok = True
                for target, col, to_col in fks:
                    if row.get(col) is None:
                        continue
                    if target == "jobs":
                        row[col] = self.job(row[col])
                    elif not self._exists(target, to_col, row[col]):
                        row[col] = None
                    if row[col] is None and col in notnull:
                        ok = False
                if not ok:
                    self._stat(table, "skipped")
                    continue
                try:
                    self._insert(table, row, pk)
                    self._stat(table, "upserted")
                except sqlite3.IntegrityError:
                    self._stat(table, "skipped")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="src", required=True, type=Path, help="EC2 DB snapshot (opened read-only)")
    ap.add_argument(
        "--to", dest="dst", required=True, type=Path, help="Oracle DB (written only with --apply)"
    )
    ap.add_argument("--apply", action="store_true", help="commit (default: dry run, rolled back)")
    ap.add_argument(
        "--cutover-at",
        help="ISO time Oracle went read-only (required with --apply); Oracle user rows written later refuse --apply",
    )
    a = ap.parse_args(argv)
    cutover = None
    if a.cutover_at is not None:
        try:
            cutover = parse_cutover(a.cutover_at)
        except ValueError:
            print("refused: --cutover-at is not an ISO 8601 time with a timezone; nothing changed")
            return 2
    elif a.apply:
        print("refused: --apply needs --cutover-at (logs/cutover-at, written at T-0); nothing changed")
        return 2
    for p in (a.src, a.dst):
        if not p.is_file():
            print(f"refused: {p} is not a file", file=sys.stderr)
            return 2
    src = sqlite3.connect(f"file:{a.src.resolve()}?mode=ro", uri=True)
    dst = sqlite3.connect(a.dst, timeout=60, isolation_level=None)
    src.row_factory = dst.row_factory = sqlite3.Row
    dst.execute("PRAGMA foreign_keys = ON")
    dst.execute("PRAGMA busy_timeout = 60000")
    s_ver, d_ver = _schema(src), _schema(dst)
    mismatch = [t for t in USER_TABLES + ("jobs", "companies") if _cols(src, t) != _cols(dst, t)]
    if s_ver != d_ver or mismatch:
        print(
            f"refused: schema differs (EC2 {s_ver}, Oracle {d_ver}; tables {mismatch or 'same'}); nothing changed"
        )
        return 2
    if cutover is not None:
        late = written_after(src, dst, cutover)
        if late:
            counts = " ".join(f"{k}={v}" for k, v in sorted(late.items()))
            if a.apply:
                print(
                    f"refused: Oracle has user rows written after the cutover ({cutover}): {counts}; "
                    "the copy-back would delete or overwrite them; nothing changed"
                )
                dst.close()
                src.close()
                return 2
            print(
                f"WARNING: Oracle user rows written after the cutover ({cutover}): {counts}; --apply will refuse"
            )
        else:
            print(f"oracle rows written after the cutover ({cutover}): none")
    cb = CopyBack(src, dst)
    dst.execute("BEGIN IMMEDIATE")
    try:
        cb.run()
        bad = dst.execute("PRAGMA foreign_key_check").fetchall()
        for table in sorted(cb.stats):
            print(table, " ".join(f"{k}={v}" for k, v in sorted(cb.stats[table].items())))
        if bad:
            print(f"foreign_key_check: {len(bad)} violations; rolled back, nothing changed")
            dst.execute("ROLLBACK")
            return 1
        if a.apply:
            dst.execute("COMMIT")
            print("applied: committed")
        else:
            dst.execute("ROLLBACK")
            print("dry run: rolled back, nothing changed (add --apply to commit)")
    except BaseException:
        if dst.in_transaction:
            dst.execute("ROLLBACK")
        raise
    finally:
        dst.close()
        src.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
