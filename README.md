# JobLens

**Every job board, one lens.** Upload a resume once. JobLens pulls jobs from public job boards, company career pages
and your own job alerts, then ranks them by fit, with the resume line behind every point of the score.

- Live: https://joblens.club (AWS EC2 Mumbai behind CloudFront and a Vercel rewrite; the old joblens.club
  address 308-redirects here, DR-025, [docs/cutover-runbook.md](docs/cutover-runbook.md))
- Code: https://github.com/saumya-dabi/joblens (MIT)
- Docs index: [docs/README.md](docs/README.md)

## The problem

Job seekers check 5 to 10 boards plus a pile of alert emails. The same role shows up three times, half of it is weeks
old, and "match scores" are numbers nobody explains. Time goes into triage instead of applying early to roles you can
actually win ([docs/PRD.md](docs/PRD.md)).

JobLens is built on three ideas ([docs/BRIEF.md](docs/BRIEF.md)):

1. **One deduplicated index.** Company ATS boards and free job APIs, merged across sources, with every source badge
   kept.
2. **Freshness matters.** The default view only shows jobs posted in the last 45 days, and newer jobs score higher.
3. **Scores you can check.** Every requirement maps to a cited resume line or is marked as a gap. A missing must-have
   caps the score.

## Screenshots

The current design ("the optician's chart", [DESIGN.md](DESIGN.md)), captured on 30 Oct 2026 at 1440 x 900 and
375 x 812 with the `/demo` persona, Alex Rivera, a fictional product manager. No real person's data is shown. The deep
check and fit report are real model output for that fictional resume against a live posting. By then the capture
host's 3 free deep checks for the day were used up, so the top bar reads 0 of 3 and the feed shows the sign-in card.
Every surface at both sizes is in [docs/screenshots/redesign/](docs/screenshots/redesign/).

**Landing.** The eye chart: an example fit with its evidence lines (strong, partial, gap), upload, and live index counts.

<p><img src="docs/screenshots/redesign/landing-desktop.png" width="76%" alt="Landing page on desktop: a dark room with a lit eye chart reading Every job board. One lens. Ranked by lines you wrote, an example 81 high fit for a fictional Senior Data Analyst job with strong, partial and gap evidence rows, Upload your resume and Try with a sample resume buttons, and live index counts"> <img src="docs/screenshots/redesign/landing-mobile.png" width="22%" alt="Landing page on a phone: the same eye chart with the example fit and both buttons above the fold"></p>

**Ranked feed.** Filters, the deep-check bar, and job cards with a match gauge, the posting's skills and freshness.

<p><img src="docs/screenshots/redesign/feed-desktop.png" width="76%" alt="Demo feed on desktop: Your ranked jobs, filters on the left, 618 jobs match, the deep-check bar explaining that today's free checks are used with Google and GitHub sign-in, and job cards scored 92 and 91 with Deep check, Save and Apply buttons"> <img src="docs/screenshots/redesign/feed-mobile.png" width="22%" alt="Demo feed on a phone: compact top bar with the free-check meter, a scrollable section menu with a chevron showing more links, the demo banner and the first job card"></p>

**Job detail.** The deep-check gauge capped at 49 because three must-haves have no line in the resume, the cap
explained in words, the tracker, and the first-pass match score.

<p><img src="docs/screenshots/redesign/job-detail-desktop.png" width="76%" alt="Job detail on desktop for Senior Product Manager I at Smartsheet: apply, full fit report and saved buttons, a gauge reading 49, low fit, capped, with 7 strong, 1 partial and 3 gaps, a red note naming the three unsupported must-haves, and the Track this job panel"> <img src="docs/screenshots/redesign/job-detail-mobile.png" width="22%" alt="Job detail on a phone: title, company, apply and fit report buttons, then the capped gauge"></p>

**JD Fit report.** Every requirement traced to the resume line it cites, or marked as a gap; then the tailored bullets
and gap talking points further down.

<p><img src="docs/screenshots/redesign/fit-report-desktop.png" width="76%" alt="Fit report on desktop: Low fit, capped at 49, with the cap explanation, the start of the requirement to evidence map, and the match score breakdown at the side"> <img src="docs/screenshots/redesign/fit-report-mobile.png" width="22%" alt="Fit report on a phone: the report title and the capped gauge"></p>

## What it does

| Area | What exists | Code |
|---|---|---|
| Index | 14 connectors: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee and Workday (public career-site APIs); Himalayas, The Muse, Arbeitnow, Jobicy and RemoteOK (keyless feeds); USAJobs (switches on when its key exists); LinkedIn guest search (on demand only, rate-capped) | `joblens/ingest/sources/` |
| Ingestion | Polite HTTP client (per-host and per-domain spacing, 429 back-off, 120 s deadline), cross-source dedupe with store-level merge vetoes, closure detection, 45-day visibility, retention, dead-board list, systemd timers | `joblens/ingest/`, `deploy/systemd/` |
| Resume to profile | PDF, DOCX or TXT up to 5 MB, parsed in memory. A rules parser answers at once; an optional free-LLM pass refines it in the background and is merged field by field. Scanned PDFs are rejected (no OCR) | `joblens/profile/` |
| Preferences | Target titles, places, remote, countries, levels, salary floor and currency, job types, industries, dealbreakers, work authorization | `joblens/profile/`, `/p/{id}` |
| Ranked feed | Three-stage ranking (below), filters for posting age, minimum match, remote, level and source; same-company duplicates collapsed | `joblens/match/` |
| Deep check | JD Fit analysis of the top 10, polled from the page, with a per-card fallback reason | `joblens/match/jdfit/`, `joblens/match/rerank_jobs.py` |
| Job detail | Evidence map (must-haves and nice-to-haves: strong, partial or gap, with the cited resume line), Stage 2 breakdown, source badges, original apply link | `joblens/jobs/`, `/jobs/{id}` |
| Save and track | Saved jobs and a tracker (Saved, Applied, Interview, Offer, Rejected), keyboard-operable, no drag-only UI | `joblens/tracker/` |
| Sign-in | Google, GitHub and LinkedIn OAuth with PKCE; a guest session is upgraded in place. Each provider shows "coming soon" until its keys are configured | `joblens/auth/` |
| Your own jobs | Gmail alert sync, alert-email import, a Chrome MV3 extension and paste-a-link (below). Jobs you bring in are private to you | `joblens/alerts/`, `joblens/pairing/`, `joblens/paste/`, `joblens/userjobs/`, `extension/` |
| Delete my data | One click deletes the profile, resume text, saved jobs, tracker, private jobs, cached AI results, sessions and Gmail grant | `DELETE /api/me`, `/delete` |
| Try without a resume | "Try with a sample resume" on the landing page opens a ranked feed for a fictional sample resume (Alex Rivera) in a normal 24 h guest session, with a banner linking to the upload. Parsed once per process, cloned per visitor; `/demo` is disallowed in robots.txt and capped per IP | `joblens/web/demo.py`, `/demo` |
| Launch basics | `/terms`, `/privacy`, `/robots.txt` (with the sitemap line), `/sitemap.xml`, `/favicon.ico`, OpenGraph and Twitter card meta, a 404 page with links back | `joblens/web/router.py` |

Web pages are server-rendered Jinja with HTMX 2.0.4 (vendored), one CSS file and self-hosted fonts, with no build
step ([docs/WEB.md](docs/WEB.md)).

## How ranking works

Code: `joblens/match/`. Full detail: [docs/matching.md](docs/matching.md). Decision: DR-005.

**Stage 1: hybrid retrieval.**
- Hard filters run as a numpy mask over a snapshot of every visible job: open and posted within 45 days, country or
  remote eligibility, job type, seniority within one band, internships only when asked for, salary floor (same
  currency only), dealbreakers.
- BM25 over SQLite FTS5 (title, company, location, description), built from the target titles and skills.
- Dense retrieval with `BAAI/bge-small-en-v1.5` (384-d, local ONNX via fastembed): 0.7 x title similarity +
  0.3 x similarity to a ~500-char body excerpt with company boilerplate skipped. A third "local" channel adds
  nearby jobs in the user's cities.
- Reciprocal rank fusion (`1/(60 + rank)`) of the lists. Every fused candidate is re-read and re-checked against the
  filters, so a stale snapshot can't leak a closed or excluded job.

**Stage 2: deterministic 0-100 match score.** 100 x a weighted sum of components, each 0 to 1 (unknown = 0.5):

| Component | Weight | Measures |
|---|---:|---|
| title | 0.30 | dense title similarity plus token overlap, best target title wins, older resume titles weighted lower |
| skills | 0.25 | profile skills found in the job text, saturating at 8 |
| seniority | 0.15 | level band distance plus required years vs your years |
| location | 0.15 | city > remote > same state > same country > elsewhere |
| freshness | 0.07 | 0.5^(age / 21 days) |
| salary | 0.04 | stated top of range vs your floor, same currency |
| competition | 0.04 | applicant count when a source gives one (none does yet, so it stays neutral) |

Then same-company, same-title postings collapse into one card ("also in N locations"), with at most 2 cards per
company in any 10.

**Stage 3: JD Fit deep check on the top 10.** Ported from the author's earlier open JD Fit Engine project.
- One LLM call extracts 6 to 14 atomic requirements from the job (must or nice). A second judges each one against
  the numbered resume lines as strong, partial or none, citing line ids.
- Deterministic validation never trusts the model. Credit needs a cited line id that exists (rule A), and the cited
  line must share a meaningful token with the requirement (rule B). Otherwise the credit is revoked and the item
  becomes a gap. This is the fabrication guard.
- Score: must-haves weigh 2, nice-to-haves 1; strong 1, partial 0.5, gap 0. One must-have gap caps the score at 69,
  two or more at 49. Bands: High >= 70, Medium 50-69, Low < 50 (`joblens/match/jdfit/engine.py`).
- It runs as a background job: `POST /api/feed/{id}/rerank` returns 202, and the page polls
  `GET /api/feed/{id}/rerank` every 2 s. Three worker threads share a 90 s budget, so every request stays under the
  proxy's 120 s limit.
- Results are cached per (resume hash, job). When the LLM is off, out of quota or past its budget, the card keeps the
  Stage 2 match score and says why. Fallbacks are not cached, so the next poll retries them.

## Bring your own jobs (per-user sync)

The brief asked for "sign-in options for all the platforms" to get each user's jobs. JobLens does this **without ever
logging in to a job platform as you** (DR-001). Every channel ends in `joblens.userjobs.store.add_user_job`, which
links you to the public job when its URL is already indexed, or else stores a private job only you can see.

| Channel | How it works | Docs |
|---|---|---|
| Gmail alert sync | Google OAuth with `gmail.readonly`. A background run lists up to 100 alert emails from the last 30 days from 9 senders (LinkedIn, Naukri, Indeed, Glassdoor, Wellfound, Instahyre, foundit, iimjobs/hirist, Cutshort), parses them in memory and keeps only the job fields and message ids. Bodies are never stored or logged | [docs/accounts.md](docs/accounts.md), [docs/user-sync.md](docs/user-sync.md) |
| Alert import | Upload an `.eml` or paste the email text. Same deterministic parser, guests allowed | [docs/user-sync.md](docs/user-sync.md) |
| Browser extension | "JobLens Sync", Chrome MV3, loaded unpacked. On LinkedIn, Naukri, Indeed, Wellfound or Instahyre pages you are already signed in to, one click sends the visible job cards to JobLens using a one-time pairing code. Permissions: `activeTab`, `scripting`, `storage` and the five job-page hosts; requests omit cookies | [docs/extension.md](docs/extension.md) |
| Paste a link | ATS links go through the same connectors' public APIs; other pages through schema.org `JobPosting` JSON-LD. SSRF-guarded (every DNS answer and redirect hop must be public, re-checked at connect time). Platforms that block server fetches get a pointer to the extension or alert import instead | [docs/user-sync.md](docs/user-sync.md) |

**Why not log in to LinkedIn or Naukri from the server?** DR-001 scored that option 43.0/100, against 81.5 for the
user-side design. It breaks the platforms' terms. Data-centre logins get CAPTCHA and 2FA walls: in spike S1, Naukri's
search API already answered 406 "recaptcha required" and Indeed answered 403 to anonymous server traffic
([spikes/001-source-reachability/](spikes/001-source-reachability/README.md)). And storing other people's platform
passwords is an unacceptable liability for a public app. "Sign in with LinkedIn" is identity only, because LinkedIn's
APIs don't expose job recommendations.

## Design trade-offs

Condensed from [docs/DECISIONS.md](docs/DECISIONS.md). Each option was scored 0-10 on user value (30), $0
feasibility on one VM (25), legal/ToS and privacy risk (20), build effort (15) and differentiation (10); weighted
totals out of 100.

| Decision | Options considered (score) | Choice | Why |
|---|---|---|---|
| DR-001 Per-user sync | Server-side login with user credentials (43.0); extension + Gmail alerts + identity OAuth + paste link (81.5); public listings only (73.5) | Extension + Gmail + OAuth + paste, with public listings as the baseline | Only legitimate way to reach Naukri/Indeed-style jobs; no passwords held |
| DR-002 Stable URL for $0 | Vercel external rewrite to a Cloudflare quick tunnel (85.5); static Vercel frontend + proxied API (78.0); named tunnel, needs an owned domain (66.5); redirect to the raw tunnel (71.5) | Vercel rewrite to the quick tunnel | Fixed OAuth redirect URIs at $0. Costs: 120 s request cap, no SSE |
| DR-004 LLM usage | (fixed by the brief) | Free tiers only, every result cached, every feature works without an LLM | $0 budget; free quotas run out |
| DR-005 Matching | Filters + BM25 + local embeddings, deterministic score, LLM on the top N (86.5); LLM scores every job (66.5); embeddings only (78.0); deterministic only (81.5) | Three stages | The dense channel fixes title synonyms; the LLM is spent only where it pays |
| DR-006 Source mix | ATS boards + keyless APIs (81.0); the same + LinkedIn guest on demand (70.5); aggregators only (74.5); + HTML scraping of startup boards (60.0) | ATS + APIs + capped LinkedIn guest | Owner override of the pure score, recorded as such; LinkedIn guest is on demand only, 1 request per 4 s, 400 a day, 6 h stop on 429/999, kill switch |
| DR-007 Stack | FastAPI + SQLite (WAL, FTS5) + Jinja/HTMX (88.5); FastAPI + React SPA (88.0); Next.js on Vercel + API (77.5); FastAPI + Postgres (79.0) | FastAPI + SQLite + Jinja/HTMX | Within 0.5 of the SPA; no Node build step; one origin, so no CORS |
| DR-008 Guest data | Parse on the server, 24 h guest profile, raw file never stored (83.5); store everything (69.0); parse in the browser only (67.0) | 24 h guest data, no raw files | The LLM path needs a server-side key; minimal retention |
| DR-010 Progress | (constraint from S4) | Polling, no SSE | SSE is buffered on quick tunnels |
| DR-011 Resume parsing | Rules first, LLM in the background, field merge (82.5); LLM only (71.0); rules only (79.0) | Rules + LLM merge | Rules are instant and the fallback; on unseen layouts they collapsed while the LLM held |
| DR-012 Freshness metric | Measure on the served 45-day index, report both numbers (90.0); use updated/first-seen dates (69.5); drop open jobs older than 30 days (79.0) | Served index, both numbers reported | Faking dates would break the freshness score |
| DR-013 Resume text for the deep check | Store extracted text (never the file) with the profile, same purge (88.5); rerank during upload only (74.0); memory only (75.5) | Store the text with the profile | Upload-time rerank breaks the 120 s cap; memory loses work on restart |

## Evals

Every number below is copied from the linked report. The resumes in every eval are synthetic and labelled fictional.
Recall@10, MRR, violations, leaks, feed latency and resume locations are the run 5 re-measure of 30 Oct 2026
(section "Run 5 re-measure" in [evals/REPORT.md](evals/REPORT.md), "Location follow-up" in
[evals/profile/REPORT.md](evals/profile/REPORT.md)); the BM25 baseline is from run 4 (same report, section 1).

| What | Result | Target | Source |
|---|---|---|---|
| Known-item Recall@10, 70 pairs (synthetic resume written for a real indexed job), 16 industries, 13 countries | **0.8714** (61/70) | >= 0.85 | [evals/REPORT.md](evals/REPORT.md) |
| Known-item Recall@10, held-out half only (35 pairs, not used for tuning) | **0.8857** (31/35) | | [evals/REPORT.md](evals/REPORT.md) |
| MRR, all pairs | **0.6658** (held-out 0.7062) | >= 0.6 | [evals/REPORT.md](evals/REPORT.md) |
| BM25 + filters baseline, Recall@10 | 0.6714 | | [evals/REPORT.md](evals/REPORT.md) |
| Hard-constraint violations in the top 20 | **0** (70 queries x 20) | 0 | [evals/REPORT.md](evals/REPORT.md) |
| Hard-negative leaks into the top 20 | **0** of 85 | 0 | [evals/REPORT.md](evals/REPORT.md) |
| Feed latency, stages 1+2, full index, body vectors on 88.7% of jobs | **p95 719 ms**, p50 507 ms | p95 < 2 s | [evals/match/LATENCY.md](evals/match/LATENCY.md) |
| JD Fit band accuracy, 10 labelled JDs | **10/10** (strict primary label 9/10) | >= 9/10 | [evals/jdfit/REPORT.md](evals/jdfit/REPORT.md) |
| JD Fit credit without evidence | **0** | 0 | [evals/jdfit/REPORT.md](evals/jdfit/REPORT.md) |
| JD Fit must-have gap detection on the 4 non-fit JDs | 4/4 | | [evals/jdfit/REPORT.md](evals/jdfit/REPORT.md) |
| Dedupe precision, 100 labelled pairs (`is_duplicate`) | **P 1.000**, R 0.941; hold-out 40 pairs P 1.000, R 0.917 | P >= 0.95 | [evals/dedupe/RESULTS.md](evals/dedupe/RESULTS.md) |
| Dedupe, production spot check of 50 merged jobs | 6/50 false merges before the merge vetoes and re-split, **0/50** after | | [evals/dedupe/PROD_CHECK.md](evals/dedupe/PROD_CHECK.md) |
| Resume parsing, LLM off, golden 10 | title F1 **0.96**, years within 1 y **1.00**, skills F1 **0.95**, locations F1 **0.94** (0.91 before the run 5 fix) | >= 0.8 each | [evals/profile/REPORT.md](evals/profile/REPORT.md) |
| Resume parsing, 2 hold-outs, rules, first run | title F1 0.60, years 0.50, skills F1 0.55 (0.92 / 1.00 / 0.84 after fixes, no longer clean hold-outs) | | [evals/profile/REPORT.md](evals/profile/REPORT.md) |
| Upload to first feed, 5 resumes | **max 4.24 s** (cold start); warm about 1.1-1.2 s | < 60 s | [evals/web/FIRST_FEED.md](evals/web/FIRST_FEED.md) |
| Alert parsers, 3 hold-out fixtures, first try | 15/24 field values (62.5%) | | [docs/user-sync.md](docs/user-sync.md) |

Read the caveats in each report before trusting these. The main ones:
- 35 held-out pairs is a small sample: one pair is 2.9 points of Recall@10 (evals/REPORT.md).
- Latency and recall were measured on the live index with body vectors on 136,890 of 154,338 indexed jobs (88.7%;
  titles 100%). Latency was taken on a quiet box; an earlier run while the embed backfill and the test suite shared
  the CPU gave p95 2,219 ms, so latency on this VM depends on concurrent load (evals/REPORT.md).
- JD Fit is one fictional resume against 10 JDs on free-tier models. It shows the engine separates clear fits from
  clear non-fits and applies the cap; it doesn't show calibration across industries (evals/jdfit/REPORT.md).
- The labelled-pair dedupe precision didn't carry over to production at first. The production spot check is the
  number to watch (evals/dedupe/PROD_CHECK.md).

Reproduce: `evals/match/eval.py --ranker feed`, `evals/match/latency.py`, `python -m evals.jdfit.eval --fresh`,
`evals/dedupe/eval.py`, `evals/dedupe/prod_check.py`, `evals/profile/eval.py`, `evals/web/first_feed.py`. Each report
has its exact command.

## Index stats

As of 2026-10-30 00:59 UTC, from `joblens stats` (read-only):

| Metric | Value |
|---|---|
| Live sources (at least one open job, a successful run within 48 h) | 13 |
| Unique open jobs | 320,349 |
| Served jobs (open, posted within 45 days) | 153,443 |
| Countries | 196 |
| Posted in the last 30 days | 78.6% of served jobs; 37.6% of all open jobs |
| Jobs with two or more source badges | 2,389 |
| Description coverage | 93.1% |
| Salary coverage | 10.6% |
| Top countries | US 178,942, GB 17,933, DE 12,670, IN 9,119, CA 8,054 |

Both freshness numbers are always reported (DR-012). ATS boards keep evergreen requisitions open for months, with
honest posting dates, so the served 45-day index is the one the product shows.

## Architecture

```
  Public sources                           User-side sources (DR-001)
  ATS boards: Greenhouse, Lever, Ashby,    Gmail alerts --(OAuth, gmail.readonly)-----+
  Workable, SmartRecruiters, Recruitee,    Chrome MV3 extension --(pairing token)-----+
  Workday | feeds: Himalayas, The Muse,    Paste a link --(SSRF-guarded fetch)---------+
  Arbeitnow, Jobicy, RemoteOK | LinkedIn                                               |
  guest (on demand, capped)                                                            |
          |                                                                            |
          v                                                                            |
  systemd timers: ingest@feeds (2 h, then expire + retain), ingest@ats (6 h),          |
  ingest@workday (daily), embed (2 h)                                                  |
          |  fetch -> normalize -> dedupe + merge vetoes -> upsert (one writer lock)   |
          v                                                                            v
  +--------------------------------------------------------------------------------------+
  | SQLite (WAL): jobs, source badges, FTS5 index, profiles, sessions, saved jobs,         |
  | user/private jobs, rerank jobs, LLM + match caches                                     |
  | data/vectors/: bge-small title + body vectors (float16 .npy segments, mmap, numpy)     |
  +--------------------------------------------------------------------------------------+
          |
          v
  FastAPI on 127.0.0.1:8710: JSON APIs + Jinja/HTMX pages, background tasks
  (LLM profile merge, JD Fit deep check, Gmail sync); free LLM chain with cache
          |
          v
  Cloudflare quick tunnel (*.trycloudflare.com, URL changes on restart)
          |
          v
  Vercel project: vercel.json external rewrite /(.*) -> tunnel; redeployed when the tunnel URL changes
          |
          v
  Browser at https://joblens.club (polling, no SSE, every request < 120 s)
```

The rules this layout imposes on the app (DR-002, from spike S4): absolute URLs only from `PUBLIC_BASE_URL`,
`redirect_slashes=False`, client IP from `X-Vercel-Forwarded-For`, `Cache-Control: no-store` on dynamic responses,
host-only `Secure; HttpOnly; SameSite=Lax` cookies, and long work in the background with polling.

**Local SQLite primary, durable Supabase off-box copy (DR-019):** SQLite is the fast live primary for all app traffic (0 ms in-process queries). For signed-in users, SQLite outbox triggers (`sync_outbox`) capture account data mutations (users, identities, unlinks, profiles, saved jobs, private jobs, fit reports). An asynchronous background sync worker (`joblens supa run`) encrypts sensitive fields with Fernet (AES-128-CBC + HMAC-SHA256 keyed by HKDF-SHA256 from `JOBLENS_SECRET_KEY`) and pushes batches to a private Supabase Postgres schema (`joblens`) in eu-west-1 (Ireland). Guest data and the public job index are never sent off-box. If local storage is lost or rebuilt, user accounts restore lazily on OAuth sign-in or via `joblens supa restore` ([runbook](docs/supabase.md)).

## Run it locally

Needs Python 3.12. `make venv` expects `/usr/bin/python3.12`; edit the Makefile if yours is elsewhere.

```bash
git clone https://github.com/saumya-dabi/joblens && cd joblens
make venv                                  # .venv + requirements.txt + editable install
cp .env.example .env                       # optional: settings below
.venv/bin/joblens migrate                  # create data/joblens.db (also runs on API startup)

# Fill a small index
.venv/bin/joblens ingest greenhouse --limit 20     # first 20 seeded boards; any source id works
.venv/bin/joblens ingest-group feeds               # or a whole group: feeds | ats | workday
.venv/bin/joblens embed                            # title then body vectors; downloads bge-small into models/ once
.venv/bin/joblens stats                            # index metrics; `joblens sources` = per-source health

# Serve on http://localhost:8710
.venv/bin/joblens serve                            # or: make run
.venv/bin/uvicorn --factory joblens.main:create_app --port 8710   # same app via the factory

make check                                         # ruff check + ruff format --check + pytest
make ext-test                                      # extension parser tests (Node, needs npm ci)
```

Other commands (`joblens --help`): `fanout`, `expire`, `retain`, `resplit`, `purge`, `ingest-errors`,
`supa` (`migrate`, `run`, `push-once`, `backfill`, `verify`, `restore`; [docs/supabase.md](docs/supabase.md)).
Timer units for scheduled ingestion are in [deploy/systemd/](deploy/systemd/README.md).

Settings (environment or `.env`):

| Variable | Effect |
|---|---|
| `PUBLIC_BASE_URL` | Base for every absolute URL (default `https://joblens.club`) |
| `JOBLENS_DB_PATH`, `JOBLENS_PORT` | Database file (default `data/joblens.db`) and port (default 8710) |
| `JOBLENS_LLM_ENABLED=0` | Turns every LLM call off (rules profile and match scores only) |
| `JOBLENS_LLM_MODELS`, `NVIDIA_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `OMNIROUTE_API_KEY` | The free model chain (`provider:model`, comma-separated; OpenRouter entries must end in `:free`) and its keys. Default order (DR-031): free Nemotron on NVIDIA, the same models on OpenRouter's free tier, then the two Gemini projects; a provider without a key is skipped |
| `JOBLENS_SECRET_KEY` | 32+ characters; signs the OAuth state cookie, encrypts stored Google tokens, and keys Fernet encryption for Supabase sync |
| `JOBLENS_{GOOGLE,GITHUB,LINKEDIN}_CLIENT_{ID,SECRET}` | Enables each sign-in provider ([docs/accounts.md](docs/accounts.md)) |
| `SUPABASE_DB_URL`, `SUPABASE_DB_PASSWORD`, `SUPABASE_SYNC_PASSWORD` | Enables off-box Supabase durable copy ([docs/supabase.md](docs/supabase.md)) |
| `USAJOBS_API_KEY`, `USAJOBS_EMAIL` | Enables the USAJobs source |
| `SOURCE_LINKEDIN_GUEST=0` | Kill switch for the LinkedIn guest connector |

The session cookie is `Secure`. Browsers accept it on `localhost`; with curl over plain HTTP, send it as a
`Cookie: jl_sid=...` header.

## Privacy

From DR-008, DR-013, [docs/accounts.md](docs/accounts.md) and the in-app `/privacy` page:
- **The resume file is never stored.** It is parsed in memory. The parsed profile is kept. The extracted text is
  kept with the profile only while the AI step is on, so the deep check can cite your lines.
- **Guests: 24 hours.** A guest session ends 24 h after upload, and its profile, resume text, saved jobs, tracker and
  cached AI results are purged. Signed-in data stays until you delete it.
- **Delete my data** (`/delete`, `DELETE /api/me`) removes all of it at once and revokes the Gmail grant.
- **What goes to the free LLM.** With the AI step on, your resume text is sent to the configured free model chain to
  refine the profile and run the deep check. By default the chain is the Gemini API free tier, then OpenRouter free
  models, then a local OpenAI-compatible gateway (DR-004). Free tiers may use submitted data. Job texts are also sent
  for requirement extraction.
- **How to turn it off.** Untick the AI step on the upload page: nothing leaves JobLens, the resume text isn't kept,
  and you get the rules profile and match scores. Self-hosters can switch every call off with `JOBLENS_LLM_ENABLED=0`.
- **Gmail.** Read-only scope. Email bodies are never stored or logged, only message ids and parsed job fields.
  Google tokens are Fernet-encrypted with a key derived from `JOBLENS_SECRET_KEY`.
- **Extension.** Reads the active tab only when you press Sync and sends job-card fields only. No passwords,
  cookies or history. The server stores only the sha256 of the pairing token.
- No ads or ad pixels, and no resale. Product analytics (PostHog) work as described on /privacy (DR-027).

## Limitations and known gaps

- **Small eval sets.** The 35 held-out known-item pairs give a 95% Wilson interval of roughly 0.74-0.96 on Recall@10.
  JD Fit is 10 JDs against one resume.
- **Body vectors still filling in.** 88.7% of indexed jobs had a body vector at the run 5 re-measure. Jobs without
  one match on their title vector only, and the same 9 of 70 known-item pairs are still missed (evals/REPORT.md).
- **Freshness.** 37.6% of all open jobs were posted in the last 30 days; the product serves the 45-day index, where
  the figure is 78.6%.
- **Location parsing and tiers.** The rules parser misses places named after a company without a country or state
  ("Example Distribution LLC, Jebel Ali") (evals/profile/REPORT.md). Location tiers know only US, Canadian and
  Australian state codes, so "Bengaluru" doesn't match a job listed only as "Karnataka" (docs/matching.md).
- **No competition data.** No source exposes applicant counts yet, so that component is neutral for every job.
- **User-side parsers are tuned on synthetic fixtures.** Alert and extension parsers were written against synthetic
  layouts modelled on each sender's public structure; the alert hold-out first try was 62.5% of fields. Real
  templates drift.
- **Paste.** JavaScript-only career pages without JSON-LD, and Workable `/j/<code>` links that aren't indexed, return
  `no_job_found`. LinkedIn, Naukri, Indeed and the other blocked platforms are refused by design.
- **Sign-in and Gmail** need OAuth app credentials. Gmail runs in Google's testing mode (up to 100 test users;
  refresh tokens expire after 7 days).
- **Extension** is loaded unpacked; there is no Chrome Web Store listing.
- **USAJobs** stays off until its key exists.
- **Dedupe trade-off.** The merge vetoes that fixed the false merges also split 12 of 50 sampled true duplicates,
  mostly one remote role posted under many city names (evals/dedupe/PROD_CHECK.md).
- **Free LLM quotas.** When the chain is exhausted, the deep check falls back to the match score for the affected
  cards.
- **One VM behind a quick tunnel.** Requests are capped at 120 s by the proxy. A tunnel restart changes the origin
  URL, and the public URL fails until proxy-sync redeploys the Vercel rewrite (measured 31-125 s, worst case about
  2.5 min; docs/deploy.md).
- A profile follows the latest sign-in, so a second device signed in at the same time loses it until it signs in
  again.

## Data sources and attribution

Jobs link back to their original posting for applying. Source terms and attribution rules (for example RemoteOK's
link-back requirement) are recorded per source in [docs/sources.md](docs/sources.md).
Remotive is excluded because of its terms.

## Credits

- Author: Saumya Dabi.
- The matching stage 3 (JD Fit deep check) is ported from the author's earlier open JD Fit Engine project.
- Embeddings: `BAAI/bge-small-en-v1.5` via fastembed. UI fonts: Public Sans and Atkinson Hyperlegible Mono (both
  OFL 1.1, licences in `joblens/web/static/fonts/OFL-*.txt`). HTMX 2.0.4.

## License

MIT. See [LICENSE](LICENSE).

Launch report with metrics, known gaps and the v2 backlog: [docs/LAUNCH_REPORT.md](docs/LAUNCH_REPORT.md).
