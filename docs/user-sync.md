# User-side sync: job-alert emails and "paste a job URL" (P6)

DR-001 option B: JobLens never logs in to a job platform. Per-user jobs come from what the user already has: the
job-alert emails the platforms send them (Gmail sync, or a manual import), the browser extension, and pasted links.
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
