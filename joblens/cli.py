"""`joblens` command line: migrate, serve, sources."""

from __future__ import annotations

import argparse
import sys

from joblens.config import get_settings
from joblens.db import connect, current_version, migrate


def cmd_migrate(_: argparse.Namespace) -> int:
    settings = get_settings()
    conn = connect(settings.db_path)
    applied = migrate(conn)
    print(f"db={settings.db_path} applied={applied} version={current_version(conn)}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "joblens.main:app",
        host=args.host or settings.host,
        port=args.port or settings.port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        log_config=None,
    )
    return 0


def cmd_sources(_: argparse.Namespace) -> int:
    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    rows = conn.execute(
        "SELECT s.id, s.kind, s.enabled, s.last_success_at, s.last_error,"
        " (SELECT COUNT(DISTINCT js.job_id) FROM job_sources js JOIN jobs j ON j.id = js.job_id"
        "   WHERE js.source_id = s.id AND j.closed_at IS NULL) AS open_jobs"
        " FROM sources s ORDER BY s.id"
    ).fetchall()
    print(f"{'source':<20}{'kind':<12}{'on':<4}{'open_jobs':>10}  last_success          last_error")
    for r in rows:
        print(
            f"{r['id']:<20}{r['kind']:<12}{r['enabled']:<4}{r['open_jobs']:>10}  "
            f"{(r['last_success_at'] or '-'):<22}{(r['last_error'] or '')[:60]}"
        )
    if not rows:
        print("(no sources registered yet)")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    import json

    from joblens.ingest.base import all_source_ids
    from joblens.ingest.run import run_source

    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    ids = all_source_ids() if args.source == "all" else [args.source]
    for sid in ids:
        out = run_source(conn, sid, targets=args.target or None, limit=args.limit, workers=args.workers)
        print(json.dumps(out))
    return 0


def cmd_fanout(args: argparse.Namespace) -> int:
    import json

    from joblens.ingest.fanout import DEFAULT_SOURCES, fanout

    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    sources = tuple(args.source) if args.source else DEFAULT_SOURCES
    print(json.dumps(fanout(conn, [(args.query, args.location)], sources=sources)))
    return 0


GROUPS = {
    # Feeds that only expose recent postings: poll often.
    "feeds": ["himalayas", "themuse", "arbeitnow", "jobicy", "remoteok", "adzuna", "jooble", "usajobs"],
    # Company ATS boards: full snapshots, so closures are detected.
    "ats": ["greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters"],
    "workday": ["workday"],
}


def cmd_ingest_group(args: argparse.Namespace) -> int:
    """Run every source of a group in parallel threads (different hosts), one SQLite connection per thread."""
    import json
    from concurrent.futures import ThreadPoolExecutor

    from joblens.ingest.run import run_source

    settings = get_settings()
    migrate(connect(settings.db_path))

    def one(sid: str) -> dict:
        conn = connect(settings.db_path)
        try:
            return run_source(conn, sid, limit=args.limit, workers=args.workers)
        except Exception as exc:  # one broken source must not stop the group
            return {"source": sid, "error": repr(exc)}
        finally:
            conn.close()

    with ThreadPoolExecutor(len(GROUPS[args.group])) as ex:
        for out in ex.map(one, GROUPS[args.group]):
            print(json.dumps(out), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="joblens")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(func=cmd_migrate)
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(func=cmd_serve)
    sub.add_parser("sources", help="source health table").set_defaults(func=cmd_sources)
    ing = sub.add_parser("ingest", help="run one connector (or 'all')")
    ing.add_argument("source")
    ing.add_argument("--target", action="append", help="board slug(s); default: the seed list")
    ing.add_argument("--limit", type=int, help="first N targets only")
    ing.add_argument("--workers", type=int, default=4)
    ing.set_defaults(func=cmd_ingest)
    fan = sub.add_parser("fanout", help="on-demand search fan-out for one query/location (cached 6 h)")
    fan.add_argument("query")
    fan.add_argument("location")
    fan.add_argument("--source", action="append")
    fan.set_defaults(func=cmd_fanout)
    grp = sub.add_parser("ingest-group", help="run a source group in parallel: " + ", ".join(GROUPS))
    grp.add_argument("group", choices=sorted(GROUPS))
    grp.add_argument("--limit", type=int)
    grp.add_argument("--workers", type=int, default=4)
    grp.set_defaults(func=cmd_ingest_group)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
