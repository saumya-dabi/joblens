"""Alerts inbox, the S3 poller: `joblens alerts poll-inbox [--max N] [--dry-run]`, run every minute on EC2 by
joblens-alertsinbox.timer (spec 6.2, 6.4).

SES stores each mail for `<local_part>@<JOBLENS_ALERTS_DOMAIN>` as one raw MIME object under
s3://<JOBLENS_INBOUND_BUCKET>/incoming/. One run (`poll_once`):
  1. lists the prefix (list_objects_v2, following ContinuationToken) up to `max_objects` keys, skipping folder markers,
     and works through them oldest first (LastModified);
  2. an object whose listed Size is over 2 MB is deleted unread (rejected "too_large", no get);
  3. otherwise reads it (at most 2 MB + 1 bytes), takes its recipients (`recipients_from`: SES's own Received `for`,
     after its `by inbound-smtp...`, inside SES's block when there is one, else the To-like headers) and hands it to inbound.process_message, which
     never raises and adds the jobs / records a confirmation / rejects it / says "retry";
  4. deletes the object after processing, whether it was used or rejected (a crash between 3 and 4 processes the
     message again next run, which adds nothing twice).
A get/read that fails, or a message process_message returns as "retry" (the database's trouble, e.g. "database is
locked": sqlite3.DatabaseError except IntegrityError, never the message's), leaves the object for the next run; one older than 6 hours (LastModified) that fails
again is deleted and counted as `errors_dropped`. Message-caused rejections (bad_message, too_large, not_an_alert, ...)
are deleted. Failures are kept in memory per run only: no table, and the bucket's 1-day lifecycle is the backstop for
anything a stuck poller never reaches. A failed delete is counted as an error and the object is processed again next
run.

The summary dict has counts only (listed, processed, jobs, confirmations, rejected_by_reason, errors, errors_dropped):
never an S3 key, an address or anything of the mail. Logs and the CLI's JSON line carry the exception type only, never
its text or the key; the JSON line's `ok` is false when the run failed or left any object behind (errors > 0).

S3 client: botocore with the default credential chain (EC2 instance role `joblens-ec2-role`, which may read and delete
under incoming/ only), region ap-south-1. Nothing here creates AWS resources.
"""

from __future__ import annotations

import argparse
import email.parser
import email.policy
import email.utils
import logging
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.alerts import inbound
from joblens.config import Settings

log = logging.getLogger("joblens.alerts.poller")

DEFAULT_PREFIX = "incoming/"
DEFAULT_REGION = "ap-south-1"
DEFAULT_MAX = 200
MAX_BYTES = inbound.MAX_BYTES
DROP_FAILING_AFTER = timedelta(hours=6)
LIST_PAGE = 1000  # S3's own maximum per list_objects_v2 call

# SES's receiving endpoint stamps `Received: from <client> by inbound-smtp.<region>.amazonaws.com ... for <rcpt>;`
# (inbound.SES_RECEIVED_BY); only the one inside SES's block (inbound.ses_block) counts.
_FOR = re.compile(r"\bfor\s+<?([^\s<>;,]+@[^\s<>;,]+?)>?\s*(?:;|$)", re.I)
_RECIPIENT_HEADERS = ("X-Forwarded-To", "Delivered-To", "To", "Cc")


# -- recipients -----------------------------------------------------------------------------------------------------


def _unfold(value: object) -> str:
    return " ".join(str(value).split())


def recipients_from(raw: bytes, domain: str) -> list[str]:
    """The addresses on `domain` this SES object was delivered to, lowercased, de-duplicated.

    When SES's own Received header (`by inbound-smtp.<region>.amazonaws.com ... for <addr>`, inside SES's block: the
    headers above the topmost X-SES-RECEIPT, see inbound.ses_block) names a recipient, that is the envelope recipient
    and the ONLY candidate (the message's own To/Cc/... are the sender's to write and must never steer which inbox is
    tried); it is read only AFTER SES's `by inbound-smtp...` (the `from <helo>` before it is the client's text), and
    a block with a bare CR or LF (inbound.raw_block_clean) is no block. Only when it is absent: X-Forwarded-To,
    Delivered-To, To and Cc, in that order. Only an exact (case-insensitive) domain match counts: no subdomains, no
    suffix tricks. Never raises; junk gives []."""
    domain = (domain or "").strip().strip(".").lower()
    if not domain or not raw:
        return []
    try:
        msg = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(raw)
    except Exception:  # noqa: BLE001 - unreadable headers name no recipient
        return []
    candidates: list[str] = []
    try:
        items = [(str(k), str(v)) for k, v in msg.raw_items()]
        # a bare CR / LF in SES's block (the client's HELO) could forge its Received: no block (inbound.ses_block)
        block = (inbound.ses_block(items) if inbound.raw_block_clean(raw) else None) or []
        ses_received = [
            _unfold(v)
            for k, v in block
            if k.lower() == "received" and inbound.SES_RECEIVED_BY.search(_unfold(v))
        ]
        m = None
        if ses_received:  # SES's own (the first in its block)
            # only after SES's `by inbound-smtp...` (the LAST such match: the `from <helo>` before it is the client's
            # text and may hold one of its own)
            bys = list(inbound.SES_RECEIVED_BY.finditer(ses_received[0]))
            m = _FOR.search(ses_received[0], bys[-1].end()) if bys else None
        if m:
            candidates.append(m.group(1))
        else:
            for name in _RECIPIENT_HEADERS:
                values = [_unfold(v) for v in (msg.get_all(name) or [])]
                candidates += [addr for _, addr in email.utils.getaddresses(values)]
    except Exception:  # noqa: BLE001 - a malformed header reads as absent
        pass
    out: list[str] = []
    for addr in candidates:
        addr = addr.strip().strip("<>").strip().lower()
        local, at, dom = addr.rpartition("@")
        if not at or not local or any(c.isspace() for c in addr) or dom != domain:
            continue
        if addr not in out:
            out.append(addr)
    return out


# -- S3 -------------------------------------------------------------------------------------------------------------


def make_client(region: str):
    """A botocore S3 client: default credential chain (the EC2 instance role through IMDSv2), short timeouts (the
    timer runs again in a minute)."""
    import botocore.session
    from botocore.config import Config

    session = botocore.session.get_session()
    cfg = Config(retries={"mode": "standard", "max_attempts": 3}, connect_timeout=10, read_timeout=30)
    return session.create_client("s3", region_name=region, config=cfg)


def _list(s3, bucket: str, prefix: str, max_objects: int) -> list[dict[str, Any]]:
    """Up to max_objects objects under prefix (folder markers skipped), following ContinuationToken."""
    out: list[dict[str, Any]] = []
    token: str | None = None
    while len(out) < max_objects:
        kw: dict[str, Any] = {
            "Bucket": bucket,
            "Prefix": prefix,
            "MaxKeys": min(LIST_PAGE, max_objects - len(out)),
        }
        if token:
            kw["ContinuationToken"] = token
        page = s3.list_objects_v2(**kw)
        for obj in page.get("Contents") or []:
            if str(obj.get("Key", "")).endswith("/"):
                continue
            out.append(obj)
            if len(out) >= max_objects:
                break
        token = page.get("NextContinuationToken")
        if not page.get("IsTruncated") or not token:
            break
    return out


def _utc(value: Any, default: datetime) -> datetime:
    if not isinstance(value, datetime):
        return default
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _read(s3, bucket: str, key: str) -> bytes:
    """The object's bytes, at most MAX_BYTES + 1 of them (enough for process_message to call it too_large)."""
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    try:
        return body.read(MAX_BYTES + 1)
    finally:
        close = getattr(body, "close", None)
        if close:
            close()


def _delete(s3, bucket: str, key: str) -> bool:
    try:
        s3.delete_object(Bucket=bucket, Key=key)
        return True
    except Exception as exc:  # noqa: BLE001 - the object stays; the next run processes it again
        log.warning("alerts_poll_delete_failed error=%s", type(exc).__name__)
        return False


# -- one run --------------------------------------------------------------------------------------------------------


def poll_once(
    conn: sqlite3.Connection | None,
    settings: Settings,
    s3,
    bucket: str,
    prefix: str = DEFAULT_PREFIX,
    max_objects: int = DEFAULT_MAX,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """One pass over the inbound prefix (module docstring). A listing failure raises; anything that goes wrong with
    one object is counted and never stops the run. `dry_run` lists only: nothing is read, processed or deleted (and
    `conn` may be None)."""
    now = _utc(now, datetime.now(UTC)) if now else datetime.now(UTC)
    summary: dict[str, Any] = {
        "listed": 0,
        "processed": 0,
        "jobs": 0,
        "confirmations": 0,
        "rejected_by_reason": {},
        "errors": 0,
        "errors_dropped": 0,
    }
    objects = _list(s3, bucket, prefix, max(0, int(max_objects)))
    summary["listed"] = len(objects)
    if dry_run or not objects:
        return summary
    assert conn is not None, "poll_once needs a database connection unless dry_run"
    objects.sort(key=lambda o: (_utc(o.get("LastModified"), now), str(o.get("Key", ""))))
    rejected: Counter[str] = Counter()

    for obj in objects:
        key = str(obj["Key"])
        modified = _utc(obj.get("LastModified"), now)
        if int(obj.get("Size") or 0) > MAX_BYTES:
            summary["processed"] += 1
            rejected["too_large"] += 1
            if not _delete(s3, bucket, key):
                summary["errors"] += 1
            continue
        try:
            raw = _read(s3, bucket, key)
        except Exception as exc:  # noqa: BLE001 - leave it for the next run (or drop it when it is old)
            old = now - modified > DROP_FAILING_AFTER
            log.warning("alerts_poll_read_failed error=%s dropped=%s", type(exc).__name__, old)
            if old and _delete(s3, bucket, key):
                summary["errors_dropped"] += 1
            else:
                summary["errors"] += 1
            continue
        out = inbound.process_message(conn, settings, raw, recipients_from(raw, settings.alerts_domain), now)
        del raw
        summary["processed"] += 1
        if out.status == "retry":
            # the database's trouble, not the message's (e.g. "database is locked"): keep it exactly like a failed
            # read, never delete real mail for it; dropped after 6 hours
            old = now - modified > DROP_FAILING_AFTER
            log.warning("alerts_poll_process_retry dropped=%s", old)
            if old and _delete(s3, bucket, key):
                summary["errors_dropped"] += 1
            else:
                summary["errors"] += 1
            continue
        if out.status == "jobs":
            summary["jobs"] += 1
        elif out.status == "confirmation":
            summary["confirmations"] += 1
        else:
            rejected[out.reason or "unknown"] += 1
        if not _delete(s3, bucket, key):
            summary["errors"] += 1

    summary["rejected_by_reason"] = dict(sorted(rejected.items()))
    return summary


# -- CLI ------------------------------------------------------------------------------------------------------------


def add_parser(sub) -> None:
    alerts = sub.add_parser("alerts", help="alerts inbox (forwarding address) commands")
    alerts_sub = alerts.add_subparsers(dest="alerts_cmd", required=True)
    p = alerts_sub.add_parser(
        "poll-inbox",
        help="process the forwarded alert mail SES stored in S3, then delete it (EC2 timer, every minute)",
    )
    p.add_argument(
        "--max", type=int, default=DEFAULT_MAX, help=f"at most N objects per run (default {DEFAULT_MAX})"
    )
    p.add_argument("--dry-run", action="store_true", help="list only: read, process and delete nothing")
    p.set_defaults(func=cmd_poll_inbox)


def cmd_poll_inbox(args: argparse.Namespace) -> int:
    import json

    from joblens import analytics
    from joblens.config import get_settings
    from joblens.db import available_migrations, connect, current_version, migrate
    from joblens.ingest.store import configure_writer
    from joblens.ops import emit

    settings = get_settings()
    if not settings.alerts_inbox:
        print(json.dumps({"skipped": "alerts_inbox off"}), flush=True)
        return 0
    started = time.monotonic()
    bucket = settings.inbound_bucket
    fields: dict[str, Any] = {"ok": False, "dry_run": bool(args.dry_run), "bucket": bucket}
    conn = None
    code = 1
    try:
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or DEFAULT_REGION
        s3 = make_client(region)
        if not args.dry_run:
            conn = configure_writer(connect(settings.db_path))
            if current_version(conn) < max((n for n, _, _ in available_migrations()), default=0):
                migrate(
                    conn
                )  # alert_inboxes must exist before a message is judged (else every one is an error)
            analytics.init(
                settings
            )  # inbound's alerts_forwarded / alerts_inbox_rejected; off without a token
        fields.update(poll_once(conn, settings, s3, bucket, DEFAULT_PREFIX, args.max, dry_run=args.dry_run))
        fields["ok"] = not fields.get(
            "errors"
        )  # an object this run had to leave behind is not ok (exit stays 0)
        code = 0
    except Exception as exc:  # noqa: BLE001 - one JSON line and exit 1; the timer runs again in a minute
        fields["error"] = type(
            exc
        ).__name__  # the type only: the text could carry a key, an address or a path
    finally:
        if conn is not None:
            analytics.shutdown()
            conn.close()
    fields["seconds"] = round(time.monotonic() - started, 1)
    emit("alertsinbox", "poll-inbox", **fields)
    return code
