"""Collector state for scheduled runs without a machine (GitHub Actions).

The collector needs the previous run's jobs to dedupe postings, close the ones a board dropped, expire stale feed
postings and keep job ids stable (the served catalog and every user's saved job are keyed by id). With no disk that
outlives a run, each run starts from the last run's state and leaves a new one. The state is a jobs-only SQLite
database plus the vector store; it holds no user rows and no full-text index (search is served from the catalog,
DR-032), so it is a fraction of the server's database.

    python -m joblens.ops.ingest_state slim SRC DST   # jobs-only copy of a full database (one-off, from the server)
    python -m joblens.ops.ingest_state strip DB       # drop the full-text index and its triggers (idempotent)
    python -m joblens.ops.ingest_state stats DB       # row counts and size, JSON

`strip` runs after every `migrate`, so a fresh state and a carried one look the same. A future migration that writes
`jobs_fts` would fail here: drop the statement for the state, or rebuild the index first.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from joblens.db import connect, migrate
from joblens.ingest.freshness import visible_where

FTS_DROP = (
    "DROP TRIGGER IF EXISTS jobs_ai",
    "DROP TRIGGER IF EXISTS jobs_ad",
    "DROP TRIGGER IF EXISTS jobs_au",
    "DROP TABLE IF EXISTS jobs_fts",
)

# (table, filter on the source rows), copied in this order (parents first)
COPY: tuple[tuple[str, str], ...] = (
    ("sources", ""),
    ("companies", ""),
    ("jobs", "WHERE owner_user_id IS NULL"),
    ("job_sources", "WHERE job_id IN (SELECT id FROM s.jobs WHERE owner_user_id IS NULL)"),
    ("source_runs", "WHERE started_at >= datetime('now', '-30 days')"),
    ("request_budget", ""),
)

USER_TABLES_MUST_BE_EMPTY = (
    "users",
    "identities",
    "sessions",
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
)


def strip(conn: sqlite3.Connection) -> None:
    for stmt in FTS_DROP:
        conn.execute(stmt)
    conn.commit()


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])


def _cols(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def slim(src: Path, dst: Path) -> dict[str, int]:
    if dst.exists():
        raise SystemExit(f"{dst} exists; pick a new path")
    conn = connect(dst)
    migrate(conn)
    strip(conn)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA journal_mode=OFF")  # a fresh file: no rollback journal doubling the disk it needs
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA foreign_keys=OFF")
    base = {t: _count(conn, t) for t in USER_TABLES_MUST_BE_EMPTY}  # what migrate itself seeds
    conn.execute("ATTACH DATABASE ? AS s", (f"file:{src}?mode=ro",))
    out: dict[str, int] = {}
    for table, where in COPY:
        have = set(_cols(conn, "s", table))
        cols = [c for c in _cols(conn, "main", table) if c in have]
        if not cols:
            continue
        names = ", ".join(f'"{c}"' for c in cols)
        exprs, params = names, ()
        if table == "jobs" and "description_text" in cols:
            # only visible jobs are served (and hashed into the catalog); the rest are kept for dedupe and closing,
            # which never read the description, so it stays behind: most of the server DB's bytes
            vis, params = visible_where()
            exprs = ", ".join(
                f"CASE WHEN {vis} THEN description_text END" if c == "description_text" else f'"{c}"'
                for c in cols
            )
        if table == "source_runs" and "started_at" not in have:
            where = ""
        cur = conn.execute(
            f'INSERT INTO main."{table}" ({names}) SELECT {exprs} FROM s."{table}" {where}', params
        )
        out[table] = cur.rowcount
        conn.commit()
    conn.execute("DETACH DATABASE s")
    for t in USER_TABLES_MUST_BE_EMPTY:
        if _count(conn, t) != base[t]:
            raise SystemExit(f"state gained rows of {t}; refusing")
    conn.execute(
        "PRAGMA journal_mode=DELETE"
    )  # one self-contained file to pack (inserted fresh: no VACUUM needed)
    conn.close()
    return out


def stats(path: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = lambda s: conn.execute(s).fetchone()  # noqa: E731
    jobs, max_id = q("SELECT count(*), max(id) FROM jobs")
    return {
        "bytes": path.stat().st_size,
        "jobs": jobs,
        "max_id": max_id,
        "open": q("SELECT count(*) FROM jobs WHERE closed_at IS NULL")[0],
        "job_sources": q("SELECT count(*) FROM job_sources")[0],
        "fts": bool(q("SELECT count(*) FROM sqlite_master WHERE name = 'jobs_fts'")[0]),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m joblens.ops.ingest_state")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("slim")
    a.add_argument("src", type=Path)
    a.add_argument("dst", type=Path)
    b = sub.add_parser("strip")
    b.add_argument("db", type=Path)
    c = sub.add_parser("stats")
    c.add_argument("db", type=Path)
    args = p.parse_args(argv)
    if args.cmd == "slim":
        print(json.dumps(slim(args.src, args.dst)))
    elif args.cmd == "strip":
        conn = connect(args.db)
        strip(conn)
        conn.close()
    else:
        print(json.dumps(stats(args.db)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
