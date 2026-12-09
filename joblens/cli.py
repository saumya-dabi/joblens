"""`joblens` command line: migrate, serve, sources, stats, ingest, ingest-group, ingest-errors, fanout, expire, ops.

Every command except `serve` logs JSON lines to stderr (joblens.logging.setup_cli_logging, level from
JOBLENS_LOG_LEVEL), so stdout stays the command's own output and journald gets both."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import TYPE_CHECKING

from joblens.config import Settings, get_settings
from joblens.db import connect, current_version, migrate, pending_migrations

if TYPE_CHECKING:
    from joblens.supa.canary import KeyMismatch

log = logging.getLogger("joblens.cli")


def cmd_migrate(args: argparse.Namespace) -> int:
    settings = get_settings()
    if args.dry_run:  # the deploy (scripts/deploy.sh, B5) backs the DB up first when this lists anything
        import json

        version, pending = pending_migrations(settings.db_path)
        print(json.dumps({"db": str(settings.db_path), "version": version, "pending": pending}))
        return 0
    conn = connect(settings.db_path)
    applied = migrate(conn)
    print(f"db={settings.db_path} applied={applied} version={current_version(conn)}")
    return 0


def _load_supa_env(settings: Settings) -> dict[str, str]:
    from pathlib import Path

    from joblens.supa import config as supa_config

    env_creds = supa_config.settings_env(settings)
    env_file = Path.home() / ".hermes" / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text("utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k_clean = k.strip()
                    if k_clean in supa_config.ENV_NAMES and k_clean not in env_creds:
                        env_creds[k_clean] = v.strip().strip('"').strip("'")
        except OSError:
            pass
    return env_creds


def cmd_supa_migrate(_: argparse.Namespace) -> int:
    import secrets
    from pathlib import Path

    import psycopg

    from joblens.supa import config as supa_config
    from joblens.supa import migrate as supa_migrate
    from joblens.supa.remote import RemoteError

    settings = get_settings()
    env_creds = _load_supa_env(settings)

    admin_dsn = supa_config.admin_dsn(env_creds)
    if not admin_dsn:
        sys.stderr.write("error: SUPABASE_DB_URL or SUPABASE_DB_PASSWORD missing\n")
        return 1

    sync_pw = env_creds.get("SUPABASE_SYNC_PASSWORD")
    if not sync_pw:
        sync_pw = secrets.token_urlsafe(32)
        env_file = Path.home() / ".hermes" / ".env"
        if env_file.exists():
            lines = env_file.read_text("utf-8").splitlines()
            lines = [line for line in lines if not line.startswith("SUPABASE_SYNC_PASSWORD=")]
            lines.append(f"SUPABASE_SYNC_PASSWORD={sync_pw}")
            env_file.write_text("\n".join(lines) + "\n", "utf-8")
            env_file.chmod(0o600)
            print("added SUPABASE_SYNC_PASSWORD to ~/.hermes/.env")

    # Every failure is reported by exception class name only (audit SA-18): never the DSN or a libpq message.
    try:
        with supa_migrate.connect_admin(admin_dsn) as conn:
            try:
                applied = supa_migrate.apply(conn)
                supa_migrate.ensure_sync_role(conn, password=sync_pw)
            except psycopg.Error as e:
                raise RemoteError(f"migrate failed: {type(e).__name__}") from None
    except RemoteError as e:
        sys.stderr.write(f"error: supa migrate: {e}\n")
        return 1
    print(f"supa migrate: applied {len(applied)} migrations; joblens_sync role configured")
    return _migrate_key_canary(settings, admin_dsn)


def _migrate_key_canary(settings: Settings, admin_dsn: str) -> int:
    """Write the key canary when absent, or check it (AF3, audit SA-3). The only writer of the canary (AF3 fix round 1):
    it needs the key, and an absent canary is written only when the sealed rows already in Supabase open with it.
    Exit 2 without the key or on a mismatch (nothing written)."""
    from joblens.supa import crypto
    from joblens.supa.canary import KeyMismatch, seal_canary
    from joblens.supa.pg import PgRemote
    from joblens.supa.remote import RemoteError

    box = crypto.box(settings)
    if box is None:
        sys.stderr.write(
            "error: supa migrate: key canary not written: JOBLENS_SECRET_KEY missing or too short. Set the production"
            " key and rerun joblens supa migrate (sync refuses to start until the canary exists).\n"
        )
        return 2
    remote = PgRemote(admin_dsn)
    try:
        state = seal_canary(remote, box)
    except KeyMismatch as exc:  # the message names no key material
        sys.stderr.write(
            f"error: supa migrate: key canary not written: {exc} (wrong or rotated key). Use the key that sealed"
            " the Supabase data (compare fingerprints, never print the key); see docs/supabase.md, Resetting the"
            " key canary.\n"
        )
        return 2
    except RemoteError as e:
        sys.stderr.write(f"error: supa migrate: key canary: {e}\n")
        return 1
    finally:
        close = getattr(remote, "close", None)
        if callable(close):
            close()
    print(f"supa migrate: key canary {state}")
    return 0


# The one message for a key canary mismatch (no key material, ever).
_KEY_MISMATCH = (
    "error: JOBLENS_SECRET_KEY does not match the Supabase key canary (wrong or rotated key); refusing, nothing was"
    " written. Use the key that sealed the Supabase data (compare fingerprints, never print the key).\n"
)


def _restored_before(exc: KeyMismatch) -> str:
    """The refusal for a KeyMismatch: "nothing was written" only when no bundle was restored before it."""
    done, total = exc.restored_bundles, exc.total_bundles
    if not done:
        return _KEY_MISMATCH
    return (
        "error: a sealed column did not open with JOBLENS_SECRET_KEY (mixed or rotated key); refusing the rest:"
        f" restored {done} of {total} bundles before it (each bundle is atomic), none after. Use the key that sealed"
        " the Supabase data (compare fingerprints, never print the key).\n"
    )


def _check_canary(remote, box, *, require: bool) -> str | None:
    """The canary state ("ok" | "absent"), or None after printing the refusal (the caller exits 2). Never writes it:
    only `joblens supa migrate` does (AF3 fix round 1). `require` (push-once): an absent canary is a refusal too."""
    from joblens.supa.canary import NO_CANARY, KeyMismatch, check_key

    try:
        state = check_key(remote, box)
    except KeyMismatch:
        sys.stderr.write(_KEY_MISMATCH)
        return None
    if require and state == "absent":
        sys.stderr.write(f"error: refusing: {NO_CANARY}\n")
        return None
    return state


def cmd_supa_run(args: argparse.Namespace) -> int:
    import signal
    import threading
    from collections.abc import Callable
    from typing import Any

    from joblens.supa import config as supa_config
    from joblens.supa import worker

    settings = get_settings()
    env_creds = _load_supa_env(settings)
    dsn = supa_config.sync_dsn(env_creds)

    remote_factory: Callable[[], Any] | None = None
    if dsn:
        from joblens.supa.pg import PgRemote

        def make_remote() -> PgRemote:
            return PgRemote(dsn)

        remote_factory = make_remote

    stop = threading.Event()

    def handle_signal(_sig: int, _frame: Any) -> None:
        stop.set()

    old_sigint = signal.signal(signal.SIGINT, handle_signal)
    old_sigterm = signal.signal(signal.SIGTERM, handle_signal)
    try:
        return worker.run(settings, stop, remote_factory=remote_factory, batch=args.batch)
    finally:
        signal.signal(signal.SIGINT, old_sigint)
        signal.signal(signal.SIGTERM, old_sigterm)


def cmd_supa_push_once(args: argparse.Namespace) -> int:
    import json

    from joblens.supa import config as supa_config
    from joblens.supa import crypto
    from joblens.supa.push import push_once

    settings = get_settings()
    box = crypto.box(settings)
    if not box:
        sys.stderr.write("error: JOBLENS_SECRET_KEY missing or too short\n")
        return 2

    env_creds = _load_supa_env(settings)
    dsn = supa_config.sync_dsn(env_creds)
    if not dsn:
        sys.stderr.write("error: Supabase sync DSN missing\n")
        return 2

    from joblens.supa.pg import PgRemote

    remote = PgRemote(dsn)
    conn = connect(settings.db_path)
    try:
        if _check_canary(remote, box, require=True) is None:  # a wrong key never pushes (audit SA-3)
            return 2
        res = push_once(conn, remote, box, batch=args.batch)
        print(json.dumps(res))
        return 0
    finally:
        conn.close()
        remote.close()


def cmd_supa_backfill(args: argparse.Namespace) -> int:
    import json

    from joblens.supa.verify import (
        WORKER_ACTIVE_WINDOW_S,
        backfill,
        reset_and_backfill,
        worker_recently_active,
    )

    settings = get_settings()
    conn = connect(settings.db_path)
    try:
        if getattr(args, "reset", False):
            # --reset must not race a running worker (audit SA-15): refuse while it reported in the last 2 minutes.
            key = worker_recently_active(conn)
            if key is not None:
                sys.stderr.write(
                    f"error: the joblens-supa worker reported {key} less than {int(WORKER_ACTIVE_WINDOW_S)} s ago;"
                    " stop it first (systemctl stop joblens-supa) and retry\n"
                )
                return 2
            print(json.dumps(reset_and_backfill(conn)))
            return 0
        n = backfill(conn)
        print(json.dumps({"enqueued": n}))
        return 0
    finally:
        conn.close()


def cmd_supa_requeue_dead(_: argparse.Namespace) -> int:
    import json

    from joblens.supa.verify import requeue_dead

    conn = connect(get_settings().db_path)
    try:
        print(json.dumps({"requeued": requeue_dead(conn)}))
        return 0
    finally:
        conn.close()


def cmd_supa_verify(_: argparse.Namespace) -> int:
    import json

    from joblens.supa import config as supa_config
    from joblens.supa import crypto
    from joblens.supa.verify import verify_report

    settings = get_settings()
    box = crypto.box(settings)
    if not box:
        sys.stderr.write("error: JOBLENS_SECRET_KEY missing or too short\n")
        return 2

    env_creds = _load_supa_env(settings)
    dsn = supa_config.sync_dsn(env_creds)
    if not dsn:
        sys.stderr.write("error: Supabase sync DSN missing\n")
        return 2

    from joblens.supa.pg import PgRemote

    remote = PgRemote(dsn)
    conn = connect(settings.db_path)
    migrate(conn)  # a fresh scratch DB (runbook step 6 drill) has no tables yet; a no-op on an up-to-date DB
    try:
        canary_state = _check_canary(remote, box, require=False)
        if canary_state is None:
            return 2
        report = verify_report(conn, remote, box)  # per-table local/remote counts, ok or not (audit SA-13)
        report["key_canary"] = canary_state
        print(json.dumps(report))
        return 0 if report["status"] == "ok" else 1
    finally:
        conn.close()
        remote.close()


def cmd_supa_restore(args: argparse.Namespace) -> int:
    """`restore --all [--include-orphans] | --uid UID | --email ADDRESS` (operator path: merges into existing users).

    Refuses with exit 2 when the key canary or any sealed column does not open (AF3, audit SA-3): the bundle being
    imported writes nothing; with several bundles (--all, --email) the message says how many were restored before."""
    import json

    from joblens.supa import config as supa_config
    from joblens.supa import crypto
    from joblens.supa.canary import KeyMismatch
    from joblens.supa.restore import import_bundle, restore_all

    settings = get_settings()
    box = crypto.box(settings)
    if not box:
        sys.stderr.write("error: JOBLENS_SECRET_KEY missing or too short\n")
        return 2

    env_creds = _load_supa_env(settings)
    dsn = supa_config.sync_dsn(env_creds)
    if not dsn:
        sys.stderr.write("error: Supabase sync DSN missing\n")
        return 2

    from joblens.supa.pg import PgRemote

    remote = PgRemote(dsn)
    conn = connect(settings.db_path)
    # restore into a fresh scratch DB (runbook step 6 drill, disaster recovery) needs the schema first
    migrate(conn)
    try:
        if _check_canary(remote, box, require=False) is None:
            return 2
        if args.all:
            res = restore_all(conn, remote, box, include_orphans=args.include_orphans)
            print(json.dumps(res))
            return 0
        if args.email:
            uids = remote.user_uids_by_email(args.email)
            if not uids:
                sys.stderr.write("error: no remote user has that email\n")
                return 1
        else:
            uids = [args.uid]
        restored = []
        for uid in uids:
            bundle = remote.user_bundle(uid)
            if not bundle:
                sys.stderr.write(f"error: user {uid} not found on remote\n")
                return 1
            try:
                restored.append({"uid": uid, "restored_records": import_bundle(conn, bundle, box)})
            except KeyMismatch as exc:
                exc.restored_bundles, exc.total_bundles = len(restored), len(uids)
                raise
        if args.email:
            print(json.dumps({"uids": uids, "restored": restored}))
        else:
            print(json.dumps(restored[0]))
        return 0
    except KeyMismatch as exc:
        sys.stderr.write(_restored_before(exc))
        return 2
    finally:
        conn.close()
        if hasattr(remote, "close"):
            remote.close()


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
    from joblens.ingest.store import configure_writer

    settings = get_settings()
    conn = configure_writer(connect(settings.db_path))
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
    deadline = _deadline(args)
    for sid in ids:
        out = run_source(
            conn, sid, targets=args.target or None, limit=args.limit, workers=args.workers, deadline=deadline
        )
        print(json.dumps(out), flush=True)
    return 0


def _deadline(args: argparse.Namespace) -> float | None:
    import time

    return time.monotonic() + args.max_minutes * 60 if getattr(args, "max_minutes", None) else None


def cmd_ingest_errors(args: argparse.Namespace) -> int:
    """Read-only triage of failed targets: counts by source and HTTP status / exception, 404 boards near the
    dead list, and the dead lists' sizes."""
    import json

    from joblens.ingest.run import triage_errors
    from joblens.ingest.stats import connect_ro

    settings = get_settings()
    print(json.dumps(triage_errors(connect_ro(settings.db_path), since=args.since), indent=1))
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
    from joblens.ingest.store import configure_writer

    settings = get_settings()
    migrate(configure_writer(connect(settings.db_path)))
    sources = GROUPS[args.group]
    if args.only:
        unknown = sorted(set(args.only) - set(sources))
        if unknown:
            print(f"not in group {args.group}: {', '.join(unknown)}", file=sys.stderr)
            return 2
        sources = [s for s in sources if s in args.only]
    deadline = _deadline(args)

    def one(sid: str) -> dict:
        conn = connect(settings.db_path)
        try:
            return run_source(conn, sid, limit=args.limit, workers=args.workers, deadline=deadline)
        except Exception as exc:  # one broken source must not stop the group
            log.exception("source failed", extra={"source": sid})
            return {"source": sid, "error": repr(exc)}
        finally:
            conn.close()

    with ThreadPoolExecutor(len(sources)) as ex:
        for out in ex.map(one, sources):
            print(json.dumps(out), flush=True)
    if (
        args.group == "feeds" and not args.only
    ):  # feed postings expire when unseen for 21 days (ingest.expire)
        from joblens.ingest.expire import expire_stale

        conn = configure_writer(connect(settings.db_path))
        try:
            print(json.dumps({"expire": expire_stale(conn)}), flush=True)
        finally:
            conn.close()
    return 0


def cmd_purge(_: argparse.Namespace) -> int:
    """Delete guest data older than 24 h (DR-008), then send the queued PostHog deletions (spec 5.1). Run hourly
    from a timer. The CLI never sends analytics events; the deletions need only JOBLENS_POSTHOG_DELETE_KEY."""
    import json

    from joblens.analytics import deletions
    from joblens.profile.retention import purge_expired

    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    purged = purge_expired(conn)
    print(json.dumps({"purged": purged, "analytics_deletions": deletions.process(conn, settings)}))
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    """Send the due email digests (DR-047). Does nothing unless JOBLENS_DIGEST_ENABLED=1. --dry-run counts what would
    be sent and records nothing. Needs RESEND_API_KEY and JOBLENS_DIGEST_FROM to send."""
    import json

    from joblens import digest

    if not digest.enabled():
        print(json.dumps({"digest": "off"}))
        return 0
    settings = get_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    key = os.environ.get("RESEND_API_KEY", "")
    sender = None if args.dry_run else digest.resend_sender(key)
    if sender is not None and not (key and os.environ.get("JOBLENS_DIGEST_FROM")):
        print(json.dumps({"digest": "missing RESEND_API_KEY or JOBLENS_DIGEST_FROM"}))
        return 2
    counts = digest.run(
        conn,
        sender=sender,
        from_addr=os.environ.get("JOBLENS_DIGEST_FROM", ""),
        base_url=settings.public_base_url,
    )
    print(json.dumps({"digest": counts, "dry_run": bool(args.dry_run)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="joblens")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mig = sub.add_parser("migrate", help="apply database migrations")
    mig.add_argument(
        "--dry-run", action="store_true", help="print pending migration versions as JSON, apply nothing"
    )
    mig.set_defaults(func=cmd_migrate)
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
    ing.add_argument("--max-minutes", type=float, help="stop starting new targets after this many minutes")
    ing.set_defaults(func=cmd_ingest)
    ierr = sub.add_parser(
        "ingest-errors", help="failed targets by source and HTTP status/exception (read-only)"
    )
    ierr.add_argument("--since", help="only runs started at or after this ISO time")
    ierr.set_defaults(func=cmd_ingest_errors)
    fan = sub.add_parser("fanout", help="on-demand search fan-out for one query/location (cached 6 h)")
    fan.add_argument("query")
    fan.add_argument("location")
    fan.add_argument("--source", action="append")
    fan.set_defaults(func=cmd_fanout)
    grp = sub.add_parser("ingest-group", help="run a source group in parallel: " + ", ".join(GROUPS))
    grp.add_argument("group", choices=sorted(GROUPS))
    grp.add_argument("--limit", type=int, help="first N targets per source")
    grp.add_argument("--workers", type=int, default=4)
    grp.add_argument("--only", action="append", help="run only this source of the group (repeatable)")
    grp.add_argument(
        "--max-minutes", type=float, help="stop starting new targets after this many minutes (unit: 225)"
    )
    grp.set_defaults(func=cmd_ingest_group)
    sub.add_parser("purge", help="delete guest sessions/profiles older than 24 h").set_defaults(
        func=cmd_purge
    )
    dig = sub.add_parser(
        "digest", help="send the due email digests (DR-047; off unless JOBLENS_DIGEST_ENABLED=1)"
    )
    dig.add_argument(
        "--dry-run", action="store_true", help="count what would be sent; send and record nothing"
    )
    dig.set_defaults(func=cmd_digest)
    supa = sub.add_parser("supa", help="Supabase durable sync commands")
    supa_sub = supa.add_subparsers(dest="supa_cmd", required=True)
    supa_mig = supa_sub.add_parser("migrate", help="apply Supabase migrations and configure sync role")
    supa_mig.set_defaults(func=cmd_supa_migrate)
    supa_run = supa_sub.add_parser("run", help="run the background sync worker")
    supa_run.add_argument("--batch", type=int, default=200, help="maximum outbox rows per batch")
    supa_run.set_defaults(func=cmd_supa_run)
    supa_push = supa_sub.add_parser("push-once", help="push pending outbox rows once")
    supa_push.add_argument("--batch", type=int, default=200, help="maximum outbox rows per batch")
    supa_push.set_defaults(func=cmd_supa_push_once)
    supa_backfill = supa_sub.add_parser("backfill", help="enqueue all signed-in rows into sync_outbox")
    supa_backfill.add_argument(
        "--reset",
        action="store_true",
        help="first empty sync_outbox (nothing else), in the same transaction; refused while the worker is running",
    )
    supa_backfill.set_defaults(func=cmd_supa_backfill)
    supa_sub.add_parser(
        "requeue-dead", help="move dead-lettered sync rows (sync_dead, deletes included) back to sync_outbox"
    ).set_defaults(func=cmd_supa_requeue_dead)
    supa_verify = supa_sub.add_parser(
        "verify", help="verify row counts and decrypted hashes between SQLite and Supabase"
    )
    supa_verify.set_defaults(func=cmd_supa_verify)
    supa_restore = supa_sub.add_parser("restore", help="restore user data from Supabase")
    supa_restore_grp = supa_restore.add_mutually_exclusive_group(required=True)
    supa_restore_grp.add_argument("--all", action="store_true", help="restore all users from Supabase")
    supa_restore_grp.add_argument("--uid", help="restore specific user by UID")
    supa_restore_grp.add_argument(
        "--email", help="restore the user(s) with this email (case-insensitive); prints the uids found"
    )
    supa_restore.add_argument(
        "--include-orphans",
        action="store_true",
        help="with --all: also restore users that have no sign-in identity (reported and skipped by default)",
    )
    supa_restore.set_defaults(func=cmd_supa_restore)
    ops_p = sub.add_parser("ops", help="operator commands (Plan B cutover)")
    ops_sub = ops_p.add_subparsers(dest="ops_cmd", required=True)
    from joblens.ops import point_vercel

    point_vercel.add_parser(ops_sub)
    from joblens.ops import s3backup  # stdlib + botocore (imported lazily, only for a real upload)

    s3backup.add_parser(ops_sub)
    from joblens.alerts import poller  # `joblens alerts poll-inbox` (botocore imported lazily)

    poller.add_parser(sub)
    from joblens.match.embed import add_embed_parser  # P4: `joblens embed` (fastembed is imported lazily)

    add_embed_parser(sub)
    from joblens.catalog.sync import add_parser as add_catalog_parser  # DR-032 (psycopg imported lazily)

    add_catalog_parser(sub)
    # P2 cleanup: `joblens resplit` and `joblens retain`; the feeds group run now ends with retain (after expire).
    from joblens.ingest import resplit, retention

    resplit.add_parser(sub)
    retention.add_parser(sub, after_group=grp)
    args = parser.parse_args(argv)
    if args.cmd != "serve":  # the API configures its own (stdout) logging
        from joblens.logging import setup_cli_logging

        settings = get_settings()
        setup_cli_logging(settings.log_level, settings.log_json)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
