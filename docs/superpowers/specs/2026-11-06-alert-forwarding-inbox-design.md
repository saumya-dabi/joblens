# Job alerts by forwarding address (replaces Gmail connect)

Status: built, 2026-11-06, on branch alerts-inbox behind JOBLENS_ALERTS_INBOX (builder check done: 4 questions, answered in sections 6 and 8-9). Decision records: DR-029 (Gmail connect off) and DR-030 (forwarding address, with the build rulings). Owner pick: option B,
"Go for the option B then" (2026-11-06).

## 1. Why

"Connect Gmail alerts" asked Google for `gmail.readonly`, a restricted scope. Until Google verifies the app (review
plus a paid security assessment every year, about $675-$855 and 3-8 weeks), every visitor who tries it sees "Google
hasn't verified this app", and the project can serve only 100 users in its whole lifetime. The owner chose a
different route: each user gets a private JobLens address, sets one Gmail filter that forwards their job-alert
emails there, and those jobs land in their ranked feed. JobLens never asks Google for anything.

The quick fix already shipped on branch `alerts-inbox` (DR-029): the Gmail connect button is off and the /connect card
says "Coming soon: your own JobLens forwarding address".

## 2. Goals, non-goals, anti-goals

Goals
- A signed-in user can get a personal forwarding address on /connect, finish Gmail's one-time forwarding confirmation
  on JobLens itself, set the filter, and see forwarded alert jobs in their feed within about two minutes of the alert
  arriving in their inbox.
- v1 supports Gmail's automatic forwarding (a filter with "Forward it to"). Outlook and Yahoo rules, and a manual
  Forward click in any client, re-send the alert as the user, so its original signature no longer proves who sent
  it; those are a later version (section 9). The card says so instead of waiting forever.
- Same parser as today's manual import (`joblens/alerts/parse.py`, 13 senders); same `user_jobs` rows and badges.
- Privacy promise holds: the raw email is deleted as soon as it is parsed (within minutes), only the job fields are
  kept, and "Delete my data" removes the address, its jobs and any unparsed mail.

Non-goals
- Guest (not signed-in) addresses. Guests are deleted after 24 hours, and a filter pointing at a dead address would
  bounce silently. Guests keep the manual import.
- Backfilling old alerts. Gmail's Forward action only applies to new mail. Old alerts stay a manual import.
- Sending email from JobLens (no outbound SES, no digests).
- A Gmail add-on, IMAP access, or any Google OAuth scope beyond sign-in.

Anti-goals (failure even if it "works")
- Anyone other than the owner of an address can push jobs into that user's feed (spam, a guessed address, a forged
  alert).
- Personal mail that is not a job alert ends up stored (a too-broad filter must not mean JobLens keeps receipts or
  bank mail).
- A broken pipeline fails silently: alerts stop arriving and nobody notices.
- Apex mail for `joblens.club` (Google Workspace MX) breaks.

## 3. Approaches considered (receiving the mail)

| | How | Trade-offs |
| --- | --- | --- |
| **A. SES receipt rule -> S3 -> EC2 poller (chosen)** | MX for `alerts.joblens.club` points at `inbound-smtp.ap-south-1.amazonaws.com`. One receipt rule stores each message in an S3 bucket (`incoming/` prefix, 1-day lifecycle). A systemd timer on EC2 lists the prefix every minute, parses, deletes. | No public endpoint, no new service, mail survives app downtime (S3 holds it), AWS-native in Mumbai, ~$0.10-0.16 per 1,000 mails. Up to ~1 min extra latency. Needs SES receiving + an S3 bucket + IAM (owner's AWS sign-in once). |
| B. SES -> SNS -> HTTPS webhook on the app | Same MX; rule publishes to SNS, which POSTs to a new `/api/inbound` route through CloudFront. | Real-time, but the app must verify SNS signatures, the route bypasses the origin-key lock design, mail is lost while the API is down unless SNS retries hold, and 150 KB SNS limit truncates big alerts. |
| C. Cloudflare Email Routing + Worker | Move DNS for the subdomain to Cloudflare; a Worker POSTs mail to the app. | Free, but splits DNS across two providers (GoDaddy apex + Cloudflare subdomain needs an NS delegation), adds a second platform to operate, same webhook issues as B. |

A is the recommendation: it reuses the AWS account, region and S3 patterns JobLens already runs (nightly backup), and it
keeps every byte of mail inside JobLens's own infrastructure.

## 4. What the user sees

/connect, Gmail job alerts card, signed-in user:
1. "Get my forwarding address" -> shows `k7x2m9qpa4@alerts.joblens.club` with a Copy button. (Guests see "Sign in to
   get your address" and the manual import.)
2. Step list, each with a link that opens the right Gmail page on desktop:
   - Gmail -> Settings -> Forwarding and POP/IMAP -> "Add a forwarding address" -> paste the address.
   - Gmail sends a confirmation to that address. JobLens receives it and shows the confirmation code on this card
     within about a minute ("Your Gmail confirmation code: 123456789"), plus a "Confirm in one click" button that
     opens Google's own confirmation link in a new tab. (Section 6.3 decides whether JobLens clicks it itself.)
   - Create the filter: a prefilled search of every alert sender, "Create filter" -> "Forward it to" the address. The
     card shows the exact search string with a Copy button.
3. Status line: "Waiting for your first alert" -> "Last alert received 2 hours ago: 12 jobs, 3 new".
4. "Turn off" disables the address: mail to it is accepted by AWS and deleted unread (nothing bounces, so the user
   is told to remove the Gmail filter too). "Turn on" again gives a NEW address, so a forgotten filter never
   starts feeding the feed again. The jobs already in the feed stay.
Phone users see the address and a note that Gmail filters can only be created on a computer.

Account page "What we keep": "Your alert forwarding address. Each forwarded email is read and deleted within minutes;
only the jobs in it are kept." Delete my data removes the address and its jobs.

## 5. Data model (SQLite, migration 0021)

`alert_inboxes`: `id`, `user_id` (unique, ON DELETE CASCADE), `local_part` (unique, 10 chars of lowercase base32 from
`secrets`, about 50 bits), `created_at`, `disabled_at`, `last_mail_at`, `last_platform`, `last_seen`, `last_new`,
`pending_confirm_code`, `pending_confirm_url_enc` (Fernet with `JOBLENS_SECRET_KEY`, deleted after 7 days or on
confirm), `pending_confirm_from` (the Gmail address that asked, shown to the user so they know which account it
was).
`user_jobs.via` gains `'email'` (the table's CHECK is rebuilt in the migration, the way 0013 rebuilt users). Badge:
"From your <platform> alert", the same as today's Gmail rows.
`sync_runs` rows per processed message (via `email`, platform, seen/new), as the manual import does today.
Supabase durable copy: not synced (ruling 2026-11-06). `alert_inboxes` is not in `TABLE_ORDER` and has no outbox trigger: the address is a secret and an inbox is cheap to recreate (after a restore the user gets a new address).

## 6. Rules the build must keep

6.1 Who may add jobs to a feed
- Only mail addressed to an existing, enabled `local_part` is processed; anything else is deleted unread.
- The address is a secret (about 50 random bits): never logged, never shown to anyone but its owner, and "Turn off"
  then "Turn on" rotates it. On top of that, mail is tied to the confirmed mailbox: when the user confirms Gmail's
  forwarding request, the Gmail address that asked (`pending_confirm_from`) is stored on the inbox as
  `confirmed_from` (one mailbox per inbox in v1). Gmail auto-forwarding stamps the forwarding mailbox into the
  envelope sender (`<user>+caf_=<inbox>@gmail.com`) and `X-Forwarded-For`; a message whose stamp does not match
  `confirmed_from` is deleted unread (reason `not_confirmed_mailbox`). Before the first confirmation no job mail is
  accepted at all. This needs one real forwarded message to pin the exact header (section 6.4 live check).
- The message must pass SES's DKIM or SPF check for its From domain (SES stamps `Authentication-Results` and the
  receipt verdicts), the spam and virus verdicts must not be FAIL, and the From domain must be a known alert sender
  in `parse.PLATFORMS` (or `forwarding-noreply@google.com` for the confirmation, section 6.3). Everything else is
  deleted unread and counted.
- Rate limit: at most 200 messages per inbox per day; beyond that, delete and record one warning.

6.2 What is kept
- Parse, store jobs through `add_user_job(via="email")`, then delete the S3 object, in that order; a crash between
  the two re-processes the message, which is idempotent (`user_jobs` is unique per owner and job).
- Nothing of the email is logged or stored except the job fields and the counters in section 5. The S3 prefix has a
  1-day lifecycle as a backstop so nothing outlives a stuck poller.

6.3 Gmail's forwarding confirmation
Gmail sends "(#123456789) Gmail Forwarding Confirmation - Receive Mail from you@gmail.com" from
`forwarding-noreply@google.com`, with a confirmation code and a `https://mail-settings.google.com/mail/vf-...` link.
The build stores the code and the encrypted link on the inbox row and shows both on /connect, as section 4 says.
Whether JobLens also opens the link by itself (Readwise Reader does this) is an owner decision; the default in this
design is that it does not, so the user stays the one who approves forwarding of their own mail.

6.4 Operations
- Poller: `joblens alerts poll-inbox` run by `joblens-alertsinbox.timer` every minute on EC2 (instance role reads and
  deletes under `incoming/` only). It prints one JSON line per run (listed, processed, rejected by reason, errors).
- Alarm: if no message has been processed for 7 days while at least one inbox received mail in the 7 days before,
  or if the poller fails 3 runs in a row, the existing SNS topic `joblens-alerts` emails the owner.
- Build order: everything offline first against saved `.eml` fixtures (a Gmail auto-forwarded copy of each fixture
  sender, the confirmation mail, forged and unknown-recipient mail), then one owner session: AWS sign-in + the
  infrastructure script, GoDaddy DNS, then the live check with the owner's own Gmail (add the address, confirm,
  one filter on LinkedIn alerts, wait for the next alert or forward a test LinkedIn alert through the filter).
  The check runs on the owner's real account, so nothing is deleted afterwards; the owner removes the filter only
  if he wants to stop.

## 7. Infrastructure the owner must enable once

These need the owner's AWS root sign-in (`aws login --remote --profile portfolio`, about 2 minutes) or the console,
because the `joblens-deployer` IAM user has no SES rights:
1. SES (ap-south-1): verify the domain identity `alerts.joblens.club` (Easy DKIM: 3 CNAME records), create the rule set
   `joblens-inbound` with one rule: recipients `alerts.joblens.club`, scan on, action S3 to
   `joblens-inbound-788575282739/incoming/`, then make the rule set active.
2. S3 bucket `joblens-inbound-788575282739` (ap-south-1): block public access, SSE-S3, lifecycle 1 day on `incoming/`,
   bucket policy letting `ses.amazonaws.com` put objects with `aws:SourceAccount` = 788575282739.
3. IAM: the instance role `joblens-ec2-role` gets `s3:ListBucket` (prefix `incoming/`), `s3:GetObject` and
   `s3:DeleteObject` on that bucket; `joblens-deployer` gets read-only SES describe rights for checks.
Steps 1-3 can be scripted (`deploy/aws/inbound.py`, idempotent) so the owner only signs in and the agent runs it.
Only one receipt rule set can be active per region: the script first reads the active set (`describe-active-
receipt-rule-set`) and adds the JobLens rule to it if one exists, so it never switches off another project's
rules. (On 2026-11-06 no domain of the owner's points its MX at SES, so there is probably none.)

DNS at GoDaddy (the owner adds them; there is no GoDaddy API key):
- `MX alerts 10 inbound-smtp.ap-south-1.amazonaws.com`
- 3 `CNAME` records from SES Easy DKIM (`<token>._domainkey.alerts` -> `<token>.dkim.amazonses.com`)
The apex `joblens.club` MX (Google Workspace) is untouched.

## 8. Decided by the owner / left to the builder

Decided: forwarding instead of Gmail OAuth (option B); Gmail connect off now (DR-029).
Builder's calls (marked here so the owner can object): approach A (SES -> S3 -> poller); signed-in users only; address
format `<10 random chars>@alerts.joblens.club`; raw mail deleted right after parsing with a 1-day backstop; the
confirmation code is shown, the link is not auto-clicked; 200 messages per inbox per day; Gmail auto-forwarding
only in v1; mail tied to the confirmed Gmail mailbox; no bounces (turned-off addresses delete mail unread) and a
new address on every turn-on.
Open for the owner: see section 9.

## 9. Open questions for the owner

1. Should JobLens confirm Gmail's forwarding request itself (one less step for the user, as Readwise does), or always
   show the code and let the user confirm (this design's default)?
2. Address shape: random (`k7x2m9qpa4@alerts.joblens.club`, this design) or readable (`asha.k7x2@...`), which is
   friendlier but leaks part of the name to anyone who sees a forwarded header?
3. Outlook/Yahoo and hand-forwarded alerts: later version (this design) or v1? v1 support means trusting mail
   because it comes from the user's own confirmed address, which is weaker proof than Gmail's forwarding stamp.
