# Alert forwarding inbox: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (or
> superpowers:executing-plans) to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** a signed-in JobLens user gets a private address `<10 chars>@alerts.joblens.club`, sets one Gmail filter, and
the job alerts that filter forwards land in their ranked feed; JobLens never asks Google for Gmail access.

**Architecture:** Amazon SES (ap-south-1) receives mail for `alerts.joblens.club` and stores each message in S3
(`incoming/`); a systemd timer on the EC2 host polls that prefix every minute, checks the message (recipient, SES
verdicts, Gmail forwarding stamp, known alert sender), parses it with the existing `joblens/alerts/parse.py`, adds the
jobs through `add_user_job(via="email")`, then deletes the object. The /connect card manages the address and shows
Gmail's forwarding confirmation code.

**Tech stack:** Python 3.14, FastAPI + Jinja, SQLite (migrations in `joblens/migrations/`), botocore (already a
dependency, used by `joblens/ops/s3backup.py`), systemd units in `deploy/aws/systemd/`, vanilla JS in
`joblens/web/static/app.js`.

**Spec:** `docs/superpowers/specs/2026-11-06-alert-forwarding-inbox-design.md` (read it whole; section numbers below
refer to it). Decision record: DR-029. Owner: "Go for the option B then", then "continue and conclude" (defaults in
spec section 9 accepted: show the confirmation code, never auto-confirm; random addresses; Gmail auto-forwarding only
in v1).

## Global constraints

- Work in `/home/opc/projects/joblens-wt/alerts-inbox` (branch `alerts-inbox`). Never edit `/home/opc/projects/joblens`
  except by the ship step (fast-forward merge of this branch). Never `pip install -e` into the shared venv; run with
  `PYTHONPATH=$PWD /home/opc/projects/joblens/.venv/bin/python`.
- Before every test run, scratch server or `make check`:
  `unset JOBLENS_DB_PATH JOBLENS_ORIGIN_KEY JOBLENS_READ_ONLY JOBLENS_REQUIRE_SECRET`. Tests never see real keys
  (tests/conftest.py clears them; any new `JOBLENS_*` flag goes into its ISOLATED_ENV in the same task).
- Migration number: `0021_alert_inboxes.sql`. `user_jobs.via` gains `'email'`; `VIA` in `joblens/userjobs/store.py`
  becomes `("gmail", "extension", "paste", "email")`.
- Address: `local_part` = 10 chars from `secrets.choice("abcdefghijkmnpqrstuvwxyz23456789")` (no l/o/0/1), domain
  from `JOBLENS_ALERTS_DOMAIN` (default `alerts.joblens.club`). The address is a secret: never logged (log the inbox
  id), never in analytics props, never in an exception message.
- Raw mail is never stored in the DB, never logged, never sent to analytics. Only parsed job fields + counters.
- Flag `JOBLENS_ALERTS_INBOX` (default off, blank = off) hides the whole feature (card shows today's "Coming soon"
  copy, routes 404). Production turns it on only after the infrastructure exists (ship step).
- S3: bucket `JOBLENS_INBOUND_BUCKET` (default `joblens-inbound-788575282739`), prefix `incoming/`, region
  `ap-south-1`; credentials = botocore default chain (EC2 instance role). Never create AWS resources from app code.
- Copy rules: sentence case, no all-caps, plain words, no "simply"/"just"; the address is shown in a monospace
  `<code>` with a Copy button; every new string that a test pins is quoted exactly in that test.
- Commit after each task; message starts with `alerts inbox Tn:`; `ruff format` + `ruff check` only on files you touch.
- Ledger: `.superpowers/alerts-inbox/progress.md` (one line per milestone/ruling, `<UTC> ...`).

## Review focus

1. A forwarded message whose stamped forwarding mailbox differs from the inbox's confirmed mailbox: must be dropped,
   never parsed into another user's feed.
2. Mail arriving for a turned-off or unknown address: deleted unread, counted, no exception, no log of the address.
3. An SES object that is not valid MIME, is huge (over 2 MB) or has no HTML/text part: dropped with a reason, poller
   keeps going (one bad object never blocks the queue).
4. Delete my data while a message for that user is mid-processing: no orphan `user_jobs`, no crash (the poller looks
   the inbox up inside the same transaction that writes the jobs).
5. The confirmation mail arrives twice, or after the user already confirmed: the newest pending code wins; a
   confirmed inbox ignores later confirmation mails.

---

### Task 1: data model + address lifecycle (`joblens/alerts/inbox.py`)

**Files:** create `joblens/migrations/0021_alert_inboxes.sql`, `joblens/alerts/inbox.py`,
`tests/test_alert_inbox_store.py`; modify `joblens/userjobs/store.py` (VIA), `joblens/config.py` (flags
`alerts_inbox: bool` JOBLENS_ALERTS_INBOX, `alerts_domain: str` JOBLENS_ALERTS_DOMAIN, `inbound_bucket: str`
JOBLENS_INBOUND_BUCKET; blank-is-off validator for the bool), `tests/conftest.py` (ISOLATED_ENV), `joblens/auth/store.py`
(delete_user_data counts `alert_inboxes`), `joblens/supa/push.py` only if the outbox triggers need it (they must NOT
sync the address: rule it out and ledger it).

**Schema (0021):** `alert_inboxes(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE
CASCADE, local_part TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT (strftime(...)), disabled_at TEXT,
confirmed_from TEXT, confirmed_at TEXT, pending_code TEXT, pending_url_enc TEXT, pending_from TEXT, pending_at TEXT,
last_mail_at TEXT, last_platform TEXT, last_seen INTEGER NOT NULL DEFAULT 0, last_new INTEGER NOT NULL DEFAULT 0,
day TEXT, day_count INTEGER NOT NULL DEFAULT 0)` + `CREATE UNIQUE INDEX ... ON alert_inboxes(user_id) WHERE
disabled_at IS NULL` (one live address per user). Rebuild `user_jobs` with the CHECK extended to `'email'` (copy rows,
keep every index and the 0013/0015/0017 triggers on user_jobs re-created exactly; follow how 0013 handled rebuilds).

**Interfaces (produced):**
- `get_or_create(conn, user_id: int) -> Inbox` (live inbox or a new one), `active_for_user(conn, user_id) -> Inbox |
  None`, `by_local_part(conn, local_part: str) -> Inbox | None` (live only), `disable(conn, user_id) -> bool`,
  `address(settings, inbox) -> str`.
- `record_pending(conn, inbox_id, code: str, url: str, from_addr: str, settings)` (url encrypted with
  `joblens.auth.crypto.encrypt`), `confirm(conn, user_id) -> bool` (moves `pending_from` -> `confirmed_from`, clears
  pending_*), `record_mail(conn, inbox_id, platform, seen, new)`, `take_quota(conn, inbox_id, today: str) -> bool`
  (200/day).
- `Inbox` dataclass: id, user_id, local_part, confirmed_from, pending_code, pending_from, pending_at, last_mail_at,
  last_platform, last_seen, last_new.

**Tests (red first):** create twice -> same live address; disable then create -> a NEW local_part; local_part matches
`^[a-km-np-z2-9]{10}$`; delete_user_data removes the inbox and reports `alert_inboxes: 1`; migration on a DB with
existing user_jobs rows keeps them and accepts `via='email'`; `take_quota` true 200 times then false, resets next day;
`confirm` with nothing pending returns False.

### Task 2: the processor (`joblens/alerts/inbound.py`), no AWS

**Files:** create `joblens/alerts/inbound.py`, `tests/test_alert_inbound.py`, fixtures
`tests/fixtures/inbound/*.eml` (fictional; build them from the existing `tests/fixtures/alerts/*.eml` by wrapping them
the way SES + Gmail auto-forwarding deliver them: SES headers `X-SES-Spam-Verdict`, `X-SES-Virus-Verdict`,
`Authentication-Results: amazonses.com; spf=...; dkim=pass header.i=@linkedin.com; dmarc=...`, `Return-Path:
<asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com>`, `X-Forwarded-For: asha.fictional@gmail.com
k7x2m9qpa4@alerts.joblens.club`, `X-Forwarded-To: k7x2m9qpa4@alerts.joblens.club`, original From/DKIM kept; plus the
Gmail confirmation mail from `forwarding-noreply@google.com` with subject `(#123456789) Gmail Forwarding Confirmation -
Receive Mail from asha.fictional@gmail.com` and a `https://mail-settings.google.com/mail/vf-...` link).

**Interface:** `process_message(conn, settings, raw: bytes, recipients: list[str], now) -> Outcome` where `Outcome =
(status: Literal["jobs","confirmation","rejected"], reason: str | None, inbox_id: int | None, platform, seen, new)`.
Order of checks: size <= 2 MB; recipient local_part -> live inbox (else `unknown_recipient`); SES spam/virus verdict
not FAIL (else `ses_verdict`); confirmation mail (From `forwarding-noreply@google.com` + DKIM pass for google.com) ->
record_pending -> `confirmation`; inbox not confirmed -> `not_confirmed`; forwarding stamp mailbox (Return-Path
`+caf_=` local part, else `X-Forwarded-For` first address) must equal `confirmed_from` case-insensitively (else
`not_confirmed_mailbox`); DKIM pass for the From domain AND From domain is a parse.py platform (else `not_an_alert`);
quota (else `over_quota`); `parse_alert_email(raw)` -> no jobs = `no_jobs`; else `add_user_job(Owner(user_id=...),
via="email", platform, external_ref)` for each job with a company, a `sync_runs` row (via `email`), `record_mail`.
Never raises on bad input (returns `rejected` + reason); analytics `alerts_forwarded {platform, seen, added}` and
`alerts_inbox_rejected {reason}` with the user's distinct id (never the address).

**Tests (red first):** one per reason above + happy path for 3 platforms (linkedin, naukri, indeed) + confirmation
(code + encrypted url + from stored; a second confirmation replaces the first) + idempotence (same message twice adds
0 new) + review focus items 1-5.

### Task 3: the poller (`joblens/alerts/poller.py`) + CLI + systemd

**Files:** create `joblens/alerts/poller.py`, `tests/test_alert_poller.py`, `deploy/aws/systemd/joblens-alertsinbox.service`
+ `.timer` (OnBootSec=2min, OnUnitActiveSec=60s, User=joblens, envexec like joblens-purge.service, MemoryMax=300M,
NoNewPrivileges, PrivateTmp); modify `joblens/cli.py` (`joblens alerts poll-inbox [--max N] [--dry-run]`),
`tests/test_deploy.py` only if its unit list is explicit.

**Interface:** `poll_once(conn, settings, s3, bucket: str, prefix: str = "incoming/", max_objects: int = 200, now=None)
-> dict` (listed, processed, jobs, confirmations, rejected_by_reason, errors). For each object: get -> recipients from
the SES-added `X-SES-Recipients`/envelope headers... RULING POINT: SES S3 objects carry the raw message only; take the
recipient from the `X-Forwarded-To` / `To` / `Delivered-To` headers that match the alerts domain (ledger the ruling).
Process, then delete the object whether it was used or rejected; an exception on one object is counted, the object is
left for the next run unless it has failed 3 runs (tracked by key in a small `inbound_failures` table or in-memory per
run + the 1-day S3 lifecycle; pick one, ledger it). Prints one JSON line (also to logs/alertsinbox.jsonl like s3backup).

**Tests:** botocore `Stubber` (or a fake client object with list_objects_v2/get_object/delete_object) - happy path,
bad object then good object, delete called for rejected objects, `--dry-run` deletes nothing, empty bucket prints
listed 0.

### Task 4: web - routes + /connect card + account/privacy copy

**Files:** modify `joblens/alerts/api.py` (or a new router module registered in `joblens/main.py`):
`POST /api/alerts/inbox` (signed-in only, 401 otherwise; creates or returns the live address; JSON `{address, status,
pending_code, pending_from, last_mail_at, last_platform, last_seen, last_new, filter_query}`), `GET /api/alerts/inbox`
(same, 404 when none), `POST /api/alerts/inbox/confirmed` (user says they confirmed in Gmail: `confirm()`),
`DELETE /api/alerts/inbox` (disable). CSRF rules as every other POST. All 404 while `alerts_inbox` is off.
Template `connect.html` (the `{%- else %}` branch of `settings.gmail_connect`): when `settings.alerts_inbox` is on,
signed-out -> "Sign in to get your forwarding address" (data-signin button) + manual import link; signed-in ->
"Get my forwarding address" button, then the address `<code>` + Copy, the 3 steps (spec section 4) with Gmail links
(`https://mail.google.com/mail/u/0/#settings/fwdandpop`, and the filter search `from:(jobalerts-noreply@linkedin.com OR
jobs-noreply@linkedin.com OR naukri.com OR indeed.com OR glassdoor.com OR wellfound.com OR instahyre.com OR foundit.in
OR iimjobs.com OR hirist.tech OR cutshort.io)` with Copy), the confirmation code box when `pending_code` is set
("Your Gmail confirmation code: <code>", "I've confirmed it" button), status line, "Turn off". Phone note (filters
need a computer). `app.js`: one block in the connect IIFE for these controls (copy via the existing clipboard helper
pattern, poll GET every 10 s while waiting for a confirmation code, at most 10 minutes). Account page "What we keep"
line and privacy "What we store" line (spec section 4); delete page counts the address.
**Tests:** route auth/flag/CSRF/JSON shape; card states (off, signed-out, signed-in without address, with pending
code, confirmed with last mail); account + privacy copy; the address never appears on any page but the owner's
/connect; a CDP layout check of the card at 1440 and 390 (no horizontal overflow, the `<code>` wraps).

### Task 5: infrastructure script (no AWS calls in tests)

**Files:** create `deploy/aws/inbound.py` (idempotent, AWS CLI via subprocess like `deploy/aws/cloudfront.py`,
`--profile portfolio --region ap-south-1`, `--dry-run` prints the plan): S3 bucket (block public access, SSE-S3,
ownership enforced, lifecycle 1 day on `incoming/`, bucket policy for `ses.amazonaws.com` PutObject with
`aws:SourceAccount=788575282739` and `aws:SourceArn` of the receipt rule), SES identity `alerts.joblens.club` with
BYODKIM (selector `jl1`, private key read from `~/.hermes/secrets/joblens-inbound/dkim-private.pem`, never printed),
receipt rule set: if a rule set is active, add rule `joblens-alerts` to it, else create `joblens-inbound` and activate
it; rule: recipients `alerts.joblens.club`, ScanEnabled, TlsPolicy Optional, action S3 to the bucket/`incoming/`;
IAM inline policy `joblens-alerts-inbox` on role `joblens-ec2-role` (s3:ListBucket with prefix condition `incoming/*`,
s3:GetObject + s3:DeleteObject on `bucket/incoming/*`) and inline policy `joblens-ses-read` on user
`joblens-deployer` (ses:Describe*, ses:Get*, ses:List* read-only for checks). `--check` mode: verifies each piece and
DNS (`dig MX alerts.joblens.club`, TXT `jl1._domainkey.alerts.joblens.club`) and prints a table. Document in
`docs/aws.md` (new section "Alerts inbox").
**Tests:** unit tests of the policy JSON builders (exact resources, no wildcard bucket) and of the plan in
`--dry-run` with a fake runner.

### Task 6: docs + decision record

`docs/user-sync.md` (new section "Forwarding address"), `docs/accounts.md` (Gmail connect off, forwarding instead),
`docs/DECISIONS.md` DR-030 "Alerts arrive at a per-user forwarding address (SES -> S3 -> poller)" with the rulings
from the ledger, `docs/superpowers/specs/...` status line "built". No test.

### Ship (driver, after the whole-branch review is clean)

1. `make check` green on the branch; whole-branch review (fresh Opus subagent, read-only) -> one fix pass.
2. Merge (ff-only) into main in `/home/opc/projects/joblens`, push, `make deploy REF=<sha>` with
   `JOBLENS_ALERTS_INBOX` still OFF (code ships dark). New timer ships disabled: `ssh joblens-prod 'sudo systemctl
   enable --now joblens-alertsinbox.timer'` only after infrastructure exists.
3. Infrastructure: needs the owner's AWS sign-in (`aws --profile portfolio sts get-caller-identity` must work) and
   the DNS records (`dig +short MX alerts.joblens.club @8.8.8.8` = `10 inbound-smtp.ap-south-1.amazonaws.com.`, TXT
   `jl1._domainkey.alerts.joblens.club` = the public key). If either is missing, send ONE Telegram message saying
   exactly what is missing and keep checking every run (do not spam: the gate's NEEDS_OWNER state handles it).
4. When both exist: `python3 deploy/aws/inbound.py` then `--check` all green; add `JOBLENS_ALERTS_INBOX=1` to
   `~/.hermes/.env`, add the key to `envsync.COPY` (commit, deploy) and run `joblens.ops.envpush`; enable the timer.
5. Live check (no mail is ever sent as the owner, and nothing outbound is set up): (a) MX, DKIM and the SES identity
   green in `deploy/aws/inbound.py --check`; (b) create a fictional test user + inbox on prod with a one-off script,
   `aws s3 cp` an SES-shaped fictional forwarded alert addressed to that inbox into `incoming/`, wait for the timer,
   confirm the jobs appear for that user and the object is gone, then delete the test user (Delete my data path);
   (c) the owner's own Gmail session, which the final Telegram report asks for in 3 short steps (open /connect, get
   the address, add it as a forwarding address in Gmail + the filter).
6. Finish: ledger `ALERTS INBOX DONE <sha>`, Telegram report (plain, at most 15 lines), pause the driver job and the
   progress ping.
