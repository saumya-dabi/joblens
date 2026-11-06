"""Alerts inbox, the processor: decide whether one inbound mail may add jobs to a user's feed (spec 6.1-6.3).

SES stores every mail for `<local_part>@<JOBLENS_ALERTS_DOMAIN>` as a raw MIME object in S3; the poller hands each one
to `process_message(conn, settings, raw, recipients, now)`, which never raises and returns an `Outcome`:

    status "jobs"          an authenticated job alert from the inbox's confirmed Gmail mailbox; jobs added
    status "confirmation"  Gmail's forwarding confirmation; code + encrypted link + asking mailbox stored as pending
    status "rejected"      dropped unread or unused, with `reason` (the poller deletes the object either way)

Checks, in order (the first that fails names the reason):
  1. too_large           the object is over 2 MB (decided on its length; nothing is parsed)
  2. unknown_recipient   no recipient on JOBLENS_ALERTS_DOMAIN names a live inbox (unknown, malformed or turned off)
  3. ses_verdict         SES's X-SES-Spam-Verdict or X-SES-Virus-Verdict is FAIL
  4. bad_message         not a mail: no single From address, or no text/plain or text/html part to read
  5. Gmail's confirmation (From forwarding-noreply@google.com with SES's DKIM pass for google.com):
       already_confirmed   the inbox already has a confirmed mailbox (a later confirmation never overwrites it)
       bad_confirmation    no `(#<digits>) Gmail Forwarding Confirmation - Receive Mail from <address>` subject
     else record_pending (a newer request replaces an older one) -> status "confirmation".
     A mail From forwarding-noreply@google.com without that DKIM pass is `not_an_alert`.
  6. not_confirmed       the inbox has no confirmed mailbox yet: no job mail at all before the first confirmation
  7. not_confirmed_mailbox  the forwarding stamp is missing or names another mailbox. Stamp = the envelope sender
                         SES records as the topmost Return-Path, `<user>+caf_=<...>@<domain>` -> `user@domain`, else the
                         first address of the topmost X-Forwarded-For. Compared with confirmed_from case-insensitively;
                         Gmail's dots are not normalised (`a.b@gmail.com` != `ab@gmail.com`).
  8. not_an_alert        SES's Authentication-Results has no DKIM pass for the From domain (or a parent of it), or
                         the From domain is not a known alert sender (parse.platform_for_host). SPF never counts.
  9. over_quota          the inbox already took inbox.DAILY_LIMIT messages today (UTC); one warning per inbox and day
 10. no_jobs             the parser found no job, or jobs of another platform than the signed sender's
Then one transaction: re-read the inbox (still live, same user, same confirmed mailbox; else unknown_recipient, so a
"Delete my data" or "Turn off" that lands mid-processing leaves nothing behind), add every job that has a company
(`via="email"`, platform, external_ref = the platform's job id), one finished sync_runs row (via "email") and the
inbox counters. `new` = links actually inserted, so the same message twice adds 0 the second time.
Anything unexpected -> rejected "error"; the log line carries the exception type and the inbox id, nothing else.

Privacy: the address, its local part, the mailboxes, the subject and the body are never logged, never in an exception
text and never in analytics. Logs carry the inbox id, status, reason, platform and counts. Analytics (when on):
`alerts_forwarded {platform, seen, added}` and `alerts_inbox_rejected {reason}` under the owner's `u_` id; nothing for
unknown_recipient (no user to count it for). An analytics failure never changes the outcome.
"""

from __future__ import annotations

import email
import email.policy
import html
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage

from joblens import analytics
from joblens.alerts import inbox as inbox_store
from joblens.alerts.parse import parse_alert_email, platform_for_host
from joblens.analytics import identity
from joblens.config import Settings
from joblens.db import transaction
from joblens.userjobs.store import Owner, add_user_job_in_tx, record_sync_run_in_tx

log = logging.getLogger("joblens.alerts.inbound")

MAX_BYTES = 2 * 1024 * 1024
SES_AUTHSERV_ID = "amazonses.com"
CONFIRM_SENDER = "forwarding-noreply@google.com"
CONFIRM_DOMAIN = "google.com"
VIA = "email"

_CONFIRM_SUBJECT = re.compile(
    r"^\s*\(#(?P<code>\d{4,20})\)\s*Gmail Forwarding Confirmation\s*-\s*Receive Mail from\s+"
    r"(?P<addr>[^\s@<>]+@[^\s@<>]+?)\s*$",
    re.I,
)
_CONFIRM_LINK = re.compile(r"https://mail-settings\.google\.com/mail/vf-[^\s<>\"']+")
_CAF = re.compile(r"^(?P<user>[^\s@<>+]+)\+caf_=[^@\s<>]*@(?P<domain>[^\s@<>]+)$", re.I)
_ADDRESS = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")
_QUOTA_WARNED_MAX = 10_000
_quota_warned: set[tuple[str, int, str]] = set()


@dataclass(frozen=True)
class Outcome:
    status: str  # "jobs" | "confirmation" | "rejected"
    reason: str | None
    inbox_id: int | None
    platform: str | None
    seen: int
    new: int


def _rejected(reason: str, box: inbox_store.Inbox | None) -> Outcome:
    return Outcome("rejected", reason, box.id if box else None, None, 0, 0)


# -- public entry point ---------------------------------------------------------------------------------------------


def process_message(
    conn: sqlite3.Connection, settings: Settings, raw: bytes, recipients: list[str], now: datetime
) -> Outcome:
    """Process one SES object. Never raises: bad input and unexpected failures come back as status "rejected"."""
    state: dict[str, inbox_store.Inbox | None] = {"box": None}
    try:
        out = _process(conn, settings, raw, recipients, now, state)
    except Exception as exc:  # noqa: BLE001 - one bad object must never stop the poller
        box = state["box"]
        log.warning("alerts_inbound_error inbox_id=%s error=%s", box.id if box else None, type(exc).__name__)
        out = _rejected("error", box)
    box = state["box"]
    log.info(
        "alerts_inbound inbox_id=%s status=%s reason=%s platform=%s seen=%s new=%s",
        out.inbox_id,
        out.status,
        out.reason,
        out.platform,
        out.seen,
        out.new,
    )
    _track(conn, box, out)
    return out


def _process(
    conn: sqlite3.Connection,
    settings: Settings,
    raw: bytes,
    recipients: list[str],
    now: datetime,
    state: dict[str, inbox_store.Inbox | None],
) -> Outcome:
    box = _recipient_inbox(
        conn, settings, recipients
    )  # a DB lookup on the recipient list; the object is unread
    state["box"] = box
    if raw is None or len(raw) > MAX_BYTES:
        return _rejected("too_large", box)
    if box is None:
        return _rejected("unknown_recipient", None)
    msg = _message(raw)
    if _verdict_failed(msg):
        return _rejected("ses_verdict", box)
    sender = _sender(msg)
    if not sender or not _has_text_part(msg):
        return _rejected("bad_message", box)
    sender_domain = sender.rsplit("@", 1)[1]
    auth_results = _header_values(msg, "Authentication-Results")

    if sender == CONFIRM_SENDER:
        if not dkim_pass(auth_results, CONFIRM_DOMAIN):
            return _rejected("not_an_alert", box)
        return _confirmation(conn, settings, msg, box)

    if not box.confirmed_from:
        return _rejected("not_confirmed", box)
    stamp = forwarding_mailbox(msg)
    if stamp is None or stamp.lower() != box.confirmed_from.strip().lower():
        return _rejected("not_confirmed_mailbox", box)
    platform = platform_for_host(sender_domain)
    if platform is None or not dkim_pass(auth_results, sender_domain):
        return _rejected("not_an_alert", box)
    if not _take_quota(conn, box, now):
        return _rejected("over_quota", box)

    parsed = parse_alert_email(raw)
    if parsed.platform != platform or not parsed.jobs:
        return _rejected("no_jobs", box)
    seen = len(parsed.jobs)
    jobs = []
    for job in parsed.jobs:
        if (job.company_name or "").strip():
            jobs.append((job, job.external_id.split(":", 1)[-1]))  # before add_user_job rewrites external_id
    owner = Owner(user_id=box.user_id)
    new = 0
    with transaction(conn):
        live = conn.execute(
            "SELECT user_id, confirmed_from FROM alert_inboxes WHERE id = ? AND disabled_at IS NULL",
            (box.id,),
        ).fetchone()
        if live is None or live[0] != box.user_id or live[1] != box.confirmed_from:
            gone = True
        else:
            gone = False
            for job, ext in jobs:
                res = add_user_job_in_tx(conn, owner, job, via=VIA, platform=platform, external_ref=ext)
                new += int(res.new_link)
            record_sync_run_in_tx(conn, owner, VIA, platform, seen, new)
            inbox_store.record_mail(conn, box.id, platform, seen, new)
    if gone:
        state["box"] = None  # the user and their inbox are gone: nobody to count the drop for
        return _rejected("unknown_recipient", None)
    return Outcome("jobs", None, box.id, platform, seen, new)


# -- recipient -----------------------------------------------------------------------------------------------------


def _recipient_inbox(
    conn: sqlite3.Connection, settings: Settings, recipients: list[str]
) -> inbox_store.Inbox | None:
    """The live inbox of the first recipient on the alerts domain that names one, else None."""
    domain = (settings.alerts_domain or "").strip().lower()
    for addr in recipients or ():
        local, at, dom = str(addr or "").strip().strip("<>").rpartition("@")
        if not at or not local or dom.strip().lower() != domain:
            continue
        box = inbox_store.by_local_part(conn, local.lower())
        if box is not None:
            return box
    return None


# -- the message ---------------------------------------------------------------------------------------------------


def _message(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[return-value]


def _header_values(msg: EmailMessage, name: str) -> list[str]:
    """Every value of a header, topmost first ([] when absent or unreadable)."""
    try:
        return [str(v) for v in (msg.get_all(name) or [])]
    except Exception:  # noqa: BLE001 - a malformed header reads as absent
        return []


def _first(msg: EmailMessage, name: str) -> str:
    values = _header_values(msg, name)
    return values[0].strip() if values else ""


def _verdict_failed(msg: EmailMessage) -> bool:
    return any(_first(msg, h).upper() == "FAIL" for h in ("X-SES-Spam-Verdict", "X-SES-Virus-Verdict"))


def _sender(msg: EmailMessage) -> str | None:
    """The one From address, lowercased; None when there is none, more than one, or it has no domain."""
    try:
        headers = msg.get_all("From") or []
        if len(headers) != 1:
            return None
        addresses = getattr(headers[0], "addresses", ())
        if len(addresses) != 1:
            return None
        addr = (addresses[0].addr_spec or "").strip().lower()
    except Exception:  # noqa: BLE001 - an unreadable From is no sender
        return None
    return addr if _ADDRESS.match(addr) else None


def _text_parts(msg: EmailMessage) -> list[tuple[str, str]]:
    """(content type, decoded text) of every inline text/plain and text/html part."""
    out = []
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            text = part.get_content()
        except Exception:  # noqa: BLE001 - an unknown charset or a broken encoding
            payload = part.get_payload(decode=True)
            raw = payload if isinstance(payload, bytes) else b""
            text = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
        out.append((ctype, str(text)))
    return out


def _has_text_part(msg: EmailMessage) -> bool:
    return any(text.strip() for _, text in _text_parts(msg))


# -- sender authentication ------------------------------------------------------------------------------------------


def _strip_comments(value: str) -> str:
    """Drop RFC 5322 comments (nested parentheses) so text inside one can never read as a result."""
    out, depth = [], 0
    for ch in value:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return "".join(out)


def _covers(signer: str, domain: str) -> bool:
    """True when a DKIM signature by `signer` vouches for `domain`: the same domain or a parent of it."""
    signer, domain = signer.strip().strip(".").lower(), domain.strip().strip(".").lower()
    if not signer or "." not in signer:
        return False
    return domain == signer or domain.endswith("." + signer)


def dkim_pass(auth_results: list[str], from_domain: str) -> bool:
    """True when SES's Authentication-Results reports `dkim=pass` with header.i=@<d> or header.d=<d>, where d is
    `from_domain` or a parent of it. Only the topmost Authentication-Results counts and only when its authserv-id is
    amazonses.com: SES prepends its own above every header the message arrived with, so any lower one (whatever
    authserv-id it claims) came from the sender and is forgeable. SPF alone never counts."""
    if not auth_results or not from_domain:
        return False
    parts = [p.strip() for p in _strip_comments(auth_results[0]).split(";")]
    authserv = parts[0].split()[0].lower() if parts and parts[0].split() else ""
    if authserv != SES_AUTHSERV_ID:
        return False
    for resinfo in parts[1:]:
        tokens = resinfo.split()
        if not tokens or tokens[0].lower() != "dkim=pass":
            continue
        for token in tokens[1:]:
            key, eq, value = token.partition("=")
            if not eq:
                continue
            key = key.lower()
            if key == "header.i":
                signer = value.rpartition("@")[2]
            elif key == "header.d":
                signer = value
            else:
                continue
            if _covers(signer, from_domain):
                return True
    return False


def forwarding_mailbox(msg: EmailMessage) -> str | None:
    """The Gmail mailbox that auto-forwarded this mail: SES's Return-Path `<user+caf_=...@domain>` -> `user@domain`,
    else the first address of the topmost X-Forwarded-For. None when neither stamp is there."""
    rp = _first(msg, "Return-Path").strip().strip("<>").strip()
    m = _CAF.match(rp)
    if m:
        return f"{m.group('user')}@{m.group('domain')}"
    for token in re.split(r"[\s,]+", _first(msg, "X-Forwarded-For")):
        token = token.strip("<>")
        if _ADDRESS.match(token):
            return token
    return None


# -- Gmail's forwarding confirmation ---------------------------------------------------------------------------------


def _confirmation(
    conn: sqlite3.Connection, settings: Settings, msg: EmailMessage, box: inbox_store.Inbox
) -> Outcome:
    if box.confirmed_from:
        return _rejected("already_confirmed", box)
    m = _CONFIRM_SUBJECT.match(" ".join(_first(msg, "Subject").split()))
    if m is None:
        return _rejected("bad_confirmation", box)
    link = ""
    for ctype, text in _text_parts(msg):
        found = _CONFIRM_LINK.search(html.unescape(text) if ctype == "text/html" else text)
        if found:
            link = found.group(0)
            break
    with transaction(conn):
        still = conn.execute(
            "SELECT confirmed_from FROM alert_inboxes WHERE id = ? AND disabled_at IS NULL", (box.id,)
        ).fetchone()
        if still is None:
            gone, confirmed = True, False
        else:
            gone, confirmed = False, bool(still[0])
            if not confirmed:
                inbox_store.record_pending(conn, box.id, m.group("code"), link, m.group("addr"), settings)
    if gone:
        return _rejected("unknown_recipient", None)
    if confirmed:
        return _rejected("already_confirmed", box)
    return Outcome("confirmation", None, box.id, None, 0, 0)


# -- quota -----------------------------------------------------------------------------------------------------------


def _take_quota(conn: sqlite3.Connection, box: inbox_store.Inbox, now: datetime) -> bool:
    day = (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%d")
    if inbox_store.take_quota(conn, box.id, day):
        return True
    db = str(conn.execute("PRAGMA database_list").fetchone()[2] or "")
    key = (db, box.id, day)
    if key not in _quota_warned:
        if len(_quota_warned) >= _QUOTA_WARNED_MAX:
            _quota_warned.clear()
        _quota_warned.add(key)
        log.warning(
            "alerts_inbound_over_quota inbox_id=%s day=%s limit=%s", box.id, day, inbox_store.DAILY_LIMIT
        )
    return False


# -- analytics -------------------------------------------------------------------------------------------------------


def _distinct_id(conn: sqlite3.Connection, user_id: int) -> str | None:
    row = conn.execute("SELECT uid FROM users WHERE id = ?", (user_id,)).fetchone()
    return identity.user_id(row[0]) if row and row[0] else None


def _track(conn: sqlite3.Connection, box: inbox_store.Inbox | None, out: Outcome) -> None:
    """The outcome's event under the owner's `u_` id. Nothing for an unknown recipient; never raises."""
    if box is None or out.inbox_id is None:
        return
    try:
        if not analytics.enabled():
            return
        did = analytics.lazy(lambda: _distinct_id(conn, box.user_id))
        if not did:
            return
        if out.status == "jobs":
            analytics.track(
                "alerts_forwarded",
                distinct_id=did,
                props={"platform": out.platform, "seen": out.seen, "added": out.new},
            )
        elif out.status == "rejected":
            analytics.track("alerts_inbox_rejected", distinct_id=did, props={"reason": out.reason})
    except Exception:  # noqa: BLE001 - analytics never breaks processing
        log.debug("alerts_inbound_analytics_failed inbox_id=%s", box.id)
