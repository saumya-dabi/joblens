"""Copy the user layer from the server's SQLite database into the Turso user database (cutover, DR-033).

    python -m joblens.ops.userdata export SRC.db OUT.db     # on the server: user tables + the jobs they point at
    python -m joblens.ops.userdata counts DB                # per-table row counts, JSON (a file or the Turso URL)
    python -m joblens.ops.userdata import IN.db --replace   # into JOBLENS_DB_PATH (the Turso URL), after clearing it

`export` needs only the standard library (it runs on the server against the live file, read-only). It keeps people's
rows (accounts, sign-ins, sessions, profiles, saved and tracked jobs, fit reports, usage), the private jobs and the
public jobs those rows reference, with their sources. Caches (match, LLM, fan-out) and the retired Supabase mirror's
bookkeeping are left behind. `import --replace` clears every table of the target first (the preview's test rows),
then inserts in foreign-key order and checks the counts. Nothing here prints a row.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

# copied whole, parents first
USER_TABLES = (
    "users",
    "sessions",
    "identities",
    "identity_unlinks",
    "oauth_grants",
    "alert_inboxes",
    "profiles",
    "pairing_tokens",
    "rerank_jobs",
    "ai_usage",
    "analytics_deletions",
)
# rows that point at jobs, copied after the jobs
JOB_REFS = ("saved_jobs", "user_jobs", "fit_reports")
JOB_SELECT = (
    "SELECT id FROM s.jobs WHERE owner_user_id IS NOT NULL OR owner_session_id IS NOT NULL"
    " UNION SELECT job_id FROM s.saved_jobs UNION SELECT job_id FROM s.user_jobs UNION SELECT job_id FROM s.fit_reports"
)
ORDER = ("sources", "companies", *USER_TABLES, "jobs", "job_sources", *JOB_REFS)


def _cols(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def export(src: Path, out: Path) -> dict[str, int]:
    if out.exists():
        raise SystemExit(f"{out} exists")
    conn = sqlite3.connect(out)
    conn.execute("ATTACH DATABASE ? AS s", (f"file:{src}?mode=ro",))
    have = {r[0] for r in conn.execute("SELECT name FROM s.sqlite_master WHERE type = 'table'")}
    conn.execute(f"CREATE TEMP TABLE keep_jobs AS {JOB_SELECT}")
    where = {
        "jobs": "WHERE id IN (SELECT id FROM keep_jobs)",
        "job_sources": "WHERE job_id IN (SELECT id FROM keep_jobs)",
        "companies": "WHERE id IN (SELECT company_id FROM s.jobs WHERE id IN (SELECT id FROM keep_jobs))",
    }
    counts: dict[str, int] = {}
    for t in ORDER:
        if t not in have:
            continue
        conn.execute(f'CREATE TABLE "{t}" AS SELECT * FROM s."{t}" {where.get(t, "")}')
        counts[t] = conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
    counts["max_public_job_id"] = conn.execute(
        "SELECT max(id) FROM s.jobs WHERE owner_user_id IS NULL"
    ).fetchone()[0]
    conn.commit()
    conn.execute("DETACH DATABASE s")
    conn.close()
    return counts


def counts(target: str) -> dict[str, int]:
    from joblens.db import connect

    conn = connect(target)
    out = {}
    for t in ORDER:
        try:
            out[t] = conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
        except sqlite3.Error:
            out[t] = -1
    return out


def import_(src: Path, target: str, replace: bool) -> dict[str, int]:
    from joblens.db import connect

    inp = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dst = connect(target)
    dst.execute("PRAGMA foreign_keys=OFF")
    tables = [
        r[0]
        for r in dst.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            " AND name NOT LIKE '%fts%' AND name NOT LIKE 'libsql_%' AND name != 'schema_migrations'"
        )
    ]
    if replace:
        # Children before parents: a remote libSQL connection does not keep `foreign_keys=OFF` between statements, so
        # retry whatever a foreign key still holds until a pass empties nothing more.
        left = list(tables)
        while left:
            held = []
            for t in left:
                try:
                    dst.execute(f'DELETE FROM "{t}"')
                except sqlite3.IntegrityError:
                    held.append(t)
            if len(held) == len(left):
                raise SystemExit(f"cannot clear {held}: foreign keys from outside the user layer")
            left = held
        if "jobs_fts" in {r[0] for r in dst.execute("SELECT name FROM sqlite_master")}:
            dst.execute("INSERT INTO jobs_fts(jobs_fts) VALUES ('delete-all')")
    elif dst.execute("SELECT count(*) FROM users").fetchone()[0]:
        raise SystemExit("target already has users; pass --replace to clear it first")
    have = {r[0] for r in inp.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    done: dict[str, int] = {}
    for t in ORDER:
        if t not in have or t not in tables:
            continue
        dcols = set(_cols(dst, "main", t))
        cols = [c for c in _cols(inp, "main", t) if c in dcols]
        names = ", ".join(f'"{c}"' for c in cols)
        rows = inp.execute(f'SELECT {names} FROM "{t}"').fetchall()
        marks = ", ".join("?" * len(cols))
        for r in rows:
            dst.execute(f'INSERT OR REPLACE INTO "{t}" ({names}) VALUES ({marks})', tuple(r))
        done[t] = len(rows)
    dst.execute("PRAGMA foreign_keys=ON")
    bad = dst.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise SystemExit(f"{len(bad)} foreign-key violations after import")
    return done


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m joblens.ops.userdata")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("src", type=Path)
    e.add_argument("out", type=Path)
    c = sub.add_parser("counts")
    c.add_argument("db")
    i = sub.add_parser("import")
    i.add_argument("src", type=Path)
    i.add_argument("--replace", action="store_true")
    args = p.parse_args(argv)
    if args.cmd == "export":
        print(json.dumps(export(args.src, args.out)))
    elif args.cmd == "counts":
        print(json.dumps(counts(args.db)))
    else:
        from joblens.config import get_settings

        print(json.dumps(import_(args.src, str(get_settings().db_path), args.replace)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
