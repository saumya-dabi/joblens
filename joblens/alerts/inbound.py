"""Alerts inbox, the processor: decide whether one inbound mail may add jobs to a user's feed (spec 6.1-6.3).

SES stores every mail for `<local_part>@<JOBLENS_ALERTS_DOMAIN>` as a raw MIME object in S3; the poller hands each one
to `process_message(conn, settings, raw, recipients, now)`, which never raises and returns an `Outcome`:

    status "jobs"          an authenticated job alert from the inbox's confirmed Gmail mailbox; jobs added
    status "confirmation"  Gmail's forwarding confirmation; code + encrypted link + asking mailbox stored as pending
    status "rejected"      dropped unread or unused, with `reason` (the poller deletes the object)
    status "retry"         reason "error": the database failed, not the message (sqlite3.DatabaseError except
                           IntegrityError, e.g. OperationalError "database is locked", anywhere; a transaction rolls
                           back first). The poller keeps the object like a failed read and drops it only after 6 hours.

Trust model: SES's block. SES prepends its own headers, in a fixed order (AWS, receiving-email-action-lambda-event):
Return-Path, Received (`... by inbound-smtp.<region>.amazonaws.com ... for <rcpt>`), X-SES-Spam-Verdict,
X-SES-Virus-Verdict, Received-SPF, Authentication-Results (authserv-id amazonses.com), X-SES-RECEIPT and
X-SES-DKIM-SIGNATURE, above every header the message arrived with. Only the headers ABOVE the topmost X-SES-RECEIPT
(`ses_block`) are SES's; everything below came from the sender and may be forged, whatever it claims to be. The block
must start with Return-Path and hold SES's Received, else there is none (and so no verdicts, no DKIM pass, no stamp).
A verdict or the Authentication-Results counts only when exactly one of its kind sits in the block. SES writes the
envelope sender (the sender's choice) unquoted into its Authentication-Results, so its results are trusted only when
the block's Return-Path is one clean address (no `;`, whitespace, parentheses, comma, quote, backslash, `=?`, exactly
one `@`) that appears exactly once, as the whole value of the one `smtp.mailfrom=` / `envelope-from=` token, and
nowhere else (`ses_results`). SES also copies the client's HELO unquoted (Received, Received-SPF, `helo=`): its results
count only when every clause is SES-shaped (`_ses_shaped`: known heads, none repeated but adjacent dkim clauses, one
spf, dmarc last, clean header.i/d/from), no comment holds `;` / `=` or nests, and every HELO is clean in the raw text,
and the raw bytes above X-SES-RECEIPT must use one line-ending style (`raw_block_clean`), else there is no block.
Neither the anchor nor SES's exact header shape could be checked on a real SES object
before go-live (outbound port 25 is blocked from every host we have): both read as "no result" when they differ, so
the inbox fails closed (`not_confirmed_mailbox` / `ses_verdict`), never open.

Checks, in order (the first that fails names the reason):
  1. too_large           the object is over 2 MB (decided on its length; nothing is parsed)
  2. unknown_recipient   no recipient on JOBLENS_ALERTS_DOMAIN names a live inbox (unknown, malformed or turned off)
  3. ses_verdict         SES's X-SES-Spam-Verdict or X-SES-Virus-Verdict (in SES's block, one of each) is anything but
                         PASS or GRAY; missing, duplicated or no block at all fails too
  4. bad_message         not a mail: no single From address, or no text/plain or text/html part to read
  5. Gmail's confirmation (From forwarding-noreply@google.com with SES's DKIM pass for google.com AND SES's
     `dmarc=pass header.from=google.com`, exactly one dmarc clause: `dmarc_pass`, fix F):
       already_confirmed   the inbox already has a confirmed mailbox (a later confirmation never overwrites it)
       bad_confirmation    no `(#<digits>) Gmail Forwarding Confirmation - Receive Mail from <address>` subject
     else record_pending (a newer request replaces an older one) -> status "confirmation".
     A mail From forwarding-noreply@google.com without that DKIM pass or that DMARC pass is `not_an_alert`.
  6. not_confirmed       the inbox has no confirmed mailbox yet: no job mail at all before the first confirmation
  7. not_confirmed_mailbox  the forwarding stamp is missing or names another mailbox. Stamp = Gmail's auto-forward
                         envelope sender `<user>+caf_=<...>@<domain>` -> `user@domain`, taken only from SES's results
                         with spf=pass for exactly that sender, in either shape: `spf=pass ... smtp.mailfrom=<sender>`
                         or AWS's documented `spf=pass client-ip=<ip>; envelope-from=<sender>[; helo=<host>]`, and
                         <sender> = SES's Return-Path address (the whole address, case-insensitive). The envelope
                         sender is the sending server's claim, so without SPF's pass anyone knowing the address and the
                         Gmail mailbox could replay a signed alert; X-Forwarded-For is a plain header and is never
                         used. Compared with confirmed_from case-insensitively; Gmail's dots are not normalised
                         (`a.b@gmail.com` != `ab@gmail.com`).
  8. not_an_alert        SES's results have no DKIM pass for the From domain (or a parent of it), or the From domain
                         is not a known alert sender (parse.platform_for_host). SPF never counts. SES's header is read
                         raw (no RFC 2047 decoding): it echoes the attacker-chosen envelope sender, so one with `=?`, a
                         double quote or unbalanced parentheses reads as no pass at all.
  9. over_quota          the inbox already took inbox.DAILY_LIMIT messages today (UTC); one warning per inbox and day
 10. no_jobs             the parser found no job, or jobs of another platform than the signed sender's (counts one
                         message against the quota)
Then one transaction: re-read the inbox (still live, same user, same confirmed mailbox; else unknown_recipient, so a
"Delete my data" or "Turn off" that lands mid-processing leaves nothing behind), take one message of the day's quota
(here, so a message that comes back "retry" never uses quota; over_quota if another run took the last one), add every
job that has a title and a company (skipped before the transaction, so one incomplete job never rolls the message back;
`via="email"`, platform, external_ref = the platform's job id), one finished sync_runs row (via "email") and the
inbox counters. `new` = links actually inserted, so the same message twice adds 0 the second time.
Anything else unexpected (a ValueError, an IntegrityError, ...: the message's, it would fail again every run) ->
rejected "error"; the log line carries the exception type and the inbox id, nothing else.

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
    status: str  # "jobs" | "confirmation" | "rejected" | "retry"
    reason: str | None
    inbox_id: int | None
    platform: str | None
    seen: int
    new: int


def _rejected(reason: str, box: inbox_store.Inbox | None) -> Outcome:
    return Outcome("rejected", reason, box.id if box else None, None, 0, 0)


def _transient(exc: BaseException) -> bool:
    """The database's trouble, not the message's: sqlite3.DatabaseError (OperationalError such as "database is
    locked", a malformed or unreadable file, ...) except IntegrityError, inside or outside our transactions. Anything
    else (a ValueError from a job, an IntegrityError) is the message's and would fail the same way every run."""
    return isinstance(exc, sqlite3.DatabaseError) and not isinstance(exc, sqlite3.IntegrityError)


# -- public entry point ---------------------------------------------------------------------------------------------


def process_message(
    conn: sqlite3.Connection, settings: Settings, raw: bytes, recipients: list[str], now: datetime
) -> Outcome:
    """Process one SES object. Never raises: bad input and unexpected failures come back as status "rejected"
    (reason "error"); a failure of the database rather than of the message (`_transient`: sqlite3.DatabaseError
    except IntegrityError, anywhere; a transaction rolls back first) comes back as status "retry" (reason "error"),
    which the poller treats like a failed read: the object stays for the next run."""
    state: dict[str, inbox_store.Inbox | None] = {"box": None}
    try:
        out = _process(conn, settings, raw, recipients, now, state)
    except Exception as exc:  # noqa: BLE001 - one bad object must never stop the poller
        box = state["box"]
        transient = _transient(exc)
        name = type(exc).__name__
        log.warning(
            "alerts_inbound_error inbox_id=%s error=%s retry=%s", box.id if box else None, name, transient
        )
        if transient:
            out = Outcome("retry", "error", box.id if box else None, None, 0, 0)
        else:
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

    if sender == CONFIRM_SENDER:
        if not dkim_pass(msg, CONFIRM_DOMAIN) or not dmarc_pass(msg, CONFIRM_DOMAIN):
            return _rejected("not_an_alert", box)
        return _confirmation(conn, settings, msg, box)

    if not box.confirmed_from:
        return _rejected("not_confirmed", box)
    stamp = forwarding_mailbox(msg)
    if stamp is None or stamp.lower() != box.confirmed_from.strip().lower():
        return _rejected("not_confirmed_mailbox", box)
    platform = platform_for_host(sender_domain)
    if platform is None or not dkim_pass(msg, sender_domain):
        return _rejected("not_an_alert", box)
    day = _day(now)
    if not _quota_left(
        conn, box, day
    ):  # a read: the quota is taken in the transaction below, so a retry takes none
        _warn_quota(conn, box, day)
        return _rejected("over_quota", box)

    parsed = parse_alert_email(raw)
    if parsed.platform != platform or not parsed.jobs:
        inbox_store.take_quota(
            conn, box.id, day
        )  # an authenticated message counts against the quota, jobs or not
        return _rejected("no_jobs", box)
    seen = len(parsed.jobs)
    jobs = []
    for job in parsed.jobs:
        # a job needs a title and a company (add_user_job_in_tx raises otherwise): skip it here, before the
        # transaction, so one incomplete card never rolls the whole message back
        if (job.title or "").strip() and (job.company_name or "").strip():
            jobs.append((job, job.external_id.split(":", 1)[-1]))  # before add_user_job rewrites external_id
    owner = Owner(user_id=box.user_id)
    new = 0
    over = False
    with transaction(conn):
        live = conn.execute(
            "SELECT user_id, confirmed_from FROM alert_inboxes WHERE id = ? AND disabled_at IS NULL",
            (box.id,),
        ).fetchone()
        if live is None or live[0] != box.user_id or live[1] != box.confirmed_from:
            gone = True
        elif not inbox_store.take_quota(conn, box.id, day):  # another run took the last one meanwhile
            gone, over = False, True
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
    if over:
        _warn_quota(conn, box, day)
        return _rejected("over_quota", box)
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
    """The parsed message, remembering whether the raw bytes of SES's block use one line-ending style
    (`raw_block_clean`); a message parsed any other way has no SES block at all (`_raw_items`)."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    setattr(msg, _CLEAN_ATTR, raw_block_clean(raw))  # noqa: B010 - an ad hoc mark on the parsed message
    return msg  # type: ignore[return-value]


_CLEAN_ATTR = "_joblens_ses_block_clean"
# where Python's mail parser starts a line: the start, or after any CR or LF (it treats a bare CR or LF as a line end)
_RECEIPT_LINE = re.compile(rb"(?:\A|(?<=[\r\n]))X-SES-RECEIPT:", re.I)


def raw_block_clean(raw: bytes) -> bool:
    """True when the raw header section above the first line starting with `X-SES-RECEIPT:` uses ONE line-ending
    style throughout: all CRLF (no CR or LF outside a CRLF pair), or all LF (no CR at all). Python's parser treats a
    bare CR or a bare LF as a line end, so one inside a header SES copied from the client (its HELO, in Received or
    Received-SPF) could otherwise forge whole headers of SES's block, an X-SES-RECEIPT included. False (no block)
    when there is no such line, the section is empty or the styles mix."""
    m = _RECEIPT_LINE.search(raw or b"")
    if m is None or m.start() == 0:
        return False
    section = raw[: m.start()]
    if b"\r\n" in section:
        rest = section.replace(b"\r\n", b"")
        return b"\r" not in rest and b"\n" not in rest
    return b"\r" not in section


def _header_values(msg: EmailMessage, name: str) -> list[str]:
    """Every value of a header, topmost first ([] when absent or unreadable)."""
    try:
        return [str(v) for v in (msg.get_all(name) or [])]
    except Exception:  # noqa: BLE001 - a malformed header reads as absent
        return []


def _first(msg: EmailMessage, name: str) -> str:
    values = _header_values(msg, name)
    return values[0].strip() if values else ""


_VERDICT_OK = frozenset({"PASS", "GRAY"})


def _verdict_failed(msg: EmailMessage) -> bool:
    """SES scans every mail (the receipt rule has ScanEnabled): anything but PASS or GRAY in either verdict fails.
    Each verdict is read only from SES's block (`ses_block`) and only when exactly one of its kind sits there: none
    (or no block at all, or two) is a missing verdict and fails too; a verdict below the block came from the sender."""
    block = ses_block(_raw_items(msg))
    for name in ("X-SES-Spam-Verdict", "X-SES-Virus-Verdict"):
        value = _block_value(block, name)
        if value is None or " ".join(value.split()).upper() not in _VERDICT_OK:
            return True
    return False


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


def _strip_comments(value: str) -> str | None:
    """Drop the RFC 5322 comments so text inside one can never read as a result. None (the header cannot be read
    safely) when the parentheses do not balance, a comment nests another, or a comment holds a `;` or `=`: SES's own
    comment (`(spfCheck: domain of ... designates ... as permitted sender)`) has none of these, and one sender-chosen
    value opening a comment that a later one closes (a HELO `a;dkim=pass header.i=(` closed by a DKIM `i=)@...`)
    would otherwise swallow SES's real clauses between them."""
    out: list[str] = []
    depth = 0
    for ch in value:
        if ch == "(":
            if depth:
                return None
            depth = 1
        elif ch == ")":
            if not depth:
                return None
            depth = 0
        elif not depth:
            out.append(ch)
        elif ch in ";=":
            return None
    return None if depth else "".join(out)


# SES ends every clause with `; ` (or `;` + a fold, or `;` at the very end). A `;` glued to the next text came
# from a value the sender chose (its HELO, a DKIM `i=`), splitting off a clause SES never wrote.
_GLUED_SEMICOLON = re.compile(r";(?![ \r\n]|\Z)")
# every `helo=` / `smtp.helo=` in the RAW header (comments included), with the text up to the next space or line end
_RAW_HELO = re.compile(r"(?:(?<=[\s;])|\A)(?:smtp\.)?helo=([^ \r\n]*)", re.I)


def _raw_helos_clean(value: str) -> bool:
    """True when every HELO SES copied into its raw header is one clean hostname or IP literal (`_HELO`) that ends at
    `;`, a space, a line end or the end of the header: no parenthesis, tab, `;` or other text runs on past it."""
    for m in _RAW_HELO.finditer(value):
        helo = m.group(1)
        if helo.endswith(";"):
            helo = helo[:-1]
        if not _HELO.match(helo):
            return False
    return True


# SES's own Received starts `from <HELO> (<rdns> [<ip>]) by inbound-smtp...`: the client's HELO, verbatim, as ONE
# clean token (`_HELO`) followed by exactly one space and `(`.
_RECEIVED_FROM = re.compile(r"from ([^\s()]+) \(")


def _received_helo(block: list[tuple[str, str]]) -> str | None:
    """The HELO token of SES's one Received in its block (`by inbound-smtp.<region>.amazonaws.com`), lowercased; None
    when there is not exactly one such Received, or it does not start `from <clean host or IP literal> (`."""
    values = [v for k, v in block if k.lower() == "received" and SES_RECEIVED_BY.search(" ".join(v.split()))]
    if len(values) != 1:
        return None
    m = _RECEIVED_FROM.match(values[0])
    if m is None or not _HELO.fullmatch(m.group(1)):
        return None
    return m.group(1).lower()


def _raw_helos(value: str) -> list[str] | None:
    """Every `helo=` / `smtp.helo=` value in a raw SES header (comments included), lowercased, without its `;`; None
    when one is followed (after whitespace, with no `;` between) by `(`: a HELO `a (x); dkim=pass ...` makes SES's
    Received start `from a (` too, so only this tells it apart (SES never comments a HELO)."""
    out = []
    for m in _RAW_HELO.finditer(value):
        helo = m.group(1)
        if helo.endswith(";"):
            out.append(helo[:-1].lower())
            continue
        if value[m.end() :].lstrip(" \t\r\n").startswith("("):
            return None
        out.append(helo.lower())
    return out


def _helos_agree(block: list[tuple[str, str]], ar: str) -> bool:
    """True when SES's Received names one clean HELO token (`_received_helo`) and every `helo=` / `smtp.helo=` SES
    wrote in its Authentication-Results and in any Received-SPF of its block equals it (case-insensitive). A HELO with
    spaces or `;` (`a; dkim=pass header.i=@google.com`) leaves a clean-looking `helo=a;` in the Authentication-Results
    but can never be that one token in the Received, so the mismatch voids every SES result."""
    token = _received_helo(block)
    if token is None:
        return False
    values = [ar] + [v for k, v in block if k.lower() == "received-spf"]
    for value in values:
        helos = _raw_helos(value)
        if helos is None or any(h != token for h in helos):
            return False
    return True


def _ses_clauses(value: str) -> list[list[str]] | None:
    """The result clauses of one raw Authentication-Results value with authserv-id amazonses.com, each a list of
    whitespace tokens (comments dropped, folding undone). None when the authserv-id is another or the value cannot be
    read safely.

    `value` must be RAW (`_raw_items`: as it arrived), never decoded: SES echoes the SMTP envelope sender
    (`smtp.mailfrom=` or `envelope-from=`), which the sender chooses, and an RFC 2047 encoded word or a quoted local
    part there could otherwise smuggle a `; dkim=pass header.d=...` clause in. So a value with `=?`, a double quote, a
    backslash, a non-ASCII character, a comment that does not balance, nests or holds `;` / `=` (`_strip_comments`),
    a `;` glued to the text after it, or a HELO that is not clean in the raw text (`_raw_helos_clean`) reads as no
    result at all (no DKIM pass, no SPF pass)."""
    if "=?" in value or '"' in value or "\\" in value or not value.isascii():
        return None
    if _GLUED_SEMICOLON.search(value) or not _raw_helos_clean(value):
        return None
    stripped = _strip_comments(re.sub(r"[\r\n]+", " ", value))
    if stripped is None:
        return None
    parts = stripped.split(";")
    head = parts[0].split()
    if not head or head[0].lower() != SES_AUTHSERV_ID:
        return None
    if not _raw_dkim_clauses_exact(value, parts):
        return None
    return [tokens for tokens in (p.split() for p in parts[1:]) if tokens]


# SES's dkim clause, raw, as AWS documents it: `dkim=<result> header.i=@<domain>` (or `header.d=<domain>`), ONE
# signer property after one run of spaces / tabs, no comment, no fold inside it (SES folds only between clauses, i.e.
# right after a `;`). `dkim=none` (no signature, so no signer to name) stands alone.
_RAW_DKIM_CLAUSE = re.compile(
    r"(?:\r?\n)?[ \t]+dkim=(?:[A-Za-z]+[ \t]+header\.[id]=[^\s();]+|none)[ \t]*", re.I
)


def _raw_dkim_clauses_exact(value: str, stripped_parts: list[str]) -> bool:
    """True when every dkim clause of the RAW Authentication-Results `value` is exactly SES's shape
    (`_RAW_DKIM_CLAUSE`). `stripped_parts` is the same value comment-stripped and split at `;`: `_strip_comments`
    already refused a comment holding `;`, so the raw value splits into the same clauses. A dkim clause with a third
    token (a signer's i= with spaces copied raw: `header.i=@google.com header.s=x.evil.example`), two signer
    properties, an empty value, or a comment anywhere in it (`header.i=@google.com (x.evil.example)`) is not SES's
    and voids every SES result."""
    raw_parts = value.split(";")
    if len(raw_parts) != len(stripped_parts):
        return False
    for raw, part in zip(raw_parts[1:], stripped_parts[1:], strict=True):
        tokens = part.split()
        if tokens and tokens[0].partition("=")[0].lower() == "dkim" and not _RAW_DKIM_CLAUSE.fullmatch(raw):
            return False
    return True


# SES's receiving endpoint stamps `Received: from <client> by inbound-smtp.<region>.amazonaws.com ... for <rcpt>;`.
SES_RECEIVED_BY = re.compile(r"\bby\s+inbound-smtp\.[a-z0-9-]+\.amazonaws\.com\b", re.I)
SES_RECEIPT_HEADER = "X-SES-RECEIPT"


def ses_block(items: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """SES's own prepended headers: every (name, raw value) ABOVE the topmost X-SES-RECEIPT, in raw header order.
    None (no block, so nothing in the message is SES's) when there is no X-SES-RECEIPT, the first header is not
    Return-Path, or no Received header in it is SES's (`by inbound-smtp.<region>.amazonaws.com`).

    Why this anchor: SES prepends, in a fixed order, Return-Path, its Received, X-SES-Spam-Verdict,
    X-SES-Virus-Verdict, Received-SPF, Authentication-Results, X-SES-RECEIPT and X-SES-DKIM-SIGNATURE, above every
    header the message arrived with. Anything below X-SES-RECEIPT came with the message, i.e. from the sender, so an
    `Authentication-Results: amazonses.com; ...` or an `X-SES-*-Verdict` there is forgeable and never read; and if SES
    ever stores an object without its own results, the sender's lower copies must not move up to take their place."""
    names = [k.lower() for k, _ in items]
    try:
        end = names.index(SES_RECEIPT_HEADER.lower())
    except ValueError:
        return None
    block = items[:end]
    if not block or block[0][0].lower() != "return-path":
        return None
    if not any(k.lower() == "received" and SES_RECEIVED_BY.search(" ".join(v.split())) for k, v in block):
        return None
    return block


def _raw_items(msg: EmailMessage) -> list[tuple[str, str]]:
    """The message's headers, raw, in order; [] (so no SES block) unless `_message` parsed it and found the raw
    block's line endings consistent (`raw_block_clean`)."""
    if getattr(msg, _CLEAN_ATTR, False) is not True:
        return []
    try:
        return [(str(k), str(v)) for k, v in msg.raw_items()]
    except Exception:  # noqa: BLE001 - malformed headers: no block
        return []


def _block_value(block: list[tuple[str, str]] | None, name: str) -> str | None:
    """The one value of `name` inside SES's block; None when the block is missing or holds none or more than one."""
    values = [v for k, v in block or () if k.lower() == name.lower()]
    return values[0] if len(values) == 1 else None


def _clean_address(raw_value: str) -> str | None:
    """The Return-Path as one clean address (`<local@domain>` or bare), lowercased; None for anything else: `;`,
    whitespace, `(`, `)`, `,`, `"`, `\\`, `=?`, not exactly one `@`, or an empty local part or domain."""
    value = raw_value.strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    if (
        not value
        or not value.isascii()
        or "=?" in value
        or any(c in value for c in ';()<>,"\\')
        or (any(c.isspace() for c in value))
    ):
        return None
    local, at, domain = value.partition("@")
    if not at or not local or not domain or "@" in domain:
        return None
    return value.lower()


_SENDER_KEYS = ("smtp.mailfrom", "envelope-from")

# SES's Authentication-Results, clause by clause (after `amazonses.com;`): the only clause heads SES writes, and the
# property keys each may carry. The client's HELO is copied in unquoted (`helo=` clause, or `smtp.helo=` inside the
# spf clause), so a HELO like `a;dkim=pass header.i=@google.com` would otherwise add a clause of its own.
_RESULT = re.compile(r"^[a-z]+$", re.I)
_HELO = re.compile(r"^(?:[A-Za-z0-9.-]+|\[(?:IPv6:)?[0-9A-Fa-f:.]+\])$")
_CLAUSE_PROPS: dict[str, tuple[str, ...]] = {
    # head: allowed property key prefixes (exact key or `prefix.`), () = the head stands alone
    "spf": ("smtp.mailfrom", "smtp.helo", "client-ip"),
    "dkim": ("header.i", "header.d"),
    "dmarc": ("header.", "policy."),
    "client-ip": (),
    "envelope-from": (),
    "helo": (),
}
_HEADS_WITH_RESULT = ("spf", "dkim", "dmarc")


_HEADER_I = re.compile(r"^[A-Za-z0-9._+=-]*@[A-Za-z0-9.-]+$")
_CLEAN_DOMAIN = re.compile(r"^[A-Za-z0-9.-]+$")
_CLEAN_VALUE = {"header.i": _HEADER_I, "header.d": _CLEAN_DOMAIN, "header.from": _CLEAN_DOMAIN}


def _ses_shaped(clauses: list[list[str]]) -> bool:
    """True when SES's clauses are exactly SES's shape:
    - every clause head one of spf, client-ip, envelope-from, helo, dkim, dmarc; none repeated except dkim;
    - exactly one spf clause; one or more dkim clauses (an ESP double-signs: one per signature), all ADJACENT;
    - dmarc at most once and, if present, the LAST clause (nothing after it: a From header ends there);
    - inside a clause only that head's properties (spf: smtp.mailfrom / smtp.helo / client-ip; dmarc: header.* /
      policy.*), each key once; a dkim clause is exactly `dkim=<result>` and ONE header.i or header.d (fix E; or
      `dkim=none` alone), and its raw text has no comment and no fold (`_raw_dkim_clauses_exact`);
    - every `helo=` / `smtp.helo=` value one clean hostname `[A-Za-z0-9.-]+` or IP literal `[...]` (also checked on
      the raw text, `_raw_helos_clean`); every header.i `[A-Za-z0-9._+=-]*@<domain>`, every header.d and header.from
      a clean domain `[A-Za-z0-9.-]+`.
    Anything else (a clause the HELO or a From header split off, an extra token) voids every SES result."""
    heads: list[str] = []
    for tokens in clauses:
        head, eq, value = tokens[0].partition("=")
        head = head.lower()
        if not eq or head not in _CLAUSE_PROPS or (head in heads and head != "dkim"):
            return False
        if head == "dkim" and heads and "dkim" in heads and heads[-1] != "dkim":
            return False  # dkim clauses must be adjacent
        if heads and heads[-1] == "dmarc":
            return False  # nothing after dmarc
        heads.append(head)
        if head in _HEADS_WITH_RESULT and not _RESULT.match(value):
            return False
        if head == "helo" and not _HELO.match(value):
            return False
        allowed = _CLAUSE_PROPS[head]
        if len(tokens) > 1 and not allowed:
            return False
        if head == "dkim" and len(tokens) != (1 if tokens[0].lower() == "dkim=none" else 2):
            return False  # exactly `dkim=<result>` + one header.i / header.d (or `dkim=none` alone)
        keys: set[str] = set()
        for token in tokens[1:]:
            key, eq, value = token.partition("=")
            key = key.lower()
            if not eq or not value or key in keys:
                return False
            keys.add(key)
            if not any(
                key == a or (a.endswith(".") and key.startswith(a) and len(key) > len(a)) for a in allowed
            ):
                return False
            if key == "smtp.helo" and not _HELO.match(value):
                return False
            if key in _CLEAN_VALUE and not _CLEAN_VALUE[key].match(value):
                return False
    return heads.count("spf") == 1 and "dkim" in heads


def _token_address(value: str) -> str:
    return value[1:-1] if value.startswith("<") and value.endswith(">") else value


@dataclass(frozen=True)
class SesResults:
    """SES's own results for this message, trusted: the clauses of the one Authentication-Results inside SES's block
    and the clean Return-Path address it names as the envelope sender."""

    clauses: list[list[str]]
    sender: str


def ses_results(msg: EmailMessage) -> SesResults | None:
    """SES's results, or None when nothing SES says may be trusted:
    - no SES block (`ses_block`), or not exactly one Authentication-Results in it, or that one is not amazonses.com's
      or cannot be read safely (`_ses_clauses`);
    - the block's Return-Path is not one clean address (`_clean_address`): SES writes the envelope sender unquoted
      into its header, so a `;` or whitespace in it could split off a forged clause;
    - SES's Received does not start `from <one clean HELO token> (`, or a `helo=` / `smtp.helo=` in the
      Authentication-Results or a Received-SPF of the block is not that token (`_helos_agree`);
    - that address is not, exactly once, the whole value of a `smtp.mailfrom=` / `envelope-from=` token, or it also
      appears as any other property's value, or there is any other sender token (a smuggled second one)."""
    block = ses_block(_raw_items(msg))
    rp, ar = _block_value(block, "Return-Path"), _block_value(block, "Authentication-Results")
    if rp is None or ar is None:
        return None
    sender = _clean_address(rp)
    clauses = _ses_clauses(ar)
    if sender is None or clauses is None or not _ses_shaped(clauses) or not _helos_agree(block or [], ar):
        return None
    as_sender = as_other = other_senders = 0
    for tokens in clauses:
        for token in tokens:
            key, eq, value = token.partition("=")
            if not eq:
                continue
            same = _token_address(value).lower() == sender
            if key.lower() in _SENDER_KEYS:
                as_sender += same
                other_senders += not same
            elif same:
                as_other += 1
    if as_sender != 1 or as_other or other_senders:
        return None
    return SesResults(clauses, sender)


_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$", re.I)


def _covers(signer: str, domain: str) -> bool:
    """True when a DKIM signature by `signer` vouches for `domain`: the same domain or a parent of it. Case does not
    matter and ONE trailing (root) dot is dropped (`google.com.` is the DNS name google.com, whose key only Google
    publishes); a leading dot, an empty label (`..`) or a second trailing dot is no signer at all."""
    signer, domain = signer.strip().lower(), domain.strip().strip(".").lower()
    if signer.endswith("."):
        signer = signer[:-1]
    if not signer or "." not in signer or ".." in signer or not _DOMAIN.match(signer):
        return False
    return domain == signer or domain.endswith("." + signer)


def dkim_clauses_pass(clauses: list[list[str]], from_domain: str) -> bool:
    """True when one of SES's clauses is exactly `dkim=pass header.i=@<d>` or `dkim=pass header.d=<d>`, where d is
    `from_domain` or a parent of it. header.d / header.i are read only from the dkim clause's own one property; a dkim
    clause with any other token (a third token, another property, a second signer) is no pass (fix E; `_ses_shaped`
    already voids the whole header for it)."""
    if not from_domain:
        return False
    for tokens in clauses:
        if len(tokens) != 2 or tokens[0].lower() != "dkim=pass":
            continue
        key, _, value = tokens[1].partition("=")
        key = key.lower()
        if key == "header.i":
            local, at, signer = value.rpartition("@")
            if not at or "@" in local:
                continue
        elif key == "header.d":
            signer = value
        else:
            continue
        if _covers(signer, from_domain):
            return True
    return False


def dkim_pass(msg: EmailMessage, from_domain: str) -> bool:
    """True when SES's own results (`ses_results`: the one Authentication-Results inside SES's block, its Return-Path
    one clean address named once as the envelope sender) hold a DKIM pass for `from_domain` (`dkim_clauses_pass`).
    A lower Authentication-Results, whatever authserv-id it claims, came with the message and never counts. SPF
    never counts."""
    results = ses_results(msg)
    return results is not None and dkim_clauses_pass(results.clauses, from_domain)


def dmarc_clauses_pass(clauses: list[list[str]], domain: str) -> bool:
    """True when SES's clauses hold exactly one dmarc clause and it is exactly `dmarc=pass header.from=<domain>`
    (result and domain case-insensitive; `domain` exactly, no parent, no subdomain, no root dot). Any other result
    (fail, none, bestguesspass, temperror, permerror), another header.from, a missing header.from or an extra token
    (policy.*) is no pass. `_ses_shaped` already holds dmarc to at most once, last, with a clean header.from."""
    domain = (domain or "").strip().lower()
    dmarc = [tokens for tokens in clauses if _key(tokens[0]) == "dmarc"]
    if not domain or len(dmarc) != 1 or len(dmarc[0]) != 2:
        return False
    head, prop = dmarc[0]
    key, _, value = prop.partition("=")
    return head.lower() == "dmarc=pass" and key.lower() == "header.from" and value.lower() == domain


def dmarc_pass(msg: EmailMessage, domain: str) -> bool:
    """True when SES's own results (`ses_results`, as for `dkim_pass`) hold `dmarc=pass header.from=<domain>`
    (`dmarc_clauses_pass`). Fix F: Gmail's forwarding confirmation needs it for google.com on top of Google's DKIM
    pass. DMARC aligns on the signature's d= (or the SPF domain), never on i=, and google.com publishes p=reject, so a
    genuine confirmation always carries it; it closes any path that relies on SES writing `dkim=pass
    header.i=@google.com` for a signature by another domain. A lower Authentication-Results never counts."""
    results = ses_results(msg)
    return results is not None and dmarc_clauses_pass(results.clauses, domain)


_IP = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]*:[0-9a-f:.]*)$", re.I)


def _key(token: str) -> str:
    return token.partition("=")[0].lower()


def _spf_sender(clauses: list[list[str]]) -> str | None:
    """The envelope sender SES's one spf clause passed, in either shape; None for anything else.
    (a) `spf=pass ... smtp.mailfrom=<addr>` inside the spf clause;
    (b) AWS's documented shape: the spf clause is exactly `spf=pass client-ip=<ip>` and the very next clause is
        exactly `envelope-from=<addr>` (a `helo=<host>` clause may follow on its own).
    Exactly one spf clause, and exactly one sender token in the whole header (`ses_results` already voided a header
    with two, or with both kinds)."""
    spf = [i for i, tokens in enumerate(clauses) if tokens[0].lower().startswith("spf=")]
    if len(spf) != 1:
        return None
    i = spf[0]
    clause = clauses[i]
    if clause[0].lower() != "spf=pass":
        return None
    mailfrom = [t for t in clause[1:] if _key(t) == "smtp.mailfrom"]
    if len(mailfrom) == 1:
        return _token_address(mailfrom[0].partition("=")[2])
    if (
        mailfrom
        or len(clause) != 2
        or _key(clause[1]) != "client-ip"
        or not _IP.match(clause[1].partition("=")[2])
    ):
        return None
    following = clauses[i + 1] if i + 1 < len(clauses) else []
    if len(following) != 1 or _key(following[0]) != "envelope-from":
        return None
    return _token_address(following[0].partition("=")[2])


def forwarding_mailbox(msg: EmailMessage) -> str | None:
    """The Gmail mailbox that auto-forwarded this mail, or None.

    Gmail auto-forwards with the envelope sender `<user>+caf_=<...>@<domain>`; the stamp is `user@domain`. The
    envelope sender (and so SES's Return-Path) is whatever the sending server says, so on its own it proves nothing: an
    attacker who knows the address and the user's Gmail mailbox could replay a genuinely signed alert with a made-up
    `+caf_` sender. It counts only when SES's own results (`ses_results`) say `spf=pass` for exactly that sender, in
    either shape (`_spf_sender`), i.e. a server <domain> authorises (Gmail's) sent it, and that sender is SES's
    Return-Path address (case-insensitive, the whole address). X-Forwarded-For is an ordinary header anyone can write:
    never used."""
    results = ses_results(msg)
    if results is None:
        return None
    sender = _spf_sender(results.clauses)
    if sender is None or sender.lower() != results.sender:
        return None
    m = _CAF.match(sender)
    if m is None:
        return None
    return f"{m.group('user')}@{m.group('domain')}"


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


def _day(now: datetime) -> str:
    return (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%d")


def _quota_left(conn: sqlite3.Connection, box: inbox_store.Inbox, day: str) -> bool:
    """True while the inbox has taken fewer than inbox.DAILY_LIMIT messages on `day` (UTC). Only reads: the count
    goes up with the jobs (or the no_jobs drop), so a message that comes back "retry" never uses quota."""
    row = conn.execute("SELECT day, day_count FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    return row is not None and (row[0] != day or int(row[1] or 0) < inbox_store.DAILY_LIMIT)


def _warn_quota(conn: sqlite3.Connection, box: inbox_store.Inbox, day: str) -> None:
    db = str(conn.execute("PRAGMA database_list").fetchone()[2] or "")
    key = (db, box.id, day)
    if key not in _quota_warned:
        if len(_quota_warned) >= _QUOTA_WARNED_MAX:
            _quota_warned.clear()
        _quota_warned.add(key)
        log.warning(
            "alerts_inbound_over_quota inbox_id=%s day=%s limit=%s", box.id, day, inbox_store.DAILY_LIMIT
        )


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
