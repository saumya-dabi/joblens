"""`joblens` command line: migrate, serve, sources, stats, ingest, ingest-group, fanout, expire."""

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


def cmd_sources(args: argparse.Namespace) -> int:
    """Health table for every registered connector (read-only, so it is safe while ingest timers run)."""
    import json

    from joblens.ingest.base import REGISTRY, all_source_ids
    from joblens.ingest.stats import connect_ro, format_health, source_health

    settings = get_settings()
    if not settings.db_path.exists():
        migrate(connect(settings.db_path))
    rows = source_health(connect_ro(settings.db_path))
    known = {r["id"] for r in rows}
    for sid in all_source_ids():  # list connectors that have never run, too
        if sid not in known:
            cls = REGISTRY[sid]
            rows.append(
                {
                    "id": sid,
                    "kind": cls.kind,
                    "enabled": 1,
                    "live": False,
                    "open_jobs": 0,
                    "runs_ok_24h": 0,
                    "runs_err_24h": 0,
                    "requests_24h": 0,
                    "budget_used": 0,
                    "daily_cap": cls.daily_cap,
                    "last_success_at": None,
                    "last_error": "never run",
                    "paused_until": None,
                }
            )
    print(json.dumps(rows, indent=1) if args.json else format_health(rows))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    """P2 acceptance metrics as JSON plus a readable table (read-only)."""
    import json

    from joblens.ingest.stats import compute_stats, connect_ro, format_stats

    settings = get_settings()
    if not settings.db_path.exists():
        migrate(connect(settings.db_path))
    stats = compute_stats(connect_ro(settings.db_path))
    print(json.dumps(stats, indent=None if args.table else 1))
    if not args.json:
        print()
        print(format_stats(stats))
    return 0


def cmd_expire(args: argparse.Namespace) -> int:
    import json

    from joblens.ingest.expire import expire_stale

    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    print(json.dumps(expire_stale(conn, days=args.days, dry_run=args.dry_run)))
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
    if args.group == "feeds":  # search/feed postings expire when unseen for 21 days (joblens.ingest.expire)
        from joblens.ingest.expire import expire_stale

        conn = connect(settings.db_path)
        try:
            print(json.dumps({"expire": expire_stale(conn)}), flush=True)
        finally:
            conn.close()
    return 0


def cmd_purge(_: argparse.Namespace) -> int:
    """Delete guest data older than 24 h (DR-008). Run hourly from a timer."""
    import json

    from joblens.profile.retention import purge_expired

    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    print(json.dumps({"purged": purge_expired(conn)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="joblens")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(func=cmd_migrate)
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(func=cmd_serve)
    src = sub.add_parser("sources", help="source health table")
    src.add_argument("--json", action="store_true")
    src.set_defaults(func=cmd_sources)
    st = sub.add_parser("stats", help="P2 acceptance metrics (JSON + table)")
    st.add_argument("--json", action="store_true", help="JSON only")
    st.add_argument("--table", action="store_true", help="compact one-line JSON before the table")
    st.set_defaults(func=cmd_stats)
    exp = sub.add_parser("expire", help="close search/feed jobs not seen for N days")
    exp.add_argument("--days", type=float, default=21)
    exp.add_argument("--dry-run", action="store_true")
    exp.set_defaults(func=cmd_expire)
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
    sub.add_parser("purge", help="delete guest sessions/profiles older than 24 h").set_defaults(
        func=cmd_purge
    )
    from joblens.match.embed import add_embed_parser  # P4: `joblens embed` (fastembed is imported lazily)

    add_embed_parser(sub)
    # P2 cleanup: `joblens resplit` and `joblens retain`; the feeds group run now ends with retain (after expire).
    from joblens.ingest import resplit, retention

    resplit.add_parser(sub)
    retention.add_parser(sub, after_group=grp)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
