# User-side sync: job-alert emails and "paste a job URL" (P6)

DR-001 option B: JobLens never logs in to a job platform. Per-user jobs come from what the user already has: the
job-alert emails the platforms send them (a personal forwarding address, section 4, or a manual import; the old
Gmail sync is off, DR-029), the browser extension, and pasted links.
Every channel ends in `joblens.userjobs.store.add_user_job`, which links the user to the open public job when the
canonical URL is already indexed and otherwise stores a private job row only that owner can see.

## 1. Job-alert email parsers

Code: `joblens/alerts/parse.py`. Public API, also used by the Gmail sync:

```python
from joblens.alerts.parse import parse_alert_email
parse_alert_email(raw: bytes | str) -> AlertParse(platform: str | None, jobs: list[RawJob])
```

`raw` is a whole RFC 822 message (`.eml`, Gmail `format=raw`) or pasted email HTML/text without headers. The
stdlib `email` package decodes MIME multipart, quoted-printable, base64 and charsets. `platform` is `None` (and
`jobs` is empty) for anything that is not a job alert from a known sender.

### How it works (deterministic, no LLM, no network)

1. **Platform**: the From address domain. For forwarded or pasted emails it falls back to the domain that most
   job links point to.
2. **Links**: each `href` is unwrapped first. Tracking redirects that carry the target in a query parameter
   (`url=`, `u=`, `q=`, `dest=`, `redirect=`, ...) are followed for up to 4 levels, including doubly encoded
   targets, Google and Outlook redirects and the platforms' own click trackers. The unwrapped URL is then matched
   against the platform's job-URL pattern. **Only a link that matches a pattern with a job id counts as a job.**
   Unsubscribe, "see all jobs", settings, search and help links can never become jobs.
3. **HTML cards**: links are grouped by job id, because the logo, title and Apply button often all point to the same
   job. A job's card is the largest element around its links that holds no link to any other job. The card's text
   lines are sorted into:
   - salary (₹, $, LPA, Lacs, "/yr", "est.", ...);
   - posted ("2 days ago", "24h", "30d+", "Just now");
   - experience ("5-8 Yrs");
   - noise ("Easy Apply", "Promoted", "Actively recruiting", ratings, review counts, alumni lines, "Not disclosed").

   Mixed meta rows such as `2-5 Yrs | Mumbai` or `Remote (India) • Full-time` are split first. Then:
   - the title is the first real link text;
   - `Company · Location` lines are split when the right half is a place;
   - otherwise the first remaining line is the company and the first place-like line is the location (checked with
     `joblens.ingest.geo`; taglines and description snippets are skipped).

   iimjobs and hirist put the company in the title ("Company - Title (8-12 yrs)"), and it is split out.
4. **Text parts**: these are used when there is no HTML part, or when the HTML part produced nothing. The card is
   the last blank-line-delimited paragraph before each job URL, so headings and intros are left out.
5. **Output per job** (a `RawJob`):

   | Field | Value |
   |---|---|
   | `external_id` | `"<platform>:<job id>"` |
   | `apply_url` = `source_url` | the clean canonical job URL, with tracking parameters stripped |
   | `salary_raw` | the salary text |
   | `extra["posted_text"]` | the posted text as shown |
   | `extra["experience_text"]` | the experience text |
   | `posted_at` | set when the posted text is relative and the email has a Date header |

   Jobs are de-duplicated by job id. A job without a company keeps `company_name = ""`, and the import skips it,
   because a job row needs a company.

### Senders

| Platform | Detected from | Job URL pattern (id kept) | Canonical URL |
|---|---|---|---|
| LinkedIn | linkedin.com (jobalerts-noreply@) | `/jobs/view/<id>`, `/comm/jobs/view/<slug>-<id>`, `?currentJobId=` | `https://www.linkedin.com/jobs/view/<id>/` |
| Naukri | naukri.com, naukrimail.com | `/job-listings-<slug>-<id>` (often behind `click.naukri.com/...?url=`) | `https://www.naukri.com/job-listings-<slug>-<id>` |
| Indeed | indeed.com, indeedemail.com, regional hosts | `jk=` / `vjk=` on `/rc/clk`, `/viewjob`, `/pagead/clk` | `https://<host>/viewjob?jk=<jk>` |
| Glassdoor | glassdoor.com / .co.in / .co.uk | `jl=` or `jobListingId=` | `https://www.glassdoor.<tld>/job-listing/j?jl=<id>` |
| Wellfound (AngelList) | wellfound.com, angel.co | `/jobs/<id>-<slug>` | `https://wellfound.com/jobs/<id>-<slug>` |
| Instahyre | instahyre.com | `/job-<id>-<slug>/` | `https://www.instahyre.com/job-<id>-<slug>/` |
| foundit (Monster India) | foundit.in, monsterindia.com | `/job/<slug>-<id>`, `?jobId=` | `https://www.foundit.in/job/<slug>-<id>` |
| iimjobs / hirist | iimjobs.com, hirist.tech | `/j/<slug>-<id>.html` | same, without parameters |
| Cutshort | cutshort.io | `/job/<slug>-<id>` | same, without parameters |

### Fixtures and accuracy

The fixtures are in `tests/fixtures/alerts/`. Each `.eml` has a `.json` expectation, and
`make_fixtures.py` regenerates them. All of them are synthetic: the companies, job ids and tracking tokens are
fictional, and every message carries `X-Fixture: fictional`. Their layouts follow the public structure of each
sender's alerts; they were not copied from any inbox, and no real inbox was read.

| Fixture | Layout | Encoding |
|---|---|---|
| linkedin_cards | HTML table cards with `Company · Location` lines, logo and title links, plus a text part | quoted-printable |
| linkedin_text | text-only alert, `View job:` lines and `----` separators | base64 |
| linkedin_stacked | div cards, company and place on separate lines, salary, links behind `linkedin.com/redir/redirect?url=` | base64 |
| naukri_jobalert | table cards behind a click tracker, rating/reviews, experience, salary, multi-city, "Just Now" | quoted-printable |
| naukri_recommended | company above the title, `exp \| location` row, Apply buttons | base64 |
| indeed_alert | title, company, location, salary, "Easily apply", snippet, posted | quoted-printable |
| glassdoor_alert | company with a rating above the title, both URL shapes, "(Employer est.)", 24h / 3d / 30d+ | base64 |
| wellfound_digest | company link, tagline, title, salary and equity, `Remote (India) • Full-time` | quoted-printable |
| instahyre_opportunities | company above the title, a 📍 location, experience | base64 |
| foundit_alert | h3 title, "Not Specified" salary, "Posted 2 days ago" | quoted-printable |
| iimjobs_mailer | company and experience inside the title | quoted-printable |
| non_alert_newsletter, non_alert_linkedin_notification | not alerts: platform `None`, zero jobs | QP / base64 |
| holdout_* | written after tuning, with hand-written expectations (see below) | mixed |

`tests/test_alerts.py::test_field_accuracy_report` (run with `-s`) prints the field accuracy for every sender over
the committed set, and the test fails on anything below 100%:

| Sender | Jobs | Title | Company | Location | URL |
|---|---:|---:|---:|---:|---:|
| LinkedIn (4 fixtures) | 11 | 11/11 | 11/11 | 11/11 | 11/11 |
| Naukri (2) | 5 | 5/5 | 5/5 | 5/5 | 5/5 |
| Indeed (2) | 4 | 4/4 | 4/4 | 4/4 | 4/4 |
| Glassdoor | 3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Wellfound | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| Instahyre | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| foundit | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| iimjobs | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| Cutshort (hold-out) | 2 | 2/2 | 2/2 | 2/2 | 2/2 |

**Read this honestly.** The same person wrote both the fixtures and the parser, so 100% on the tuned set says
little about real emails. The better signal is the **hold-out set**: three fixtures written after tuning, with
expectations written by hand before the parser ever ran on them.
- `holdout_linkedin_forwarded`: a LinkedIn alert forwarded from Gmail, with Google redirect links and "Promoted"
  and alumni lines.
- `holdout_indeed_text`: a text-only Indeed alert.
- `holdout_cutshort`: Cutshort, a sender that had no fixture before this.

The first run on the hold-outs, before any fix:

| Hold-out | Title | Company | Location | URL | Cause |
|---|---:|---:|---:|---:|---|
| LinkedIn forwarded | 2/2 | 2/2 | 2/2 | 2/2 | |
| Indeed text-only | 1/2 | 2/2 | 2/2 | 2/2 | The first card took the email's heading line as its title |
| Cutshort | 0/2 | 0/2 | 0/2 | 0/2 | The URL pattern rejected the mixed-case slugs Cutshort uses |
| **Total** | 15/24 field values (62.5%) | | | | |

Both causes were fixed:
- text cards now use only the last paragraph before the URL;
- Cutshort slugs are matched case-insensitively.

The hold-outs now pass, and they stay in the suite as regression tests. Expect real-world accuracy to land between
these two numbers until real alert emails can be checked with the owners' consent.

## 2. `POST /api/alerts/import`

Code: `joblens/alerts/api.py`. It needs a `jl_sid` session; guests are allowed.

- Request: a multipart field `file` (.eml / .txt / .html, at most 2 MB), or JSON `{"raw": "<email source or text>"}`.
- 200: `{"platform", "seen", "added", "jobs": [{"job_id", "title", "company", "location", "url", "public"}]}`.
  `added` counts the jobs newly linked to this owner, so importing the same email again adds 0.
- Errors:
  - 401 `{"error": "no_session"}`
  - 413 `too_large`
  - 400 / 415 `bad_request`
  - 422 `{"error": "unrecognized_alert"}`
- Each job is stored with `add_user_job(via="gmail", platform=<sender>, external_ref=<platform job id>)`, and
  the import is recorded as a `sync_runs` row (via `gmail`, the platform, seen/new counts).
- **Nothing of the email is stored beyond the parsed job fields**: no body, no headers, no other links. The test
  checks this against the fixture's preheader and footer text.

## 3. Paste a job URL: `POST /api/paste`

Code: `joblens/paste/{api,extract,fetch}.py`. It needs a `jl_sid` session; guests are allowed.

- Request: JSON `{"url": "...", "profile_id": optional int}`.
- 200: `{"job_id", "created", "public", "title", "company", "location", "url", "method", "match", "ms"}`.
- 422: `{"error": "unsupported_url" | "blocked_host" | "fetch_failed" | "no_job_found", "detail": "..."}`.
- 401: `no_session`.
- 400: `bad_request`.

### Flow

1. **URL check** (`fetch.check_url`):
   - http or https only;
   - ports 80, 443, 8080 or 8443;
   - no credentials in the URL;
   - `localhost`, `*.internal`, `*.local` and single-label hosts are refused;
   - IP literals must be public.
2. **Index first**: if an open public job already has this canonical URL, the user is linked to it with
   `method: "index"` and **nothing is fetched**. The URL is also tried as the platform's clean job URL and without
   a trailing `/apply` or `/application`. This covers LinkedIn jobs the guest connector already indexed (LinkedIn
   is never contacted) and Workable `/j/<code>` links.
3. **Platforms that block server fetches** (DR-010) get `unsupported_url` with the detail "use the browser
   extension or import the alert email". This applies to Naukri, Indeed, Glassdoor, Wellfound, Instahyre, foundit,
   iimjobs, hirist and Cutshort; none of them is scraped. LinkedIn gets the same answer with a LinkedIn-specific
   hint: `joblens/ingest/sources/linkedin_guest.py` only has a search path, with no single-job path behind its
   shared budget (1 request per 4 s, 400 a day, shared with any other LinkedIn guest traffic from the host IP), so none is attempted.
4. **ATS public APIs**. Each vendor's JSON goes through the ingest connector's own `fetch()` via a canned client,
   so the field mapping is identical to ingest and the connectors stay unchanged:

   | Method | Pasted URL | API called |
   |---|---|---|
   | greenhouse | `boards.greenhouse.io/<slug>/jobs/<id>` (also job-boards, eu, `embed/job_app?for=&token=`) | `boards-api.greenhouse.io/v1/boards/<slug>/jobs/<id>` |
   | lever | `jobs(.eu).lever.co/<slug>/<uuid>` | `api(.eu).lever.co/v0/postings/<slug>/<uuid>?mode=json` |
   | ashby | `jobs.ashbyhq.com/<slug>/<uuid>` | the board API, filtered to the job (3 MB cap) |
   | workable | `apply.workable.com/<slug>/j/<code>` | the widget API, filtered to the job |
   | smartrecruiters | `jobs.smartrecruiters.com/<Company>/<id>` | `api.smartrecruiters.com/v1/companies/<c>/postings/<id>`, with the jobAd sections as the description |
   | recruitee | `<slug>.recruitee.com/o/<offer>` | `/api/offers/<offer>` |
   | workday | `<tenant>.wdN.myworkdayjobs.com/[locale/]<site>/job/...` | the cxs job endpoint (`workday.clean_company`, `posted_on_to_iso`) |

   If the API doesn't know the job, the page itself is tried next.
5. **Generic pages**: the first choice is a schema.org `JobPosting` in JSON-LD. The parser handles:
   - `@graph`, top-level arrays, `ItemList` / `mainEntity` nesting, `@type` given as a list or with a schema prefix;
   - CDATA and comment wrappers, trailing commas;
   - entity-escaped HTML descriptions;
   - `jobLocation` as a Place, a list or a string; `addressCountry` as a string or a Country object;
   - `jobLocationType: TELECOMMUTE` together with `applicantLocationRequirements`, which gives "Remote (India)";
   - `baseSalary` / `estimatedSalary` as a MonetaryAmount with min/max or a single value and `unitText`;
   - `datePosted` (date-only values become midnight UTC), `employmentType`, `identifier`, `validThrough`;
   - `hiringOrganization` as an object or a string.

   A listing page with several postings is not treated as one job, unless one posting's `url` is the pasted URL.
   When there is no JSON-LD, the **OpenGraph / `<title>` fallback** runs only when the page clearly is one job:
   - the URL path looks like a job (`/jobs/`, `/careers/`, `/positions/`, `?gh_jid=`, ...);
   - the page has an "Apply" control or `og:type` mentions job;
   - the title is not a listing title.

   Anything else gets `no_job_found`.
6. **Store**: `add_user_job(via="paste", platform=<ATS name or "web">, external_ref=<pasted URL>)`.
7. **Score**: with a `profile_id` that the session owns, the Stage 2 score is computed from
   `joblens.match.score.build_context` + `score_job`. The title similarity comes from the feed's query embedder
   (`norm_title` cosine for each target title), falling back to token overlap. The result is
   `match: {score, components, evidence}`; a profile the session doesn't own gives `match: null`.

### SSRF and politeness rules (`joblens/paste/fetch.py`)

- Every hop's host is resolved, and **every** returned address must be public (`ipaddress.is_global`, not
  multicast, not reserved). Refused as `blocked_host`:
  - loopback, RFC 1918, link-local (including 169.254.169.254, the metadata service), CGNAT 100.64/10, unique-local
    and link-local IPv6;
  - IPv4-mapped or 6to4-wrapped private addresses, and Teredo.
- Redirects are followed by hand (at most 5), and each target is checked again. A redirect to a private host or to
  the metadata IP is refused before any request is sent to it.
- **DNS rebinding**: the real connection goes through a guarded httpcore network backend. It resolves again,
  re-checks, and connects to the checked IP, so a DNS answer that flips between the check and the connect still
  can't reach an internal address. TLS still verifies the certificate against the hostname, through SNI.
- Limits:
  - 10 s per fetch, covering every hop and the body;
  - 3 MB body cap, applied to the decompressed size;
  - about 22 s for the whole request (the contract allows 25 s);
  - environment proxies are ignored.
- The User-Agent is the ingest client's: `joblens.ingest.http.BOT_UA`.
- **Per-host spacing**: requests to one host start at least 2 s apart across all users of the process. A request
  that would have to wait more than 4 s fails fast with `fetch_failed` ("try again in a few seconds") instead of
  queueing. Because the spacing is per host, all pastes share the vendor API hosts' schedule (for example
  `boards-api.greenhouse.io`).

### Tests and live check

- `tests/test_paste.py`: route classification, blocked platforms, 15 `check_url` refusals, `ip_allowed`, 10 fetcher
  refusals (private DNS answers, rebinding, redirect to private or metadata, redirect loop, 3 MB cap, NXDOMAIN),
  the connect-time re-check, spacing, JSON-LD / OpenGraph / listing parsing, and the API (Greenhouse/Lever via
  mocked JSON, index links, idempotency, errors, profile scoring). It runs on synthetic fixtures in
  `tests/fixtures/paste/` behind `httpx.MockTransport` and a fake resolver, with no network.
- Live (2026-10-30, scratch DB server; URLs taken read-only from the live DB). Each call made a single API request,
  in 0.3 to 4 s:

  | Method | Pasted job | Result |
  |---|---|---|
  | greenhouse | Myriad360 and Able | 200 |
  | lever | Agiloft and Airalo | 200 |
  | ashby | 0g Labs | 200 |
  | smartrecruiters | Avery Dennison | 200 |
  | recruitee | 12Build | 200 |
  | workday | Absa Bank Kenya PLC | 200 |
  | LinkedIn | a LinkedIn job URL | `unsupported_url` |
  | metadata IP | `169.254.169.254` | `blocked_host` |
  | localhost | `localhost:8743` | `blocked_host` |
  | Workable | an `apply.workable.com/j/<code>` URL that isn't indexed | `no_job_found` |

### Known gaps

- Workable `apply.workable.com/j/<code>` links carry no account slug, so the widget API can't be called. They
  work only when the job is already indexed (`method: "index"`); otherwise the page is a client-side app with no
  JSON-LD, so the answer is `no_job_found`.
- Single-page career sites that render the job with JavaScript and have no JSON-LD in the HTML get `no_job_found`;
  there is no headless browser.
- Per-host spacing is per process, which is enough for the single API process; it is not shared through SQLite.
- The alert parsers are tuned on synthetic layouts. Real alert templates change; the hold-out numbers above are the
  honest estimate. A template change shows up as `unrecognized_alert` (422) on import, or as runs with no new
  jobs in `sync_runs`.

## 4. Forwarding address

DR-030. Each signed-in user can turn on a private address, `<local_part>@alerts.joblens.club`, on /connect. One Gmail
filter forwards the job alerts they already receive to it, and the jobs land in their feed with `via = 'email'`.
JobLens never asks Google for Gmail access. Spec: `docs/superpowers/specs/2026-11-06-alert-forwarding-inbox-design.md`.

Code:
- `joblens/alerts/inbox.py`: the `alert_inboxes` store (migration 0021).
- `joblens/alerts/inbound.py`: `process_message`, which decides what one mail may do.
- `joblens/alerts/poller.py`: the S3 poller and `joblens alerts poll-inbox`.
- `joblens/alerts/inbox_api.py`: the web routes and the /connect card.
- `deploy/aws/inbound.py`: the infrastructure.

The whole feature is behind `JOBLENS_ALERTS_INBOX` (default off, blank = off). While it is off the routes answer
404, the card shows the DR-029 "Coming soon" copy and `poll-inbox` exits at once.

### How it works, end to end

1. **The user turns it on.** /connect calls `POST /api/alerts/inbox`, which makes a 10-character random local part
   (`secrets.choice` over `abcdefghijkmnpqrstuvwxyz23456789`, about 50 bits). The card shows the address with a Copy
   button and three Gmail steps:
   - add the address as a forwarding address;
   - confirm Gmail's request;
   - create a filter with the search in `inbox_api.FILTER_QUERY`, set to "Forward it to" the address.
2. **SES receives the mail.** The MX of `alerts.joblens.club` is `10 inbound-smtp.ap-south-1.amazonaws.com`. The
   receipt rule `joblens-alerts`, in the active rule set `joblens-inbound`, runs the spam and virus scan. It then
   stores the raw message in `s3://joblens-inbound-788575282739/incoming/`. The bucket has a 1-day lifecycle on that
   prefix, so no mail outlives a stuck poller by more than a day. The domain signs with BYODKIM (selector `jl1`).
3. **The poller picks it up.** `joblens-alertsinbox.timer` runs `joblens alerts poll-inbox` every minute on EC2
   (`joblens-alertsinbox.service`, `User=joblens`, 300 MB memory cap). The deploy installs the timer, but only the
   ship step enables it. One run:
   - lists `incoming/` oldest first, up to `--max` objects;
   - deletes any object over 2 MB unread;
   - reads each other object and takes its recipient from SES's own `Received` line, the one in SES's block (see
     the trust model). Only the `for <addr>` after `by inbound-smtp.<region>.amazonaws.com` counts, so text the
     sending server put earlier in that line (its HELO name) never picks the inbox. Only when SES's block has no
     `for` after `by inbound-smtp...` (no such line, or one without a `for` there) does it fall back to
     `X-Forwarded-To`, `Delivered-To`, `To` and `Cc`, in that order. Only an exact match of the alerts domain
     counts;
   - hands the message to `inbound.process_message`;
   - deletes the object, whether its mail was used or rejected. The exception is a `retry` answer (see step 4):
     that object stays for the next run.
4. **`process_message` decides.** Its checks run in order, and the first that fails names the reason:

   | # | Reason | What fails the check |
   |---|---|---|
   | 1 | `too_large` | The message is over 2 MB. |
   | 2 | `unknown_recipient` | No live inbox matches the recipient (unknown, malformed or turned off). |
   | 3 | `ses_verdict` | SES's spam or virus verdict is missing, or is not PASS or GRAY. |
   | 4 | `bad_message` | The mail has no single From address, or no text part. |
   | 5 | (confirmation step) | Mail from Gmail's confirmation sender. It is rejected as `already_confirmed` when the inbox already has a confirmed mailbox, as `bad_confirmation` when the subject is not Gmail's `(#<digits>) Gmail Forwarding Confirmation - Receive Mail from <address>`, and as `not_an_alert` when it lacks SES's DKIM pass for google.com. |
   | 6 | `not_confirmed` | The inbox has no confirmed mailbox yet. |
   | 7 | `not_confirmed_mailbox` | The forwarding stamp is missing or names a different mailbox. |
   | 8 | `not_an_alert` | DKIM did not pass for the From domain, or the sender is not a known alert sender. |
   | 9 | `over_quota` | The inbox has already taken 200 messages today (UTC). |
   | 10 | `no_jobs` | The parser found no jobs for the signed sender's platform. |
   | - | `error` | Anything unexpected that is not a database failure, such as a value the job normaliser rejects or an `IntegrityError`. The object is deleted and counted, so a poison message is not retried every minute. |

   Besides `jobs`, `confirmation` and `rejected`, `process_message` can answer `retry` (reason `error`). It does so
   when the database failed rather than the message: a `sqlite3.OperationalError` or `sqlite3.DatabaseError` (such
   as "database is locked"), but never an `IntegrityError`, wherever it happens: in the recipient lookup, before
   or inside the jobs transaction, or while recording a confirmation. The poller keeps that object, as it does after
   a failed read (see Quotas and limits).

   Step 5 handles mail from `forwarding-noreply@google.com` with a DKIM pass for google.com. Its code, its
   `https://mail-settings.google.com/mail/vf-...` link (Fernet-encrypted) and the mailbox that asked are stored as
   pending. A newer request replaces an older one, and a mailbox that is already confirmed is never overwritten.
5. **The jobs are stored.** If every check passes, one transaction re-reads the inbox (it must still be live and have
   the same confirmed mailbox) and takes one message of the day's quota (`over_quota` if another run took the last
   one). The quota is taken inside this transaction, so a message that comes back `retry` never uses quota. The
   transaction then adds each job that has a title and a company with `add_user_job_in_tx(via="email")`, writes one
   `sync_runs` row (via `email`) and updates the inbox counters (`last_mail_at`, `last_platform`, `last_seen`,
   `last_new`). The same message processed twice adds nothing the second time. In the feed these jobs carry the same
   badge as Gmail alerts, "From your <platform> alert", and their source reads "Your alerts".
6. **The user confirms.** The card polls `GET /api/alerts/inbox` every 10 s for up to 10 minutes while it waits for
   the confirmation. It then shows:
   - the code;
   - "Requested by <mailbox>";
   - Google's link, only if it is `https://`;
   - an "I've confirmed it" button.

   The button sends the mailbox the card showed. If a newer request arrived in the meantime, the answer is 409
   `changed`, and the card shows the newer request instead. JobLens never opens Google's link itself.

### Trust model: who can add jobs to a feed

Only mail that passes all of these checks adds jobs:
- **SES's own headers.** Only headers in the block SES prepends, above the topmost `X-SES-RECEIPT`, count:
  `Return-Path`, SES's `Received`, its `Authentication-Results` and the spam and virus verdicts. The block must start
  with `Return-Path`, hold SES's `Received` and use one line ending throughout (all CRLF, or all LF with no CR). A
  bare CR or LF, or a mix, means there is no block at all. Anything the sender wrote lower down, including a fake
  `Authentication-Results` naming amazonses.com, is ignored. SES's `Authentication-Results` is read raw, without
  RFC 2047 decoding. It echoes values the sending server chose (the envelope sender and the HELO name), so all of
  its results (DKIM pass and stamp) are void unless:
  - every clause head is one of `spf`, `client-ip`, `envelope-from`, `helo`, `dkim` and `dmarc`, and none is
    repeated except `dkim`;
  - it has exactly one `spf=` clause and one or more `dkim=` clauses, all next to each other (a sender that
    signs twice, such as an ESP adding its own signature, gets one `dkim=` clause per signature);
  - `dmarc=` appears at most once and, if present, is the last clause;
  - every `header.i` is `<local>@<domain>` (local part `[A-Za-z0-9._+=-]`, may be empty) and every `header.d`
    and `header.from` is a plain domain;
  - every `dkim=` clause is exactly SES's documented shape: `dkim=<result>` and ONE `header.i=@<domain>` or
    `header.d=<domain>` (or `dkim=none` alone), separated by spaces or a tab, with no comment anywhere in the
    clause or right after its value, and no fold inside it. A third token (`header.s`, `header.b`, `policy.*`, a
    second signer), an empty value or a comment voids everything: a sender signing with its own domain and an
    `i=` with spaces (`@google.com header.s=x.evil.example`) would otherwise read as a pass for google.com. A
    signer domain may end in one root dot (`google.com.` is google.com); two dots, a leading dot or an empty
    label is no signer;
  - every `helo=` / `smtp.helo=` value is one clean hostname or an IP literal `[...]`. This is checked on the raw
    text, before comments are dropped: the value must end at `;`, a space or the end of the header, and must
    hold no `(` or `)`;
  - every `helo=` / `smtp.helo=` (in `Authentication-Results` and any `Received-SPF` of the block) equals, ignoring
    case, the HELO in SES's own `Received`, which must start `from <one clean host or IP literal> (`. A HELO with
    spaces or `;` can never be that one token, so a mismatch, or a `Received` of another shape, voids everything;
  - no comment holds `;` or `=`, nests another comment or is left open (SES's own `(spfCheck: ...)` has none
    of these), and no `;` is glued to the text after it (SES writes `; `);
  - it holds no encoded word, quote or backslash.

  A DKIM pass for the From domain is any `dkim=pass` clause whose `header.i` or `header.d` domain is that
  domain or a parent of it.
- **DKIM pass for the From domain.** The From domain (or a parent of it) needs SES's `dkim=pass` and must be a known
  alert sender (`parse.platform_for_host`). SPF never counts for an alert: forwarding breaks SPF anyway, and SPF says
  nothing about who wrote the mail.
- **Gmail's forwarding stamp.** Gmail's auto-forward sets the envelope sender to `<user>+caf_=<...>@<domain>`, and
  this becomes the stamp `user@domain`. It counts only when SES's own header reports `spf=pass` for that exact sender
  and it matches SES's `Return-Path`. Two shapes of that header are accepted:
  - `spf=pass ... smtp.mailfrom=<sender>`;
  - AWS's documented shape, `spf=pass client-ip=<ip>; envelope-from=<sender>; helo=<host>`.

  The stamp must also equal the inbox's confirmed mailbox (case-insensitive; Gmail's dots are not normalised).
  `X-Forwarded-For` is a plain header and is never used. A replayed genuine LinkedIn alert sent from any other server
  therefore fails as `not_confirmed_mailbox`.
- **Confirmation first.** No job mail is accepted before the user confirms a mailbox. The address alone is not
  enough.
- **Gmail's confirmation needs DKIM and DMARC.** A forwarding confirmation (From `forwarding-noreply@google.com`)
  is recorded only when SES's own header holds a DKIM pass for google.com AND exactly one
  `dmarc=pass header.from=google.com` (any other result, another domain or no dmarc clause: `not_an_alert`). DMARC
  aligns on the signer's `d=`, not `i=`, and google.com publishes `p=reject`, so genuine mail always has it. The
  parser was checked against the real SES header shape of two public samples (2024 and 2025, Gmail sender):
  `Authentication-Results: amazonses.com;` folded after every clause, `spf=pass (spfCheck: ...) client-ip=...;
  envelope-from=...; helo=...;`, `dkim=pass header.i=@<d>;`, `dmarc=pass header.from=<d>;`, then `X-SES-RECEIPT`
  and `X-SES-DKIM-SIGNATURE` (fixtures `*_real2024` / `*_real2025`).

In v1, only Gmail's automatic forwarding works. Outlook or Yahoo rules and a hand-clicked Forward send the mail as the
user, so the original DKIM signature no longer proves who sent it.

### Quotas and limits

- 200 messages per inbox per UTC day (`inbox.DAILY_LIMIT`). Mail beyond that is deleted, and one warning is logged
  per inbox per day and run.
- Objects over 2 MB are deleted unread.
- An object the poller cannot read stays for the next run, and so does one that `process_message` answers `retry`
  (a database failure, see step 4). Either is retried every minute. Once it is more than 6 hours old (S3's
  LastModified) and fails again, it is dropped and counted as `errors_dropped`. Any other exception rejects the
  mail as `error`, and the object is deleted.
- The web routes allow 30 POST or DELETE requests per hour per client on `/api/alerts/inbox(/confirmed)`
  (`security.LIMITS`, "alerts_inbox"). Every Turn off followed by Turn on creates a new address row.
- No bounces. Mail to an unknown or turned-off address is accepted by SES and deleted unread. This is why the card
  tells a user who turns the address off to remove the Gmail filter too. Turning it on again gives a new address, so
  a forgotten filter never starts feeding the feed again.

### Privacy

- The address is a secret. It appears only in its owner's JSON and on its owner's /connect page, never in a log
  line, an analytics property or an exception text. Logs carry the inbox id.
- Google's confirmation link is encrypted at rest with `JOBLENS_SECRET_KEY`. Without the key, the card shows the code
  with no link.
- Raw mail is never stored in the database, never logged and never sent to analytics. Only the parsed job fields
  and counters are kept. The S3 object is deleted after processing, and the 1-day lifecycle is the backstop.
- Analytics events carry no address:
  - `alerts_inbox_created`, `alerts_inbox_confirmed` and `alerts_inbox_disabled` have no properties.
  - `alerts_forwarded` carries `{platform, seen, added}`.
  - `alerts_inbox_rejected` carries `{reason}`.
- `alert_inboxes` is not synced to Supabase. The address is a secret, and an inbox is cheap to recreate. After a
  restore, the user gets a new address and updates the Gmail filter.
- Delete my data removes every inbox row, turned-off ones included, and the jobs they brought in. The /delete page
  names the live address before deletion.

### Operations

- `joblens alerts poll-inbox --dry-run` only lists `incoming/`. It reads, processes and deletes nothing, and prints the
  count. Without `--dry-run` it does one real run. Either way it prints one JSON line and appends it to
  `logs/alertsinbox.jsonl`. The line has counts only (listed, processed, jobs, confirmations, rejected_by_reason,
  errors, errors_dropped), never an S3 key or an address. `ok` is false when the run failed or left any object
  behind (`errors` > 0). The exit code is 1 only when the run itself failed; that line's `error` field holds the
  exception type only.
- `python3 deploy/aws/inbound.py --check` prints one line per piece: the bucket and its policy, the lifecycle, the
  SES identity and its DKIM status, the receipt rule, the active rule set, MX and the `jl1._domainkey` TXT record. It
  exits 0 only when all of them are ok. Without flags the script applies the setup idempotently (profile `joblens`,
  ap-south-1). `--dry-run` shows what it would change.
- The EC2 instance role (`joblens-ec2-role`, inline policy `joblens-alerts-inbox`) may only list, read and delete
  under `incoming/`. App code never creates AWS resources.
- Going live:
  1. Add `JOBLENS_ALERTS_INBOX=1` to `~/.hermes/.env` on the Oracle VM.
  2. Run `python -m joblens.ops.envpush`. The flag is on envpush's EC2 allow-list and is pushed only when the secrets
     file sets it. `JOBLENS_ALERTS_DOMAIN` and `JOBLENS_INBOUND_BUCKET` are not pushed: their code defaults are the
     production values.
  3. On EC2, run `sudo systemctl enable --now joblens-alertsinbox.timer`.

  To turn it off again, remove the flag (or set it to 0) and push. That stops the poller and hides the card. Mail
  that arrives meanwhile expires in S3 after a day.

### Follow-ups (not built in v1)

- **7-day expiry of the pending link.** The spec expires `pending_url_enc` after 7 days. Today it is cleared only on
  confirm and on turn off. The link is shown only to the address's owner.
- **The spec 6.4 alarm.** Nothing alerts when no mail arrives for 7 days or after 3 failed runs. The first live mail
  is watched by hand.
- **Stuck `retry` objects.** A run takes the oldest `--max` (200) objects. If more than that are stuck as `retry`,
  newer mail waits until the stuck ones are dropped after 6 hours.
- **/connect.** The `#gmail-tool` markup is duplicated in the template (once per branch). Two concurrent first
  Turn on requests can both send `alerts_inbox_created`, so the event can count twice.
