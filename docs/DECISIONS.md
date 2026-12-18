# Decision records

Statuses: **OPEN** (decide in P0), **PROVISIONAL** (default chosen, validate in P0), **FROZEN** (decided;
change it only with a new DR), **FIXED** (set by the owner's brief or a hard constraint).

Scoring (P0 rule): each option gets a 0-10 subscore per criterion, weighted user value 30, $0 feasibility on this
VM 25, legal/ToS and privacy risk 20 (10 = no risk), build effort within budget 15 (10 = cheapest),
differentiation 10. The weighted total is out of 100. A decision converges when its top option didn't change after
the spike evidence, or its margin is more than 10 points.

| ID | Decision | Status | Evidence |
|---|---|---|---|
| DR-001 | How "sign in to every platform and sync jobs per user" works | FROZEN (run 3) | S5, S1, S4 |
| DR-002 | A stable public URL for $0 | FROZEN (run 3) | S4 |
| DR-003 | The OAuth callback contract | FIXED | S4 round trip |
| DR-004 | LLM usage on free tiers | FIXED | S3 model availability |
| DR-005 | Matching architecture | FROZEN (run 3) | S2 |
| DR-006 | Source mix for the global index | FROZEN (run 3) | S1 |
| DR-007 | App stack (backend, frontend, storage) | FROZEN (run 3) | S4, S2, S3 |
| DR-008 | Guest data and privacy | FROZEN (run 3) | S3, S4 |
| DR-009 | Name | FROZEN (run 3) | owner brief |
| DR-010 | P0 scope cuts and changes | FROZEN (run 3) | S1, S2, S4 |
| DR-011 | Resume parsing design | FROZEN (run 3) | S3 |
| DR-012 | P2 freshness metric is measured on the served (45-day) index | FROZEN (run 4) | `joblens stats` |
| DR-013 | Keep extracted resume text with the profile for the Stage 3 rerank | FROZEN (run 4) | jdfit port |
| DR-014 | Ownership of user-brought jobs (guest sentinel + session, links to public jobs) | FROZEN (run 5) | live privacy check |
| DR-015 | Drop Adzuna and Jooble (owner, P9) | FIXED (run 6) | INBOX 2026-10-30 |
| DR-016 | Free trial attempts for guests and site-wide AI budget fallback | FROZEN (run 7) | INBOX 2026-10-30, tests/test_ai_trial.py |
| DR-017 | S6 feed SEO is judged on the public sample feed | FIXED (2026-10-31) | owner decision U6 |
| DR-019 | Supabase durable off-box copy of user data | FROZEN (Plan A) | SQLite outbox triggers, sync worker |
| DR-020 | User-level data ownership across devices (guest data cascades) | FROZEN (Plan A) | multi-device tests |
| DR-021 | Multi-provider account linking and unlinking with tombstoning | FROZEN (Plan A) | link/unlink tests, migration 0014 |
| DR-022 | One score per job with state (estimate / checked) and cap on the same bar | FROZEN | Task D4 |
| DR-023 | Type is Public Sans (text) + Atkinson Hyperlegible Mono (line ids only) | SUPERSEDED by DR-042 (2026-12-09) | owner approved |
| DR-024 | Direction "Cited": citation token, verdict by shape + word + colour, lens blue accent | SUPERSEDED by DR-042 (2026-12-09) | owner approved |
| DR-026 | Activation: a cited score before any sign-in (upload lands on the feed, first deep check starts itself, Save asks to sign in) | FIXED (2026-11-05) | owner decision, activation PLAN R1-R7 |
| DR-027 | Product analytics with PostHog (supersedes DR-008's "no third-party tracking" line) | FIXED (2026-11-05) | owner decision, PostHog spec |
| DR-034 | AI work on serverless runs one leased step per tick request | FROZEN (2026-12-05) | production probes, tests/test_job_steps.py |
| DR-035 | Interview prep uses the paid Claude API, capped (the one exception to DR-004) | FROZEN (2026-12-05) | owner decision 2026-12-05, tests/test_prep.py |
| DR-036 | Production repair: Nemotron reasoning off, work survives page changes, static files on the CDN, interview prep in the nav | FROZEN (2026-12-05) | evals/jdfit/REPORT.md, production logs 2026-12-05 |
| DR-037 | Checked jobs in their own group; estimates shown as High / Medium / Low bands (amends DR-022, RA-3) | FROZEN (2026-12-08) | owner decision, docs/design/RESEARCH-3.md |
| DR-038 | Free deep checks counted per guest session, 10 per IP backstop (amends DR-016) | FROZEN (2026-12-08) | owner decision, tests/test_ai_trial.py |
| DR-039 | The landing upload shows its stages and warms the server | FROZEN (2026-12-08) | RESEARCH-3 timings |
| DR-040 | Paste the resume text when the file can't be read | FROZEN (2026-12-08) | DESIGN.md paste fallback, RESEARCH-3 F5 |
| DR-041 | `deep_check_first_result` measures time to the first checked score | FROZEN (2026-12-08) | RESEARCH-3 F8 |
| DR-042 | The "Loupe" look: indigo field, Atkinson Hyperlegible Next, lens ring, phone tab bar (supersedes DR-023, DR-024) | FROZEN (2026-12-09) | owner pick, docs/design/prototype-3 |
| DR-043 | One navigation (Jobs, Check a job, Applications, Prep) and one name per feature | FROZEN (2026-12-09) | RESEARCH-4 |
| DR-044 | First visit: the first automatic fit check is free; honest count, pane, expiry and read-limit states | FROZEN (2026-12-09) | RESEARCH-4, RESEARCH-3 F6 F7 |
| DR-045 | A new resume keeps the preferences you set; sign-in asks before a different guest upload replaces the account resume | FROZEN (2026-12-09) | RESEARCH-4 J4 |
| DR-046 | Applications: stage dates and a next step (migration 0025, nullable columns) | FROZEN (2026-12-09) | RESEARCH-4 J10 |
| DR-047 | Return loop: welcome-back link to new jobs; opt-in email digest through Resend, shipped off (migration 0026) | FROZEN (2026-12-09) | RESEARCH-4 J9 |
| DR-048 | Add jobs: paste, import, extension first; the Gmail card leads only when on | FROZEN (2026-12-09) | RESEARCH-4 J11 |

> Audit note (run 3): run 2 marked every DR FROZEN without spike evidence and deleted the option analyses. They
> were restored from commit 83773fe and re-scored below with the S1 to S5 evidence.

## DR-001: Per-user platform sync (FROZEN)
**Context.** The brief asks for "sign-in options for all the platforms, and use them to get the jobs available per
user".

**Options**
- **A.** Server-side login with each user's platform password or cookies, so JobLens logs in to LinkedIn or Naukri
  as them from our server.
- **B.** Use the sign-ins the user already has, where they already live:
  1. a browser extension that reads jobs from the platforms' pages in the user's own logged-in browser and syncs them;
  2. Gmail OAuth (read-only) to parse the job-alert emails that every platform already sends;
  3. OAuth sign-in with Google, GitHub or LinkedIn for the JobLens account itself;
  4. paste any job URL.
- **C.** Public listings only, searched with the user's profile, with no per-user connections.

A is rejected. It breaks the platforms' terms. Data-centre logins get CAPTCHA and 2FA challenges: in S1, Naukri's
search API already answers 406 "recaptcha required" and Indeed answers 403 Cloudflare to anonymous server traffic.
And storing third-party passwords is an unacceptable liability for a public app. LinkedIn's official APIs don't
expose job recommendations, so "Sign in with LinkedIn" provides identity only.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. Server-side user credentials | 8 | 3 | 0 | 3 | 7 | 43.0 |
| **B. Extension + Gmail alerts + identity OAuth + paste URL (C as baseline)** | 9 | 8 | 9 | 5 | 9 | **81.5** |
| C. Public listings only | 4 | 10 | 10 | 9 | 3 | 73.5 |

**Evidence.**
- S5: deterministic parsing of synthetic LinkedIn, Naukri, Indeed and Glassdoor alerts passes 4 of 4.
- S1: the India-heavy platforms (Naukri, Indeed, iimjobs, hirist) can't be reached server-side. That lowers C's user
  value from 5 to 4, and leaves B as the only legitimate way to get their jobs.
- S4: an OAuth-style state-cookie round trip through the stable URL works, so the identity and Gmail flows are
  feasible.

**Decision: B, with C as the baseline every user gets.** The top option didn't change after the evidence; margin 8.0.

## DR-002: A stable public URL for $0 (FROZEN)
Quick-tunnel URLs change on every restart, and OAuth needs fixed redirect URIs.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Vercel `joblens` external rewrite to a Cloudflare quick tunnel** | 9 | 9 | 9 | 8 | 6 | **85.5** |
| B. Static frontend on Vercel, API proxied the same way | 8 | 9 | 9 | 5 | 6 | 78.0 |
| C. Cloudflare named tunnel (needs a domain we own) | 9 | 2 | 9 | 7 | 6 | 66.5 |
| D. Vercel redirect to the raw tunnel URL | 4 | 10 | 9 | 9 | 3 | 71.5 |

**Evidence (S4, `spikes/004-vercel-proxy/`).** What works through https://getjoblens.vercel.app:
- both Set-Cookie headers (HttpOnly, Secure, SameSite=Lax) round-trip;
- relative and absolute 302s work, and query strings pass through `/(.*) -> https://<tunnel>/$1`;
- uploads up to 120 MB pass with a matching sha256, so external rewrites have no 4.5 MB limit;
- the fake OAuth round trip with a state cookie works, and a forged state gets a 400;
- median latency is 46.9 ms through Vercel against 26.4 ms direct.

Limits found:
- requests longer than 120 s get a 502 `ROUTER_EXTERNAL_TARGET_ERROR`;
- SSE is buffered on the quick tunnel, so it doesn't stream;
- Starlette's trailing-slash redirect leaks the tunnel host.

Redeploying through the REST API switches production in about 6 s.

**Decision: A.** The top option didn't change after the evidence; margin 7.5. Binding requirements for P6 and P7:
1. Build absolute URLs from PUBLIC_BASE_URL only, and set `redirect_slashes=False`.
2. Take the client IP from `X-Vercel-Forwarded-For`.
3. Use host-only cookies (`Secure; HttpOnly; SameSite=Lax; Path=/`) and a short-lived OAuth state cookie.
4. Send `Cache-Control: no-store` on every dynamic response.
5. Send uploads through the proxy, with an in-app cap (5 MB for resumes).
6. Finish every request in under 120 s. Long work runs in the background and the browser polls (no SSE).
7. The proxy-sync timer redeploys through the Vercel REST API after cloudflared logs "Registered tunnel connection".
8. Once P7 switches production, the Vercel project holds only `vercel.json`, because static files shadow the rewrite.

## DR-003: OAuth callback contract (FIXED; host superseded by DR-025)
The callback is `https://getjoblens.vercel.app/auth/callback/{provider}` for google, github and linkedin. The app builds
every absolute URL from PUBLIC_BASE_URL, never from the request's Host header. S4 confirmed this is required: the
origin sees `Host: <tunnel>.trycloudflare.com`.

## DR-004: LLM usage (FIXED)
Free tiers only: the Gemini free tier (with model rotation that respects per-day quotas), OpenRouter free models, and
a local OpenAI-compatible gateway. Every LLM result is cached. Every feature must still work, in a degraded form,
when no LLM is available.

S3 note: for the current key, gemini-2.5-flash, 2.5-flash-lite and 2.0-flash return 404. The working chain is
`gemini-3-flash-preview` then `gemini-flash-lite-latest`; 3 of 10 calls rotated to the second after rate limits.
The model list is configuration, not code.

## DR-005: Matching architecture (FROZEN)
| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Retrieve (filters + BM25 + local embeddings), deterministic score, LLM rerank of the top N** | 9 | 8 | 10 | 7 | 9 | **86.5** |
| B. The LLM scores every job | 9 | 1 | 10 | 6 | 8 | 66.5 |
| C. Embeddings only | 6 | 9 | 10 | 9 | 4 | 78.0 |
| D. Deterministic score only | 6 | 10 | 10 | 9 | 5 | 81.5 |

**Evidence (S2, `spikes/002-embeddings/`).**
- Runtime: fastembed with `BAAI/bge-small-en-v1.5` installs on aarch64 with Python 3.12, loads in 0.18 s and embeds
  a resume in 29 ms.
- Throughput: job bodies run at about 5 jobs/s with 1,500 chars and 17.7 jobs/s with 500 chars; titles alone run at
  131 jobs/s.
- Search: brute-force numpy top-10 over 100k vectors takes 4.0 ms median, using 146 MB in float32.
- Relevance (precision@5 on six fictional personas): one title-plus-body vector scored 0.73 mean, with the UX
  designer at 0/5 because company boilerplate dominated. A title vector alone scored 0.93, and the 0.7 title + 0.3
  body fusion scored 0.97.

**Decision: A.** The top option didn't change. The margin over D is only 5.0, but S2 shows the dense component is
what fixes title and synonym matching that D can't, at negligible cost. Specifics:
- Model `bge-small-en-v1.5` (384-d) via fastembed, cached under `models/`.
- Two vectors per job: the title, and about 500 chars of description with company boilerplate stripped. Dense
  similarity = 0.7 × title + 0.3 × body.
- Plain numpy search with no ANN index up to 100k jobs; float16 storage is allowed.
- Embed new and changed jobs at ingest with `nice`, 2 or 3 threads and batch 16 (under 1 GB RSS). Embed resumes
  online.
- Stage 3 is an LLM rerank of the top N only, ported from the JD Fit Engine and cached per (resume hash, job id).

## DR-006: Source mix (FROZEN)
| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. ATS boards + keyless aggregator APIs + keyed APIs when keys exist; LinkedIn, Naukri and Indeed only user-side | 8 | 9 | 8 | 7 | 8 | 81.0 |
| **B. A + LinkedIn guest search on demand, under the runbook caps** | 9 | 7 | 4 | 6 | 9 | **70.5** |
| C. Aggregator APIs only | 5 | 10 | 9 | 9 | 3 | 74.5 |
| D. A + HTML scraping of Wellfound, Instahyre and Cutshort | 9 | 6 | 2 | 4 | 8 | 60.0 |

**Evidence (S1, `spikes/001-source-reachability/`, 24 sources).**
- Live without auth: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Workday cxs, Himalayas
  (127,692 total), The Muse (414,879 reported), Arbeitnow, Jobicy and RemoteOK.
- Need a free key: Adzuna, Jooble and USAJobs.
- Blocked: Naukri (406 reCAPTCHA), Indeed (403 Cloudflare), and iimjobs and hirist (rendered in the browser; Info
  Edge ToS).
- Remotive's free feed has 12 jobs, and its legal notice forbids showing them to collect signups.
- LinkedIn guest works (2 requests, no 429), but robots.txt disallows the path.
- Seeding: Common Crawl's index API timed out (504), but streaming `cluster.idx` and range-fetching blocks works in
  about 3 minutes. It found 3,830 Greenhouse, 1,025 Ashby, 261 Lever, 3,818 Workable and 3,425 Workday slugs, with
  live hit rates of 0.80, 0.93, 1.00, 0.27 and 0.93.
- Conservative estimate: about 27.6k (Greenhouse) + 13.4k (Ashby) + 11.7k (Lever) open jobs before any aggregator,
  well above the 20k P2 target.

**Decision: A as the index, plus LinkedIn guest on demand (option B's addition), because the owner's brief fixes
"LinkedIn and Naukri public listings" as sources.** This overrides the pure score, and is recorded as such.
- LinkedIn guest constraints:
  - on-demand fan-out only, never a bulk crawl;
  - at most 1 request per 4 s and 400 a day, and a 6 h stop on any 429 or 999;
  - store only card fields (title, company, location, date, link), and send users to LinkedIn to apply;
  - kill switch `SOURCE_LINKEDIN_GUEST=0`.
- Naukri, Indeed, iimjobs/hirist, Wellfound, Instahyre and Cutshort come in only user-side (DR-001: alerts,
  extension, paste link).
- Remotive is excluded.
- Adzuna, Jooble and USAJobs turn on automatically when their keys exist.

Converged: the brief fixes the top choice, and S1 removed the volume risk.

## DR-007: Stack (FROZEN)
| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. FastAPI + SQLite (WAL, FTS5) + server-rendered Jinja/HTMX, all served through the proxy** | 8 | 10 | 10 | 9 | 6 | **88.5** |
| B. FastAPI + SQLite + a Vite/React SPA served by the API | 9 | 10 | 10 | 6 | 7 | 88.0 |
| C. Next.js on Vercel + API on the VM | 9 | 7 | 10 | 4 | 7 | 77.5 |
| D. FastAPI + Postgres | 8 | 8 | 10 | 6 | 6 | 79.0 |

**Evidence.**
- S4: everything is served through one proxy origin, so cookies stay first-party and no CORS is needed.
- S4: SSE doesn't stream, and polling (HTMX `hx-trigger="every 2s"`) fits A.
- S4: the Vercel project must contain only `vercel.json`, which rules out C's static hosting.
- S2: in-process numpy vector search is enough at 100k jobs, so there is no vector DB.
- SQLite in the venv is 3.34.1, and FTS5 works.

**Decision: A.** The top option didn't change after the evidence. A and B are within 0.5; the tiebreaker is build
effort across the remaining 21 runs with no Node build step. The P5 polish risk is handled by loading the design
skills. Interpreter: Python 3.12 (`/usr/bin/python3.12`) in a project `.venv`, because some wheels lag behind 3.14.
Checks: ruff plus pytest via `make check`. Port 8710.

## DR-008: Guest data and privacy (FROZEN)
| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Server-side parsing; guest profile kept 24 h against an anonymous session; raw file never stored** | 8 | 9 | 9 | 8 | 7 | **83.5** |
| B. Store everything indefinitely | 7 | 9 | 4 | 9 | 4 | 69.0 |
| C. Parse in the browser only | 6 | 6 | 10 | 4 | 8 | 67.0 |

**Evidence.** S3: deterministic parsing takes about 56 ms per resume on the server, and the LLM path needs a key
held on the server, so C can't offer it. S4: same-origin uploads work through the proxy. Margin 14.5.

**Decision: A.**
- Signed-in users: the profile, saved jobs and tracker are stored, and one click deletes all of it.
- No resale and no third-party tracking.
- LLM calls send resume text to the free LLM provider. The privacy page says so, and guests can turn the LLM off.

## DR-009: Name (FROZEN)
JobLens: "every job board, one lens". The `getjoblens.vercel.app` subdomain is reserved and serves HTTP 200. No
spike needed; the owner can override it through the inbox.

## DR-010: P0 scope cuts and changes (FROZEN)
1. Server-side sources follow DR-006. Naukri, Indeed, iimjobs/hirist, Wellfound, Instahyre and Cutshort are
   user-side only (alerts, extension, paste link). Remotive is dropped.
2. P2's on-demand fan-out uses LinkedIn guest (capped), Himalayas and The Muse search, and Adzuna and Jooble when
   their keys exist. Naukri is removed from the fan-out because of its reCAPTCHA.
3. ATS seeding streams Common Crawl's `cluster.idx` and range-fetches blocks, because the index API timed out. The
   result is merged with the free directory at kalebconfer-sys.github.io/job-board-directory (12,236 boards).
4. No SSE anywhere; progress is polled. No request may run longer than 120 s.
5. Workday: at most 2,000 jobs per tenant via cxs, at 1 request/s per tenant, with descriptions fetched lazily.

## DR-011: Resume parsing design (FROZEN)
| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Rules parser first (instant, and also the fallback), LLM in the background, field-by-field merge** | 9 | 9 | 8 | 6 | 8 | **82.5** |
| B. LLM only | 8 | 6 | 7 | 8 | 6 | 71.0 |
| C. Rules only | 6 | 10 | 10 | 8 | 4 | 79.0 |

**Evidence (S3, `spikes/003-resume-parsing/`, 10 fictional resumes in .txt, .pdf and .docx).**
- Rules: title F1 0.96, years within 1 year 1.00, skills F1 0.95, 56 ms.
- LLM (Gemini): 1.00 / 1.00 / 0.95, about 9.3 s.
- On the 2 hold-outs, before any fixes, rules scored title 0.57, years 0.00 and skills 0.69, while the LLM scored
  1.00 / 1.00 / 0.92. Rules alone are brittle on unseen layouts.

Margin 3.5 over C. The top option didn't change, and the hold-out collapse is the evidence against rules-only.

**Decision: A.** Merge rules:
- titles and seniority from the LLM;
- years from rules, unless the LLM differs by more than 1.5 years;
- skills as the union, minus any LLM skill not found in the resume text;
- email and links from regexes.

P3 must add fresh hold-outs, a scanned-PDF case and a non-English CV, and fix year-only ranges.

## DR-012: Which index the P2 freshness criterion measures (FROZEN, run 4)
**Context.** P2 asks for "at least 50% posted in the last 30 days". Run 4's `joblens stats`: 38.0% of all 307,241 open
jobs (strict `posted_at`, 100% have one), but 78.7% of the 148,351 jobs the product actually serves (the `visible_jobs`
view: open and posted within 45 days, which PLAN P2 already makes the default). ATS boards keep evergreen postings
open for months; their dates are honest (`first_published`, `publishedAt`, `createdAt`), not `updated_at`.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Measure on the served index; keep old open jobs stored but hidden; report both numbers** | 8 | 10 | 10 | 10 | 6 | **90.0** |
| B. Use `updated_at`/first-seen dates so more jobs look fresh | 3 | 10 | 10 | 9 | 2 | 69.5 |
| C. Drop open jobs older than 30 days from the index | 6 | 10 | 10 | 8 | 4 | 79.0 |

**Decision: A.** The criterion exists so users see fresh jobs; the feed only ever shows the 45-day index, and faking
dates (B) would break the freshness component of the score. Every stats report prints both numbers. Old open jobs
stay stored so they can be re-surfaced (and their text kept out of the size budget later if needed).

## DR-013: Resume text retention for the Stage 3 rerank (FROZEN, run 4)
**Context.** The JD Fit rerank cites resume lines, so it needs the resume text after upload. DR-008 keeps the raw
file out of storage and the guest profile for 24 h.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Store the extracted text (never the file) on the profile row; same 24 h guest purge and delete-my-data; purge rerank cache with it** | 9 | 10 | 7 | 9 | 9 | **88.5** |
| B. Rerank only during the upload request | 5 | 10 | 9 | 6 | 7 | 74.0 |
| C. Keep text in memory only | 6 | 10 | 9 | 5 | 7 | 75.5 |

**Decision: A.** B breaks the 120 s cap and C loses reranks on restart. The privacy page states that the text is
kept for the profile's lifetime and sent to the free LLM provider when the LLM is on.

## DR-014: Ownership of user-brought jobs (P6) (FROZEN, run 5)
**Context.** Jobs from Gmail alerts, the extension and pasted links must merge into one user's feed and never leak
into the public index or another user's feed. Guests (no account) must be able to use paste, alert import and the
extension; their data must vanish with the 24 h guest purge (DR-008).

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| **A. Private rows in `jobs` (owner_user_id, or sentinel 0 + owner_session_id for guests) + `user_jobs` links; link to the public row when the canonical URL matches** | 9 | 10 | 9 | 8 | 8 | **89.0** |
| B. Separate `private_jobs` table | 8 | 10 | 9 | 5 | 8 | 82.0 |
| C. Signed-in users only | 5 | 10 | 9 | 9 | 5 | 74.0 |

**Evidence (run 5).** Existing public filters all test `owner_user_id IS NULL`, so the sentinel keeps guest rows out of
stats, dedupe, retention and retrieval with no further change; `DELETE FROM sessions` cascades to guest rows
(tests/test_userjobs_store.py); live check: a pasted job showed in its owner's feed (`yours`) and not in a second
guest's, a private alert job returned 200 to its owner and 404 to the other guest. B would need its own tracker,
detail and scoring paths. **Decision: A.** Margin 7.0; the top option didn't change after the evidence. Pairing codes
for the extension are stored as sha256 rows in `pairing_tokens` with a `code:` label (docs/extension.md).

## DR-015: Drop Adzuna and Jooble (FIXED, run 6)
**Context.** INBOX 2026-10-30T10:32Z: the owner judged Adzuna and Jooble not free for this use and dropped them;
sign-in with Google, GitHub and LinkedIn stays. PLAN.md P9 asks to remove them from the "coming soon" UI and docs and
to keep the code behind its flag or delete it.

**Decision.** Keep the two connectors in `joblens/ingest/` behind their existing key flag (they stay inert because no
keys will be added), and remove every user-facing mention: source labels, "coming soon" lists, README feature/config
tables and the sources doc. Deleting the code would gain nothing and lose tested parsers if the owner reverses the
call. USAJobs stays as a keyed (free) source. NEEDS_USER items U1/U2 are closed as `dropped`.

## DR-016: Free trial attempts for guests and site-wide AI budget fallback (FROZEN, run 7)
**Context.** INBOX 2026-10-30T12:35Z: the app runs on free developer APIs; allow normal free trial attempts for guests, unlimited for signed-in users, with a site-wide daily AI budget and graceful fallbacks when AI credits starve.

**Decision.**
1. Guests (no account) get 3 AI deep checks and 3 AI resume reads per UTC day, tracked in table `ai_usage` atomically by guest session AND by client IP (`main.client_ip`). Clearing cookies does not reset the IP-based counter.
2. Signed-in users (Google, GitHub, LinkedIn) bypass guest per-user limits entirely.
3. Site-wide daily AI budget (default 600 calls, `JOBLENS_LLM_DAILY_CALLS`) shared across all traffic. When exhausted or when all free models are in cooldown, all AI features gracefully fall back to the normal Stage 2 non-AI match score with a clear card explanation; nothing errors. Resume upload falls back to the rules parser.
4. `omniroute` is removed from JobLens's default LLM chain to protect the local agent gateway.
5. UI displays remaining free checks near the Deep check button for guests, and on exhaustion displays:
   "You've used today's 3 free AI checks. Sign in (free) for unlimited, or come back tomorrow. The match score below still works."
   with the sign-in buttons (Google, GitHub, LinkedIn).
6. Evaluated and verified in `tests/test_ai_trial.py` (12/12 passing).


## DR-017: S6 feed SEO is judged on the public sample feed (FIXED, 2026-10-31, owner decision U6)
**Context.** Private feeds (`/p/{id}/feed`) send `x-robots-tag: none` on purpose: they hold a person's resume-derived
ranking and must never be indexed. Lighthouse's `is-crawlable` audit then caps their SEO score at 66, so S6 could not
pass without making private pages indexable. Run 11 built `/jobs/sample`, a public feed for a fictional persona that is
indexable, in the sitemap, and scores 100 on all four categories.

**Decision.** On Saumya's instruction to continue and conclude the remaining work (2026-10-31), the operator applied
U6 option "S6: measure /jobs/sample". `measure_s6` now audits landing, `/jobs/sample` and a private feed. Landing and
the sample feed must meet all four targets. The private feed must still meet Perf/A11y/BP, and its SEO is waived only
when `failing_seo_audits == ["is-crawlable"]`; any other SEO failure still fails the row. Tests in
`tests/test_scorecard.py` cover the waiver and its limits. Private feeds stay noindex.

## DR-019: Supabase durable off-box copy of user data (FROZEN, Plan A)
**Context.** SQLite on a single VM provides fast in-process queries with 0 ms network latency (DR-007), but local disk failure or instance termination risks catastrophic loss of user account data (profiles, resumes, saved jobs, fit reports, tracker history). Public job listings (~716k jobs, vectors) can be re-indexed from public ATS and RSS feeds, but user-generated data cannot. Supabase offers a managed Postgres database in eu-west-1 (Ireland) with a free tier, but the app must not depend on Supabase uptime for live traffic, nor expose sensitive user data in plaintext on a cloud database.

**Options**
- **A. Supabase as the live user database**: Query Supabase Postgres directly on user requests.
  - Rejected: Adds 50-100 ms network latency to every authenticated page request; a network outage or paused free-tier Supabase project takes down the entire application; requires rewriting ~8 core modules and their test suites.
- **B. Periodic filesystem / SQLite snapshots to S3/B2**: Periodic point-in-time database backups.
  - Rejected: Recovery Point Objective (RPO) is hours; delta writes between backups are permanently lost; restore requires operator intervention and manual database swaps.
- **C. Local SQLite primary + asynchronous outbox triggers + encrypted Supabase mirror (Selected)**:
  - SQLite remains the fast, single source of truth for all live read/write traffic.
  - SQLite triggers capture data mutations on signed-in user tables (`users`, `identities`, `identity_unlinks`, `profiles`, `saved_jobs`, `user_jobs`, `fit_reports`) into a local `sync_outbox` table. Triggers ignore guest data and public jobs.
  - An independent background worker (`joblens supa run`) polls `sync_outbox` in batches (default 200), transforms rows, and pushes them in a single Postgres transaction using the least-privilege `joblens_sync` role.
  - Field-level encryption: Sensitive fields (resume text, parsed profile JSON, job snapshots, JD text, AI match results, notes) are sealed with Fernet (AES-128-CBC + HMAC-SHA256) keyed by HKDF-SHA256 from `JOBLENS_SECRET_KEY` (info `joblens-supabase-v1`) before pushing to Supabase. Supabase stores only sealed blobs (`enc`) and non-sensitive routing metadata (`uid`, `email`, `display_name`, timestamps).
  - Resiliency: Supabase downtime does not affect local user operations; outbox rows accumulate safely in SQLite and drain automatically with exponential backoff (5s to 300s) once connectivity resumes.
  - Lazy restore on sign-in: If a user signs in on a rebuilt server lacking local records, the callback checks Supabase via `remote.user_bundle_by_identity` and restores the user, profile, saves, and reports seamlessly.
  - Free-plan pausing prevention: The worker writes a heartbeat row every 6 hours to prevent Supabase inactivity pausing.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. Supabase as live primary | 7 | 8 | 8 | 4 | 7 | 69.5 |
| B. Periodic S3/B2 snapshots | 6 | 9 | 9 | 8 | 5 | 73.5 |
| **C. SQLite primary + outbox triggers + encrypted Supabase sync** | 9 | 10 | 10 | 8 | 9 | **92.5** |

**Decision: C.** Local SQLite primary maintains 0 ms internal latency, zero coupling to cloud network availability, and complete operational independence. All sensitive data is client-side encrypted before crossing the wire. Operator CLI tools (`joblens supa migrate | run | push-once | backfill | verify | restore`) provide complete lifecycle management.

## DR-020: User-level data ownership across devices (guest data cascades) (FROZEN, Plan A)
**Context.** The initial data model tied profiles and fit reports strictly to guest sessions (`session_id NOT NULL ... ON DELETE CASCADE`). When sign-in was introduced, signed-in users still suffered from session-bound rows: signing out or session expiry destroyed or orphaned reports, and signing in from a second device did not surface the user's active profile or feed.

**Options**
- **A. Keep session-bound data and replicate on login**: Clone rows into each new session.
  - Rejected: Causes data divergence across devices; updates on one device do not reflect on others; storage bloat.
- **B. User-level ownership for signed-in accounts, session-level for guests (Selected)**:
  - Add nullable `user_id` to `profiles`, `fit_reports`, `saved_jobs`, `user_jobs`, and `owner_user_id` to private jobs.
  - Ownership predicate (`profile.store.owned_where`): `session_id = ? OR user_id = ?`.
  - Upgrading guest data on sign-in: A guest with an uploaded resume replaces any existing profile of the user (`drop_owned_profiles`), acting identically to a resume re-upload. Cascading deletion removes obsolete fit reports citing the old resume lines (`fit_reports.profile_id ON DELETE CASCADE`), while sample-resume reports persist. Demo profiles (`web.demo.is_demo_profile`) never replace or pollute user accounts.
  - Multi-device synchronization: All devices authenticated to the same user account share the active profile, fit reports, saved jobs, and tracker. A profile re-upload on one device immediately updates all devices.
  - Sign-out safety: `POST /auth/logout` deletes only the active session token, leaving user-owned records intact with `session_id = NULL`. Other signed-in devices continue functioning normally, and subsequent logins restore full access.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. Replicate data per session | 6 | 9 | 8 | 5 | 6 | 68.5 |
| **B. User-level ownership + cascade rules** | 9 | 10 | 10 | 9 | 8 | **92.5** |

**Decision: B.** Verified by `tests/test_multi_device.py`. Signed-in accounts have durable multi-device continuity, while guest isolation and the 24-hour purge remain strictly protected.

## DR-021: Multi-provider account linking and unlinking with tombstoning (FROZEN, Plan A)
**Context.** Users may sign in via Google, GitHub, or LinkedIn. Users require the ability to link multiple OAuth identities to a single JobLens account (e.g. sign in with Google for Gmail sync, and link GitHub for developer identity). Unlinking a sign-in method must be safe: it must never allow users to lock themselves out by removing their last credential, and it must prevent unlinked accounts from silently re-linking via email matching on subsequent sign-ins.

**Options**
- **A. Allow multiple identities without unlinking**: One-way linking only.
  - Rejected: Poor user control; users cannot disconnect credentials or revoke OAuth grants.
- **B. Plain deletion on unlink**: `DELETE FROM identities WHERE provider = ? AND user_id = ?`.
  - Rejected (Vulnerability discovered in A4 review, Ruling RA4-I1): Google and LinkedIn use verified email matching (`EMAIL_LINKING`). If a user unlinks Google, a future sign-in with that same Google account would find no identity, match the verified email address, and quietly re-link the unlinked identity back to the user without consent.
- **C. Explicit link flow + last identity protection + tombstoning (Selected)**:
  - Link mode: `GET /auth/login/{provider}?link=1` initiated by a signed-in user sets `link_uid` in the signed `jl_oauth` state cookie. The callback attaches the identity (`store.link_identity`) to the existing user without creating a new session or migrating guest data. Refuses with HTTP 409 `IdentityTaken` if the identity belongs to another user.
  - Unlink guard: `POST /auth/unlink/{provider}` unlinks all identities for that provider (`store.unlink_identity`), but refuses with HTTP 409 `LastIdentity` if it would leave the user with zero sign-in methods.
  - Unlink side-effects: If Google is unlinked, any stored Gmail grant is deleted and revoked at Google (best effort).
  - Tombstone table (`identity_unlinks`, migration 0014): `store.unlink_identity` records `(provider, subject, user_id, unlinked_at)`.
  - Sign-in refusal: A subsequent direct sign-in with a tombstoned `(provider, subject)` that has no active identity is explicitly refused with HTTP 409 `UnlinkedIdentity` rather than silently re-linking via email.
  - Re-linking: Explicitly linking the provider from an authenticated session clears the tombstone. Account deletion (`DELETE /api/me`) cascades to drop all tombstones.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. One-way linking only | 6 | 10 | 8 | 9 | 5 | 75.5 |
| B. Plain deletion on unlink | 7 | 10 | 6 | 8 | 7 | 75.0 |
| **C. Explicit link flow + tombstoning** | 9 | 10 | 10 | 8 | 9 | **92.5** |

**Decision: C.** Implemented in `joblens/auth/` and migration 0014; verified by `tests/test_link_identity.py`.

## DR-022: One score per job with state (estimate / checked) and cap on the same bar (FROZEN, 2026-11-01)
**Context.** The v1 design displayed two numbers for a job: a "Match score" (first-pass rules/embeddings) and a "Fit score" (AI deep check), along with an 11-tick gauge and High/Medium/Low badges. Users were confused by having two competing numbers for the same job, and the 11-tick gauge took excessive vertical space.

**Decision.**
1. Every job has exactly one score (0-100), with an explicit state word: **estimate** (first pass based on profile and posting signals) or **checked** (deep check evaluated requirements against the resume).
2. The score bar displays the score fill (hatched for estimates, solid ink for checked), with a cap tick and hatched cap zone directly on the bar when a must-have requirement is missing.
3. Accessible sentence: "Score N out of 100, estimate" or "Score N out of 100, checked" (plus ", capped at N" when capped).
4. The feed cards are compact (≤ 240px on phone, ≥ 3 cards per 844px height), removing the repeated "not deep-checked" sentence, skill pills, and 11-tick gauge. The results header explains estimate vs checked once per page.

## DR-023: Type is Public Sans (text) + Atkinson Hyperlegible Mono (line ids only) (FIXED, 2026-10-31, owner approved)
**Context.** The "Cited" redesign (DESIGN.md v2) replaces the v1 optician world's Optician Sans + Atkinson
Hyperlegible. The brief's default text face, Atkinson Hyperlegible Next, has only a slashed zero (glyphs `zero` and
`zero.tf`, no plain alternate), so pay and ages read "₹1Ø-15 LPA", "1Ø yrs", "1ØØ points" (evidence:
`docs/design/DIRECTION-2.md` §4 and its type strip).

**Decision.** Text, display and figures in **Public Sans** (OFL 1.1, no Reserved Font Name; plain zero, ₹ present,
distinct I/l/1; tabular figures for scores, counts, ages and pay). **Atkinson Hyperlegible Mono** for line ids only
(`[L4]`, `L10`), where a slashed zero is a feature. Two self-hosted woff2 subsets copied from
`docs/design/prototype-2/fonts/` with their OFL files: `public-sans.woff2` (27.0 KB, variable 100-900) and
`atkinson-mono.woff2` (19.6 KB), 46.6 KB total, both preloaded and served immutable. Atkinson Hyperlegible Next is
not shipped (its subset stays in `prototype-2/evidence/fonts/` as evidence). The v1 font files stay on disk, unloaded,
until Plan D Task D11 deletes them. Owner (Saumya) approved 2026-10-31. Tests:
`tests/test_static_caching.py::test_fonts_are_immutable_and_preloads_match_css`.

## DR-024: Direction "Cited": citation token, verdict by shape + word + colour, lens blue accent (FIXED, 2026-10-31, owner approved)
**Context.** The v1 "optician" world (Optician Sans, duochrome red/green, magnifier and acuity-chart costume, dark
exam-room hero) scored 1/4 on minimalism and efficiency, and its red/green verdict pair was 13.4 CIEDE2000 apart
under deuteranopia (evidence: `docs/design/RESEARCH-2.md` §1.4, §5b). The product's one claim nobody else makes is
that a score is a set of checkable claims: every credited requirement cites a resume line, a requirement with no line
earns nothing, and a missing must-have caps the score.

**Options** (`docs/design/DIRECTION-2.md` §6): **A. "Cited"** (calm, white, exact, type-led; the citation token is the
brand); **B. "Ledger"** (dark, dense, Plex: dark-first hurts long reading, reads as a fintech/developer tool; its
receipt idea moves into A's report); **C. "Focus"** (ultramarine, blur-to-focus motion: colour beside Stripe, Mercury,
Huntr; aperture mark collides with Google Lens; its signature is motion, not evidence).

**Decision.** Direction A, "Cited" (DESIGN.md v2, prototype `docs/design/prototype-2/`):
- **Citation token** `[L4]` (mono, lens blue on lens tint) ends every credited line on every surface; it is a link
  that works without script, and its popover (the source line and the quoted line) opens on hover and focus and
  closes on Esc (`_macros.html` `token()`).
- **Verdict = shape + word + colour**, never colour alone: Strong `#005766` (filled disc + check), Partial `#4A5260`
  (half ring), Gap `#BD400D` (ring + cross); the gap colour is for verdicts only, never a button (`verdict()`).
- **Lens blue `#2348C9` is the only accent** (links, focus ring, token, landing footnote markers); no lamp yellow,
  no duochrome.
- Persuade pages use two grounds only (paper bands with hairlines, the ink close band and footer); the landing's hero
  object is a fictional, labelled example result (score + state + cap bar, one cited line, one gap) annotated in the
  margin. No entrance animation; `prefers-reduced-motion` turns every animation and transition off.

Evidence: `docs/design/DIRECTION-2.md`, `docs/design/RESEARCH-2.md`. Owner (Saumya) approved 2026-10-31. Shipped on
the landing in Plan D Task D3 (wave 1). Tests: `tests/test_redesign_shell.py::test_landing_is_the_cited_hero_with_an_annotated_fictional_specimen`,
`::test_landing_counts_come_from_the_stats_context`, `tests/test_redesign_v2_shell.py` (macro contracts).

## DR-025: Public address is https://joblens.club (FIXED, 2026-11-04, owner decision)
**Context.** Saumya bought `joblens.club` (registrar GoDaddy, DNS at GoDaddy: apex A record and `www` CNAME to Vercel)
on launch day and attached it to the Vercel project `joblens`. Free launch directories (SaaSHub, Uneed, StartupBase)
refuse `*.vercel.app` addresses, and one owned address is easier to trust and remember.

**Decision.**
- `https://joblens.club` is the one public address. `PUBLIC_BASE_URL` is `https://joblens.club` (envsync DEFAULTS,
  pushed to EC2 by `joblens.ops.envpush`), so canonical, og, sitemap and robots URLs, the OAuth callbacks
  (`https://joblens.club/auth/callback/{google|github|linkedin}`) and the CSRF origin all use it. DR-003's rule is
  unchanged: absolute URLs come from PUBLIC_BASE_URL only, never from the Host header.
- `www.joblens.club`, `getjoblens.vercel.app` and `joblens-azure.vercel.app` answer 308 to the same path and query on
  `https://joblens.club` (Vercel domain redirects). Links already shared on Product Hunt, LinkedIn and launch
  directories keep working, and search engines move the old address's standing to the new one.
- The OAuth apps keep the old callback URLs registered as well, so a rollback to the old address needs no provider
  change.
- Browser extension 0.1.1: default URL and host permission move to `https://joblens.club`.
- Session cookies are host-only, so sessions do not carry over from the old address: signed-in users sign in once
  more (their data is the same account), and guest sessions started there end.

## DR-026: Activation, a cited score before any sign-in (FIXED, 2026-11-05, owner decision)
**Context.** Launch day (2026-11-04, server log, distinct IPs, our own traffic excluded): about 175 visitors loaded the
landing page, 17 opened /check, 9 the sample feed, 8 the demo, 10 the upload page, and 0 uploaded a resume or
submitted a JD check. Nobody reached the product's value, a cited score. Saumya picked "Activation: a cited score in
10 seconds, sign-in only to save". North star: Weekly Activated Seekers (people who got at least one cited deep check
in the week).

**Decision.**
- G1 / R1: the landing hero shows a live example when the sample feed's cache holds 3 deep-checked rows (real open
  jobs, the fictional sample resume, each with a cited line or a cap line); otherwise today's fictional window, byte
  for byte. The landing request only reads the cache and never ranks.
- G2 / R2: an upload lands on the ranked feed, not the profile form. The first feed view starts the deep check of the
  top 10 by itself, once per profile, only when the AI step can run, through the "Deep check top 10" button's own
  code path (budget, cooldown and the guest trial checks; the trial is charged only when the check starts). It is
  disclosed before upload in the AI-step help lines. A no-AI fallback run is never auto-started.
- G3 / R3: no sign-in prompt before the first checked score. The guest "Keep this feed" invitation waits until the
  profile's deep check finished with checked results; the first-save invitation stays.
- G4 / R4: Save without a session is a sign-in popup trigger ("Sign in to save this job"); POST /saved, GET /saved
  and GET /tracker answer 401 "Sign in to save jobs" with a Sign in link that opens the same popup. With a guest
  session, saving works as before (24 h) with its invitation. No GET changes data; the popup opens only on a click.
- G5 / R6: measurement without new tracking: `python -m joblens.ops.funnel` reads the API's journald request lines
  (distinct client IPs per step per UTC day, deep-check and fit-report counts, a weekly "Activated (approx.)" line).
- R5: /check and /jobs/{id}/fit already work without an upload. R7: production is proven with one fictional-resume
  upload, deleted through /delete afterwards.

**Consequences.** A guest's first deep check (one of their free checks) is spent automatically, and the upload form
says so before the file is picked ("it uses 1 of your 3 free deep checks today unless you sign in"). Each new upload
is a new profile, so a guest who uploads three times spends the day's three checks without pressing the button. A
guest with the AI step off gets no auto check, so no "Keep this feed" invitation on the feed (the first-save
invitation still comes). The feed invitation moves later. /saved and /tracker are no longer empty pages
for visitors without a session. The funnel report is the weekly measure until analytics ships.

## DR-027: Product analytics with PostHog (FIXED, 2026-11-05, owner decision)
**Context.** Launch day brought 176 visitors and 1 resume upload, and the funnel had to be rebuilt from server logs by
IP. Nothing measures the north star (Weekly Activated Seekers) or what blocks activation. Saumya decided to add
product analytics to improve JobLens from evidence. He dropped the "no third-party analytics" promise and kept every
other privacy promise. **This supersedes the "no third-party tracking" line of DR-008** (DR-008 stays frozen as
written; its other points stand).

**Decision.** (Spec: `docs/superpowers/specs/2026-11-05-posthog-analytics-design.md`, sections 2, 5, 5.1 and 6.)
- **Where events go.** PostHog US cloud, project 712125, which both sites share; every event carries `app`. JobLens
  sends events server-side from the FastAPI app. A same-origin beacon (`POST /api/ux`) covers the few actions only
  the browser sees. JobLens is instrumented by hand (its code never goes to the PostHog wizard), with **no PostHog
  script on its pages**, and the Content-Security-Policy is unchanged.
- **Opaque ids, no `$identify`.** `v_` for a visitor: an HMAC of IP + user agent under a random daily key kept only in
  memory. `g_` for a guest session: an HMAC of `sessions.id`. `u_<users.uid>` for an account, which is the only kind
  with a PostHog person. Sign-in carries `prev_guest` instead of merging the guest into the account.
- **What events hold.** Events are snake_case `object_verb` with fixed properties (`release`, `signed_in`, `is_demo`,
  `internal`). They never hold an email or name, resume/JD/note text, a pasted or apply URL, OAuth data, a `/fit/{rid}`
  token or a raw query string. The IP is used for GeoIP and not stored (Discard client IP data). Bots and
  internal traffic are kept out of the dashboards.
- **Deletion and retention.** Guest events have no person and no content. Once the session row is purged (24 h, or
  Delete my data) and the daily key is gone (48 h), nothing links them to a cookie, an IP or a person. For a
  signed-in account, Delete my data queues a PostHog `persons/bulk_delete` with `delete_events: true`
  (`analytics_deletions`, migration 0020). The hourly purge sends it and retries until PostHog confirms. A
  `person:write`-only key (`JOBLENS_POSTHOG_DELETE_KEY`) is used. PostHog processes it within about a week.
- **Promises users now see.** Landing: "No ads, no resale" / "No ad pixels, and your data is never sold or shared."
  /privacy "What we never do": "Use ad pixels." A "Product analytics" section (`id="analytics"`) names PostHog (United
  States) and what is and isn't sent, and "Where your data is stored" points to it.

Evidence: spec above (owner decisions 2026-11-05, builder-check Q1). Tests:
`tests/test_redesign_shell.py::test_landing_privacy_line_says_only_what_the_privacy_page_says`.

## DR-028: One ranked list; icons indexable for Google (FIXED, 2026-11-06, owner decision)
**Context.** (1) The feed showed a "Your jobs" strip above the ranked list (run 5, 2026-10-30): a second layout for
the jobs a user brought in (Gmail alerts, the extension, pasted links), which also sit in the list. Saumya: "the jobs
fetched should be included in feed itself in the same layout no other above view needed". (2) Google Search showed its
default globe next to joblens.club while the portfolio showed its icon. Measured 2026-11-06: every icon URL went out
with `X-Robots-Tag: noindex` (the Vercel rule marks everything outside PUBLIC_PATHS noindex), Google's favicon service
answered 404 for https://joblens.club, /favicon.ico was an SVG (Google lists BMP, GIF, ICO, PNG, JPEG, PPM and TIFF),
and `static()` versioned files by mtime, so each deploy moved every icon URL (Google asks for a stable one).

**Decision.**
- One ranked list: brought-in jobs are ordinary cards at the place their Stage 2 score earns (badge "Your job · only
  you see it" plus how it came in). The strip partial and its CSS are gone. The Source filter gains "Your jobs (N)"
  (`source=yours`, `match.feed.YOURS_SOURCE`), shown only to someone who brought jobs in; it matches every brought-in
  job whatever its channel, public boards included. The API keeps `your_jobs`/`your_jobs_total` (N comes from it).
- Icons: `vercel.ICON_PATHS` (the root icon paths and the four /static icon files) get `X-Robots-Tag: all`; the rest of
  /static stays noindex. /favicon.ico is a real 16/32/48 px ICO of the J-loupe (`static/favicon.ico`, rendered from
  favicon.svg) and base.html names it first. `static()` versions are the first 10 hex of the file's sha256, so an
  unchanged file keeps its URL across releases.

**Consequences.** Every static URL changes once with this release (one cache refill). The Vercel rewrite deployment
must be regenerated (`joblens.cli ops point-vercel --cloudfront`) for the icon headers to reach the edge. Google
refreshes favicons on its own schedule (days to weeks); requesting indexing of the homepage speeds it up.

Evidence: tests `tests/test_search_favicon.py`, `tests/test_feed_one_list.py`,
`tests/test_feed_userjobs.py::test_brought_in_jobs_live_in_the_ranked_list_at_their_score`.

## DR-029: Gmail connect off; job alerts arrive by forwarding instead (2026-11-06, owner decision)
**Context.** "Connect Gmail alerts" asked Google for `gmail.readonly`. Google classes every Gmail read scope as
RESTRICTED: until the app passes Google's review plus a paid, yearly third-party security assessment (CASA, about
$675-$855 a year at TAC Security's November 2026 list prices, 3-8 weeks), every visitor who tries it sees "Google
hasn't verified this app", and the project may serve 100 users in its whole lifetime (the cap never resets). Google
also approves Gmail scopes only for listed use cases, so approval was not certain. Plain Google sign-in asks only for
`openid email profile` and shows no warning. On 2026-11-06 one account (the owner's) held a Gmail grant.

**Options.** A: verify (review + CASA every year) and keep one-click connect. B: give each user a private forwarding
address on JobLens's own domain and one Gmail filter; JobLens reads only the alerts the user forwards and never asks
Google for Gmail access.

**Decision: B** (Saumya: "Go for the option B then").
- `JOBLENS_GMAIL_CONNECT` (default off; blank = off): while off, `/api/auth/providers` reports `gmail: false`,
  `/auth/login/google?gmail=1` is the "coming soon" page and never reaches Google, and the /connect card announces the
  forwarding address instead of asking anyone to sign in for Gmail. The sign-in dialog, landing promise and account
  page stop promising Gmail sync. Plain Google sign-in is unchanged.
- A grant stored before the switch keeps its Sync button and Disconnect (no consent screen is involved); Delete my
  data still revokes it with Google. Turning the flag on restores the old flow (rollback path; the auth suite keeps
  testing it with the flag on).
- The forwarding inbox (receiving mail on a joblens.club subdomain, per-user addresses, Gmail's forwarding
  confirmation, parsing with `joblens/alerts/parse.py`) is a separate build with its own spec.

## DR-030: Alerts arrive at a per-user forwarding address (SES -> S3 -> poller) (2026-11-06, owner decision)
**Context.** DR-029 turned off Gmail connect because Gmail read scopes are restricted (warning screen, 100-user cap,
yearly paid assessment). The owner picked option B: each user forwards the job alerts they already get to a private
JobLens address. Three ways to receive the mail were weighed (spec section 3): an SES receipt rule into S3 read by a
poller, SES -> SNS -> an HTTPS webhook, and Cloudflare Email Routing with a Worker. The webhook routes need a public
inbound endpoint that bypasses the origin lock, and they lose mail while the API is down. Cloudflare would split DNS
across two providers.

**Decision.** (Spec: `docs/superpowers/specs/2026-11-06-alert-forwarding-inbox-design.md`; how it works:
[user-sync.md section 4](user-sync.md#4-forwarding-address).)
- **Pipeline.**
  - MX `alerts.joblens.club` -> SES inbound in ap-south-1.
  - Receipt rule `joblens-alerts` (spam and virus scan) -> `s3://joblens-inbound-788575282739/incoming/`, with a
    1-day lifecycle.
  - `joblens-alertsinbox.timer` runs `joblens alerts poll-inbox` on EC2 every minute. It reads each object, runs
    `inbound.process_message`, then deletes the object (unless the answer is `retry`, see below).
  - Jobs enter through `add_user_job_in_tx(via="email")`, inside one transaction per message. They carry the Gmail
    alert badge ("From your <platform> alert"; source `user_email` reads "Your alerts").
  - The whole feature is behind `JOBLENS_ALERTS_INBOX` (default off). App code never creates AWS resources;
    `deploy/aws/inbound.py` does, idempotently.
- **Address.** `<10 random chars>@alerts.joblens.club` from `secrets.choice` (no l/o/0/1, about 50 bits). The address
  is a secret: it is never logged, never in analytics and never in an exception text.

Rulings (ledger, 2026-11-06):
- **DKIM.** The domain uses BYODKIM with selector `jl1` (a 1024-bit key generated locally, private key never printed).
  This let the owner add DNS before the AWS sign-in. If this is wrong, switch to Easy DKIM with 3 new CNAMEs.
- **One live inbox per user.** A partial unique index allows one live row per user, not a plain `UNIQUE(user_id)`.
  The rotation on turn-on needs the old rows kept as turned off.
- **No Supabase sync.** `alert_inboxes` is not in `TABLE_ORDER` and has no outbox trigger. The address is a secret
  and cheap to recreate. After a restore, the user gets a new address and updates the Gmail filter.
- **DKIM pass required.** Job mail needs SES's DKIM pass for the From domain (or a parent of it), and the From domain
  must be a known alert sender. SPF never counts for an alert. A sender without DKIM is dropped as `not_an_alert`.
- **SES's own block only.** Only headers in SES's prepended block (above the topmost `X-SES-RECEIPT`) are trusted.
  The block must use one line ending throughout (all CRLF, or all LF with no CR); otherwise there is none. SES's
  `Authentication-Results` is read raw. All of its results are void unless: every clause head is one of `spf`,
  `client-ip`, `envelope-from`, `helo`, `dkim`, `dmarc`, none repeated except `dkim`; there is exactly one `spf=`
  clause and one or more `dkim=` clauses, all adjacent (one per signature: ESPs double-sign); `dmarc=` is at most
  once and last; every `header.i` / `header.d` / `header.from` is clean; every HELO is one hostname or IP literal,
  checked on the raw text (it ends at `;`, a space or the end, no parenthesis) and equal (ignoring case) to the
  token in SES's own `Received: from <helo> (`, which must be one clean host or IP literal followed by one space
  and `(` (a HELO with spaces passes the first check but never this one); a dkim clause is exactly SES's
  documented shape, `dkim=<result>` plus ONE `header.i=@<domain>` or `header.d=<domain>` (or `dkim=none` alone),
  with no comment anywhere in it and no fold inside it (a signer's `i=` with spaces, copied raw, cannot add a
  `header.s` / `header.b` / `policy.*` / second signer token: fix E); no comment holds `;` or `=` or
  nests, no `;` is glued to the next text, and there is no encoded word or quoting. Any `dkim=pass` clause for the
  From domain (or a parent) is a DKIM pass.
- **Recipient.** The inbox is picked by SES's own `Received ... for <addr>`, and only the part after
  `by inbound-smtp...` counts. `X-Forwarded-To`, `Delivered-To`, `To` and `Cc` are a fallback only when SES's block
  has no `for` after `by inbound-smtp...` (no such line, or one without a `for` there).
- **Forwarding stamp.** The stamp must come from Gmail's `+caf_=` envelope sender with SES `spf=pass` for that exact
  sender, equal to SES's `Return-Path`. Two shapes are accepted: `spf=pass ... smtp.mailfrom=<sender>`, or AWS's
  `spf=pass client-ip=<ip>; envelope-from=<sender>; helo=<host>`. It must equal the mailbox the user confirmed.
  `X-Forwarded-For` is never used. If real SES objects use another header shape, every mail fails closed; that would
  show in the live check.
- **Confirmation.** The card shows Gmail's code and Google's confirmation link (https only, decrypted only for the
  owner), plus an "I've confirmed it" button that names the mailbox the card showed. JobLens never opens the link
  itself, so the user stays the one who approves forwarding of their own mail. Gmail's confirmation mail is recorded
  only with SES's DKIM pass for google.com AND exactly one `dmarc=pass header.from=google.com` (fix F: DMARC aligns
  on `d=`, never `i=`, and google.com is `p=reject`, so this closes any forge that needs SES to report
  `header.i=@google.com` for another domain's signature; job mail unchanged, it needs the `+caf_` stamp). The parser
  was checked against the real SES header shape of two public samples (2024 ap-northeast-1, 2025 us-east-1).
- **Turn on after turn off gives a new address.** A forgotten Gmail filter can never feed the feed again.
- **No bounces.** Mail to an unknown or turned-off address is deleted unread. Nothing is sent from JobLens.
- **Signed-in users only.** Guests get 401 on every route; guests keep the manual import.
- **Database errors keep the mail.** An S3 read error, or a `sqlite3.OperationalError` / `DatabaseError` (not an
  `IntegrityError`) anywhere in `process_message` (recipient lookup, jobs transaction, confirmation), answered with
  status `retry`, leaves the object for the next run. It is
  retried every minute and dropped (counted as `errors_dropped`) once it is more than 6 hours old. Any other
  exception rejects the mail as `error` and deletes it, so a poison message is not retried. The day's quota is taken
  inside the jobs transaction, so a retry never uses quota. The poller's JSON line has `ok` false when the run failed
  or left any object behind.
- **Gmail auto-forwarding only in v1.** Outlook or Yahoo rules and a hand-clicked Forward re-send the alert as the user,
  so its original DKIM no longer proves the sender.
- **Limits.** 200 messages per inbox per UTC day. On the web routes, 30 POST or DELETE requests per hour per client.
- **Going live.** `JOBLENS_ALERTS_INBOX=1` in `~/.hermes/.env`, `python -m joblens.ops.envpush` (the flag is on the
  EC2 allow-list, pushed only when set; the domain and bucket keep their code defaults), then
  `sudo systemctl enable --now joblens-alertsinbox.timer` on EC2.
- **Follow-ups, not built in v1** ([user-sync.md section 4](user-sync.md#follow-ups-not-built-in-v1)): the spec's
  7-day expiry of the pending link (today cleared on confirm or turn off only; shown only to its owner), the spec 6.4
  alarm (no mail for 7 days, 3 failed runs), stuck `retry` objects delaying newer mail when more than `--max` (200)
  are stuck, the duplicated `#gmail-tool` markup and the double `alerts_inbox_created` event.

**Consequences.**
- Users get alert jobs without any Google consent screen. Setup takes three Gmail steps on a computer (add the
  forwarding address, confirm the code, create the filter); phone users are told so.
- Forged, replayed or misaddressed mail is deleted unread and counted by reason. Personal mail caught by a broad
  filter is never stored: only parsed job fields and counters are kept.
- Up to about a minute of extra latency (the timer). Mail survives API downtime in S3 for a day.
- The trust checks depend on SES's header shapes. No real SES sample could be captured before go-live (outbound
  port 25 is blocked from the VM and EC2), so the live check with an SES-shaped object and the owner's first real
  forwarded alert are the proof. A mismatch fails closed and shows up as `not_confirmed_mailbox` or `not_an_alert`
  counts in `logs/alertsinbox.jsonl`.
- New operating pieces:
  - the bucket, the SES identity and the rule (`deploy/aws/inbound.py --check`);
  - the timer;
  - two GoDaddy DNS records (MX and the `jl1._domainkey` TXT).

Evidence: tests `tests/test_alert_inbox_store.py`, `tests/test_alert_inbound.py`, `tests/test_alert_poller.py`,
`tests/test_alerts_inbox_web.py`, `tests/test_inbound_infra.py`; ledger `.superpowers/alerts-inbox/progress.md`.

## DR-031: Free Nemotron leads the model chain; NVIDIA and Groq providers (2026-12-03, owner decision)
**Context.** Deep check (stage 3 JD Fit on the top 10) and the background resume parse depend on the free model
chain. On 2026-12-03 Saumya reported deep check failing and asked for free models such as Nemotron to be wired in.
The chain was Gemini only (two free Google projects); the OpenRouter key had been dead since 2026-11-03.

**Decision** (Saumya: "integrate free AI available like neotron and others").
- New providers in `joblens/llm.py`: `nvidia` (NVIDIA API Catalog, `https://integrate.api.nvidia.com/v1`,
  `NVIDIA_API_KEY`) and `groq` (`https://api.groq.com/openai/v1`, `GROQ_API_KEY`, opt-in through `JOBLENS_LLM_MODELS`).
- Default chain: Nemotron 3.5 Super, Nemotron 3 Ultra and Nemotron 3.5 Lightning on NVIDIA; the same three plus
  Gemma 4 31B on OpenRouter's free tier; then every Gemini entry as before. Ids checked against both providers' public
  model lists on 2026-12-03. A provider without a key is skipped, so the chain runs on any subset of keys.
- NVIDIA gets a JSON-only system message instead of `response_format` (support varies by model), and a leading
  `<think>` block is stripped before parsing. Cache, cooldowns, the 600 calls/day cap and the kill switch are unchanged,
  and every feature still works without an LLM (DR-004).
- `NVIDIA_API_KEY` and `GROQ_API_KEY` join `envsync.COPY`, so envpush can take them to the server.

## DR-032: Slim served catalog on Supabase Postgres + Turso, for a serverless feed (2026-12-03, owner decision)
**Context.** The owner wants JobLens off AWS and on Vercel at $0. The feed's stage 1 needs the whole open catalog
(SQLite FTS5 plus about 1.1M float16 vectors in mmap'd `.npy` files), which no free serverless tier can hold in a
function. Free stores checked on 2026-12-03: Supabase Postgres 500 MB per project, Turso 5 GB storage with 500M row
reads a month, Cloudflare D1 500 MB per database. Turso as the search engine was ruled out (its vector index build
locked the database for over 5 minutes on the sample). The owner chose a second Supabase project (Tokyo,
`aws-0-ap-northeast-1`) and the slim design.

**Decision.**
- **Postgres `cjobs`**: the raw job columns (same names and text timestamps as SQLite `jobs`, so stage 2 sees the
  same dicts), derived filter columns, a GIN index on `to_tsvector('simple', title)`, and `title_bits bit(384)`
  (sign bits of the bge-small title vector). Stage 1 runs there: title keyword search (strict, then relaxed),
  Hamming-distance title search, and the local (city) channel, each with every hard filter in SQL.
- **Turso `jvec` / `jdesc`**: float16 title and description vectors and zlib-compressed descriptions, read by id for
  the candidates only, so stage 2 scores with exact cosines.
- **Dropped:** the description channel and description keyword matching (no slim equivalent).
- `joblens catalog-sync` pushes the visible jobs by content hash. `feed.rank_all(catalog=...)` and
  `JOBLENS_CATALOG=pg` switch the feed to the catalog path. Stage 2 is the same code on both paths.

**Measured on the 54,430-job sample** (70 fictional eval profiles, `evals/match/compare_catalog.py`):
- **Ranking:** catalog vs SQLite overlap@10 is 0.923 mean and 1.0 median. The SQLite top 1 stays in the catalog's
  top 10 for 98.6% of profiles, and the top 3 for 96.7%. The simulation in SLIM_DRIFT.md predicted 0.933.
- **Filter parity:** the live test (marker `supabase`) shows `filter_sql` selects the same jobs as `JobMeta.mask`.
- **Size:** Postgres 699 B a job (after storing region words instead of country lists, dropping source URLs equal
  to `canonical_url`, and an 8-byte hash), so about 450 MB at 640k jobs: inside the 500 MB tier, with little room.
  Turso is about 3 KB a job compressed.
- **Sync:** the first sync took 23 minutes, bound by Turso writes. A sync with no changes takes 9 s.
- **Vercel preview** (project `joblens-catalog-preview`, region hnd1): warm server time 1.2-1.8 s, of which the
  Postgres stages took about 100 ms. Turso (Mumbai, function in Tokyo) took 1.0-1.8 s.

**Open.**
- Move Turso to Tokyo, next to the function and Postgres.
- Measure the real catalog size on EC2 (640k is an estimate).
- Measure the Hamming scan at full size: it is a sequential scan, because `LEAST` over several queries cannot use
  an HNSW index.
- Move the SQLite user layer (sessions, profiles, saved jobs) to Postgres before the product itself can leave EC2.

## DR-033: User layer on Turso; the app on Vercel; collection and purge on GitHub Actions (2026-12-04, owner decision)
**Context.** DR-032 moved the served catalog off EC2, but sessions, profiles, saved and tracked jobs, fit reports
and usage still lived in the EC2 SQLite file, and collection ran on EC2 timers. The AWS credits end in early
January 2027, and the owner wants JobLens on free tiers with no AWS. Choices made on 2026-12-04: user data on
Turso (SQLite dialect, so the schema and queries carry over unchanged) rather than Postgres; the repo public, so
Actions minutes are free and collection can run on a schedule; email alerts off (DR-030 is parked).

**Decision.**
- **User layer:** a Turso database (aws-ap-south-1) reached through `joblens/dbx.py`, which gives the
  `sqlite3.Connection` surface the app uses over the libSQL client. `db.connect()` picks it when
  `JOBLENS_DB_PATH` is a `libsql://` URL. Serving paths that opened the file directly now go through the shared
  connection or `connect_readonly`.
- **App:** the real FastAPI app as one Python function on Vercel (`deploy/vercel/app/`, region bom1), with
  `JOBLENS_CATALOG=pg` and no background workers. `JOBLENS_ORIGIN_KEY` is not set there (it 403s anything that
  did not come through CloudFront).
- **Collection:** `.github/workflows/collect.yml` restores a jobs-only collector state (no user rows, no FTS,
  descriptions only for visible jobs; `joblens/ops/ingest_state.py`) from the Actions cache, ingests one source
  group, embeds, pushes the diff with `catalog-sync` (5,000-job chunks, Turso retries, a time budget), and saves
  the state. Schedules: feeds every 2 h, ATS twice a day, Workday daily. It runs on schedule only once the repo
  variable `COLLECT_ENABLED` is 1.
- **Purge:** `.github/workflows/purge.yml`, hourly against the Turso user DB, gated on `USERDB_LIVE` = 1, which is
  set at the cutover so it never purges a database the server still writes.
- **Cutover copy:** `joblens/ops/userdata.py` exports the user tables plus the jobs they reference from the server
  file (stdlib only, read-only), and `import --replace` clears the target children-first (a remote libSQL
  connection does not keep `foreign_keys=OFF` between statements) and inserts parents-first, then runs a
  foreign-key check.

**Measured.**
- Tests: `tests/test_userdata.py` passes on SQLite and on libSQL. A synthetic export imported into the real Turso
  user DB in 2.3 s with matching counts.
- Vercel preview, 2026-12-04 (times include about 1 s of CLI overhead): resume upload 3.5 s, first feed 6.9 s,
  second feed 1.9 s, job page 1.8 s, save and saved page 1.5 s each.
- Actions feeds run 47287955913: ingest 4.4 min, embed 6 s. The full catalog load is bound by Turso writes at about 5,000 jobs
  per 2.25 min.

**Open.**
- The catalog Postgres is in Tokyo while the function and both Turso databases are in Mumbai: the feed pays one
  cross-region hop per Postgres stage.
- Email alerts stay off until a non-AWS inbound path is chosen.
- Supersedes DR-032's last open item (the user layer goes to Turso, not Postgres).

**Addendum (2026-12-04, cutover).** The first production deploy (11:41 UTC) timed out at full size (578,870
jobs) and was rolled back to EC2 within about 10 minutes. Two full scans on the free-tier Postgres were the cause:
the landing stats (about 100 s) and the dense title channel (16-19 s per channel, twice per feed). Fix (`bb28f90`):
- `catalog-sync` records the landing figures in `catalog_meta` ('stats', from the collector's SQLite) and publishes
  id + title sign bits + city to Turso (`jbits`, 71 chunks, about 30 MB; `joblens/catalog/bits.py`). The function
  loads it once, ranks by Hamming distance in numpy, then applies the hard filters in Postgres by primary key.
  Same ids as the SQL on all 6 checks. `catalog-sync --bits-only` rebuilds both from Postgres.
- Production after the fix (joblens.club, times include about 1 s of CLI overhead): home 0.4 s, upload 4.1 s,
  first feed on a cold instance 14.4 s, feed again 2.4 s, job page 2.4 s, save 1.6 s.
- Cutover at 12:26 UTC: the user layer re-exported read-only and imported with matching counts on every table
  (5 users, 10 sessions, 5 identities, 4 profiles, 91 private jobs). Purge and scheduled collection are on
  (`USERDB_LIVE`, `COLLECT_ENABLED`). The first collection run on the new code took 8 minutes (1,049 upserted,
  1,064 removed, bits republished).

## DR-034: AI work on serverless runs one leased step per tick request (2026-12-05)
**Context.** After the move to Vercel (DR-033) every AI feature that worked "in the background" stopped finishing.
The fit report, the feed's deep check and the AI resume read all handed their work to a thread or a Starlette
background task after the response. A serverless function is frozen once its response is sent, and the next poll
can land on another instance.

**Evidence (joblens.club, 2026-12-05, fictional inputs).**
- A fit report with the sample resume stayed `running` and was shown as `error (stale)` at 249 s; its polls were
  answered by different instances.
- An uploaded text resume stayed at `llm: pending` for the 150 s the probe waited.
- The free Nemotron chain takes 16 to 40 s per call (resume parse 28 s, requirements 16 s, match 25 s, tailoring
  40 s), so the old budgets (100 s + 50 s for a report, 90 s for a deep check) never fitted one 60 s function call.

**Options.**
- **A. Keep the threads and raise the function limit.** Does not help: the thread is frozen with the instance.
- **B. A queue plus a worker (a cron job or a second service).** Works, but adds a paid or always-on part, which
  DR-033 just removed.
- **C. Step per tick (chosen).** The page already polls. While a row is active the page also posts a "tick"; each
  tick that gets the row's lease runs one bounded step inside the request, and the result of every step is stored.

**Decision.** C.
- `joblens/jobsteps.py`: the lease is one conditional `UPDATE` (atomic on SQLite and Turso); `attempts` counts the
  leases, so a row whose steps keep dying ends as an error and never hangs. `JOBLENS_BACKGROUND=steps` turns it on
  (set in `deploy/vercel/app/api/index.py`); the thread path stays the default for a long-lived server and the
  existing tests.
- Steps: the resume read is one step; a fit report is the fit (requirements + match), then the tailoring; a deep
  check is the ranking, then as many of the top N as fit in a step, with unfinished jobs checked again by the next
  tick (finished model calls are cached).
- Routes: `POST /api/profile/{id}/tick`, `POST /fit/{rid}/tick`, `POST /api/feed/{id}/rerank/tick`; 200 means
  "still running, tick again", 286 means nothing more to do. Owner checks as on the status routes.
- The page script (`app.js`) loops on the `data-tick` URL of an active panel, one loop per URL.
- A model call is now cut to the caller's deadline, and a call cut that way does not put the model in cooldown.
- Limits: step budget 65 s, per-call timeout 60 s (was 40 s), function `maxDuration` 120 s (was 60 s), lease 135 s.
  Vercel's documented maximum on the Hobby plan with fluid compute is 300 s ("Configuring Maximum Duration for
  Vercel Functions", vercel.com/docs, read 2026-12-05).
- Migration 0022 adds the lease columns. It only adds columns, so the previous deployment keeps working on the
  migrated database.

**Costs.** Work only moves while a page of its owner is open (a closed page continues on the next visit). A browser
without JavaScript gets no AI result in steps mode, as it got no polling before. The rate limiter and the model
cooldowns are still per instance.

**Measured (local server in steps mode, real Nemotron chain, 2026-12-05).** Resume read done in one tick (28 s).
Fit report done in two ticks (41 s + 40 s) with AI tailoring.

## DR-035: Interview prep uses the paid Claude API, capped (2026-12-05)
**Context.** The owner asked for one new feature: for the jobs a user is applying to, a company brief and the
questions an interviewer is likely to ask, generated with the Claude API from the job description and a company
profile. DR-004 allows free AI providers only, and `joblens.llm.parse_models` enforces that.

**Owner decisions (2026-12-05).** Every signed-in user gets 10 packs; the company profile comes from Claude's web
search with cited sources; the model is Claude Haiku 5.5 (`claude-haiku-5-5`).

**Decision.**
- DR-004 stays in force for everything else. Interview prep is the one exception, with its own client
  (`joblens/prep/claude.py`, the official `anthropic` SDK), so the free chain's guard is untouched and no other
  feature can reach a paid model by configuration.
- Two calls per pack, each one leased step on a tick request (DR-034): (1) the company brief, with the server-side
  web search tool (at most 3 searches), skipped when a brief under 30 days old exists for the company; (2) the
  questions, with a JSON schema. Source links are read from the search result blocks the API returns, never from
  the model's prose.
- Checks in code: a question may point only at a resume line id that exists; fewer than 5 usable questions, a
  refusal, a truncated answer or an API error gives the rules pack instead.
- Rules pack (PRODUCT.md: every AI feature has a fallback and says so): template questions from the user's fit
  report requirements, or from the job description's requirement sentences, plus standard questions. It is
  labelled, states no company facts and uses no slot.
- Limits: `JOBLENS_PREP_USER_PACKS` (10 per user, for life; opening a pack again is free; a rules pack or a failed
  pack does not count), `JOBLENS_PREP_MONTHLY_PACKS` (300 site-wide per calendar month, UTC), kill switch
  `JOBLENS_PREP_ENABLED`, model `JOBLENS_PREP_MODEL`. Without `ANTHROPIC_API_KEY` the feature serves the rules
  pack. The owner also sets a monthly spend limit in the Anthropic Console.
  `JOBLENS_PREP_WORKSPACE_ID` names the workspace when the key is an organisation-level key (2026-12-05: the
  owner's key is one; the API rejects its calls without the `anthropic-workspace-id` header).
- Personal data: signed-in users only. Sent to Anthropic: job title and description, company name, the user's fit
  report verdicts for the job, and the numbered resume lines only when the user leaves the box ticked and the
  profile's AI step is on. Stored: the questions and resume line ids (no resume text), token and search counts.
  The company brief is shared across users and holds company facts only. Analytics events carry status and counts.
- Making a pack moves an untracked or saved job to Applied in the tracker; the form says so.

**Not done here.** A per-IP rate bucket (the per-user cap and sign-in bound the cost); cost per pack is unmeasured
until `evals/prep` runs with a key.

**Verdict.** FROZEN.

**Addendum (2026-12-07): the pack is a page to practise from, and the overflow is fixed.**

- Overflow, two causes, both seen in a browser at 360, 768 and 1280 px before the fix. (1) The question list and
  the brief were grids whose items could not shrink, with no `overflow-wrap`: one long unbroken string (a URL in a
  resume line, a quoted identifier) made every question in its group wider than the screen. (2) On the start form
  the app-wide `.check-form input { width: 100% }` stretched the checkbox to the form's width and pushed its label
  off the panel at every width. After the fix the same check finds no element past its panel on the pack, the
  rules pack, the start form and the index at the three widths.
- Layout: a reading column with an in-pack navigation (progress, the groups with their counts; a side list from
  1000 px, a sideways chip row below). Each question keeps its hints ("Why it is likely", "Answer from your
  resume", "Tip") in one `<details>`, open by default.
- Practising: a "Practised" tick and a note (2,000 characters) per question, saved with the pack in
  `interview_preps.progress_json` (migration 0024), keyed by `prep.store.qkey` (group and question text). One
  atomic `json_set` per save. `POST /prep/{id}/q/{key}` is owner-checked and refuses a key that is not in the pack;
  it works as a plain form post without JavaScript. Making a pack again clears its marks. "Hide hints" (remembered
  in the browser) and "Print or save as PDF" need JavaScript and are hidden without it.
- While the pack is written the page names the two steps and shows the company brief as soon as it is stored.
- Personal data: the notes are the user's own text. They stay on the pack row (deleted with the pack, the job and
  the account), are never sent to the AI and never enter analytics. The privacy page says so.
- No new AI call, no change to the prompts, the model or the limits.
- Not checked: the signed-in pack page on joblens.club itself (no test account was made in production this
  time); it was checked on a local copy with fictional packs.

## DR-036: Production repair pass (2026-12-05)

**What was wrong (production logs and a signed-in walk, 2026-12-05).** The owner's first real session after the
move to Vercel: a 17.5 s first feed, a 500 on `/connect`, a deep check that ran one 59 s step and then stalled, and
no way to find interview prep. Nothing behind sign-in had been exercised on production before.

**Decision.**
- **Nemotron reasoning off** (`joblens/llm.py`, `chat_template_kwargs.enable_thinking = false` on NVIDIA calls;
  `JOBLENS_NVIDIA_THINKING=1` turns it back on). The reasoning pass was most of every call: 12 to 34 s with it, 2 to
  5 s without, on the real extract and match prompts. Labelled set after the change: 10/10 bands, Spearman 0.843
  (0.85 with reasoning), 0 credit without evidence, 4/4 gap detection, 0/40 invented numbers, 10 jobs in 14 s
  instead of about 130 s (`evals/jdfit/REPORT.md`). The AI resume read uses the same client; its own eval was not
  rerun.
- **Work survives a page change** (`static/app.js`): active tick URLs are kept per tab in sessionStorage and every
  page resumes them; a quick 200 (another request holds the step) waits 3 s instead of 0.6 s. Before, leaving the
  feed stopped the deep check for good, because on Vercel only tick requests do work (DR-034).
- **Static files on the CDN** (`deploy/vercel/app/build.sh` copies `joblens/web/static` to `public/static`;
  cache headers in `vercel.json` mirror `web.static_cache_control`). A page view was about ten function calls,
  several of them cold starts on fresh instances; it is now one.
- **`/connect`** no longer needs `extension/manifest.json`, which the Vercel bundle does not ship: the version
  falls back to the zip in `static/extension/`.
- **Interview prep is findable**: a `/prep` page in the nav (packs made, tracked jobs without one, packs left; a
  guest sees what it is and a sign-in button), and the link on every job page, the feed's side panel, the fit
  report, saved and tracker cards (Saved stage included) and the landing page. Before, the only links sat behind a
  finished deep check or an Applied job.
- Logs: one `feed ranked` line with stage timings per uncached ranking, and the reason on a failed sign-in.
- **Company brief (same day, after the first signed-in pack on production came back empty)**: the brief uses the
  basic search tool `web_search_20250305`. With `web_search_20260318` Haiku answered "Not found" on every line for
  a real company in about half the calls; the basic tool gave a sourced brief 6 of 6 times in 7 to 10 s. A brief
  with no source pages or no supported line is retried once on the next tick and is never cached or shown.
- **First feed (same day)**: the dense search ranks the bit index once per search and asks Postgres only about ids
  it has not asked about, widening by doubling. Ranking is now under 150 ms; what remains of a 17 s first feed for
  a new profile is cold row reads in the catalog Postgres (the same query drops from 1.9 s to 0.5 s once warm).
  Fix (same day): a covering index `cjobs_filter_x` on `(id + 0)` with the filter columns, and the pool filter
  queries by that key, so Postgres answers from a 42 MB index and reads no table rows (6000 cold ids: 3.9 s by
  primary key, 0.96 s from the index, same rows). Catalog database size 447 MB of the free tier's 500 MB: there
  is room for this index and little else.

  Second fix (2026-12-06): the index did not move the first feed (18.7 s on a fresh function, 7.1 s on a repeat).
  Stage timings from `GET /api/feed/{id}` on the live site show why: a warm function ranks a new profile in 2.0 s,
  and a fresh one pays three loads inside its first feed, one after another: the embedding model (1.9 s), the
  Postgres connection (1.9 s with the first query) and the title index download from Turso (about 3 s in the
  function, 10 s from a laptop). The cost belonged to the instance, not to the profile or the query. First
  attempt (PR 9, live for about five minutes, rolled back): the upload and the resume tick started the loads in a
  background thread and `get_backend()` started the index download unjoined. Measured with it live: upload
  13.5 s, first feed 19.4 s. Likely cause (no runtime logs were available to confirm it): a serverless function
  is frozen after its response (DR-034), so the loads stopped half way with their locks held. Second attempt (PR 10): `catalog/warm.py` runs the three loads side by side and every caller waits for
  them. The feed calls it first, so a cold feed waits for the longest load, not the sum; the upload page calls
  `GET /api/warm` on load, so the function is usually ready before the resume is read. Nothing is started that
  the request does not wait for.

  Third fix (2026-12-06): with the start-up cost gone (a brand-new function's first feed 4.0 s for a resume
  whose pages Postgres had cached), a resume with other titles still took 7 to 21 s on a warm function. The
  time is Postgres reading pages it has not cached, at a few milliseconds each on the free tier, and each new
  resume asks for different pages, so repeated tests with one resume hid it. Two queries carried it. (1) The
  pool filter: 2.4 to 9.5 s per feed even from the covering index. The filter columns now travel with the title
  index (`jfilt` in Turso, `bits.FiltIndex`), the mask is computed in memory and the dense channel asks Postgres
  nothing; on 20,000 live rows and nine preference sets it selects exactly the rows the SQL does, and stage 2
  still re-checks every candidate. Salary floor, dealbreakers and the source filter keep the Postgres path. An
  index published before this change has no `jfilt` and keeps it too; `catalog-sync` republishes once.
  (2) The keyword query: a target title that reduces to one word ("Graduate Engineer Trainee" to engineer)
  matched 56,000 titles and ranking read all of them (10 to 15 s). One-word titles now only top the list up,
  unranked, with a LIMIT (`Q.title_tsqueries`): 10.6 s to 2.1 s on the same resume, same 223 ranked ids first.
  Where few jobs pass the filters the top-up still scans every match (a nurse in India: 3 s cold); that case
  is unchanged, not improved.

  Fourth fix (2026-12-07, Saumya's decision): the keyword query still read every title match from the table
  before the country filter threw 95 percent of them away (India is 4.3 percent of the catalog); 8.2 s once on
  a cold database for "Marketing Manager". A combined index `cjobs_cc_title_fts` (btree_gin: the country
  expression and the title vector, 14 MB, built concurrently in 46 s) lets Postgres fetch only the rows of one
  country, and the keyword query asks one country at a time (`Q.keyword_arms`, UNION ALL, ranked once outside).
  Same ids in the same order as the single query on three resumes; cold runs 0.7 to 1.5 s. The old title index
  `cjobs_title_fts` and the covering index `cjobs_filter_x` are dropped: the pool filter in Postgres now runs
  only for salary floor, dealbreakers and the source filter, by primary key.

**Verdict.** FROZEN.

## DR-037: Checked jobs in their own group, estimates shown as bands (2026-12-08)

This decision amends DR-022 (one score per job with a state word) and RA-3 (page 1 ordered by the score each card shows).

### Context

`docs/design/RESEARCH-3.md` reports two live guest walks with fictional resumes on 2026-12-08. On one, the top-10 estimates were 77.4 to 81.7 (mean 79.1). The deep check put the same jobs at 25 to 68 (mean 42.0), a mean drop of 37.1 points. The other walk and the public sample feed followed the same pattern.

The two numbers measure different things:
- **The estimate** adds seven posting and profile signals.
- **The checked score** credits only cited resume lines, and caps a job when a must-have is missing.

Both were shown on one 0 to 100 bar and sorted together. As a result:
- The deep check read as a downgrade.
- After it finished, the ten cited jobs fell below unchecked estimates.
- The same feed showed two different orders within a minute: one in the live view and one after the automatic reload.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** Checked jobs in their own group at the top, sorted by checked score. The rest follow in Stage 2 order, with the estimate shown as a band (High 75+, Medium 60 to 74, Low under 60), never as a number. The finished check stops reloading the list; "Show checked jobs first" regroups it when the user asks. | 9 | 10 | 9 | 8 | 9 | **91.0** |
| **B.** The same groups, but estimates keep their numbers. | 6 | 10 | 9 | 9 | 6 | 80.5 |
| **C.** Calibrate the estimate to the checked scale with an offline mapping, and keep one list. | 7 | 7 | 9 | 4 | 7 | 69.5 |

### Decision

**A.** Saumya chose it on 2026-12-08.

- **Code:** `view.split_checked`, `view.estimate_band`, the `band()` macro, the two lists in `partials/feed_results.html`, and `regroup` in `_deep_response`.
- **Match filter:** now reads in bands: Any, "Medium or high" (`min_fit=60`) and "High only" (`min_fit=75`). Old links with 50, 70 or 80 fall back to Any.
- **Unchanged:**
  - Checked scores, caps, the evidence map and the score breakdown table on the job page. The breakdown keeps its points, because it explains the estimate.
  - The sample feed keeps one list.

### Consequences

- An estimate never sits beside a checked number on the same scale.
- A finished check no longer moves cards without being asked.

**Status:** FROZEN.

## DR-038: Free deep checks counted per guest session, with a per-IP backstop (2026-12-08)

This decision amends DR-016.

### Context

Before this change, a guest's checks counted as `max(session_hits, ip_hits)`. Every upload also auto-spends one check (DR-026). On 2026-12-08, a second guest on the same network, in another browser with a new session, opened their first feed with "1 left today". Offices, campuses and mobile carrier NAT put many people behind one IP.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** 3 checks per session, and a looser 10 per IP a day as the abuse backstop. | 9 | 10 | 7 | 9 | 5 | **84.5** |
| **B.** Keep the rule and only explain it better. | 5 | 10 | 9 | 10 | 3 | 76.0 |
| **C.** Stop the automatic deep check, so the first proof needs a click. | 4 | 10 | 9 | 8 | 3 | 70.0 |

### Decision

**A.** Saumya chose it on 2026-12-08.

- `trial.IP_DAILY_LIMIT = 10`.
- `remaining = min(3 - session_hits, 10 - ip_hits)`.
- The limit message names both limits.
- The site-wide AI budget from DR-016 is unchanged and still bounds total cost.

**Status:** FROZEN.

## DR-039: The landing upload shows its stages and warms the server (2026-12-08)

### Context

The landing hero's upload was a full-page POST. Its only feedback was the announcement "This usually takes under 2 seconds". The measured time from click to feed on 2026-12-08 was 13.9 s cold and 3.9 s warm. `/api/warm` ran only on `/start`.

### Decision

- The hero uploads the way `/start` does: XHR to `POST /api/profile`, with a visible status line in three stages (uploading; reading and ranking, "usually 5 to 15 seconds"; opening).
- Errors show inline.
- The plain POST to `/start` stays as the fallback when there is no XHR, and `<noscript>` is kept.
- The landing page calls `/api/warm` when it loads.
- The AI-step help text is cut from 45 words to 30, keeping the disclosure that resume text goes to a free AI provider.

**Status:** FROZEN.

## DR-040: Paste the resume text when the file can't be read (2026-12-08)

### Context

A scanned PDF, an image or a .doc file ended at an error with no way forward. DESIGN.md specified a paste-text fallback, but it was never built.

### Decision

- `/start` gets a "Can't upload the file? Paste your resume text" disclosure inside the upload form, so the AI-step choice applies to pasted text too. The disclosure opens by itself after an upload error.
- `POST /api/profile` and `POST /start` accept a `text` field when no file is sent. The text goes through `extract_text` like a TXT file, so the same length and text checks apply.
- A chosen file takes precedence over pasted text.
- The text is never stored as a file (DR-008).

**Status:** FROZEN.

## DR-041: Measure the first checked score (2026-12-08)

### Context

The value moment is the first checked, cited score on a feed. PostHog had `deep_check_completed` (with seconds) but no event for the first result.

### Decision

- In steps mode, the tick that takes `n_done` from 0 sends `deep_check_first_result` with:
  - the seconds since the check was queued (for an auto-started check, that is the upload)
  - the jobs done
  - the AI-scored count
  - `is_demo`
- It is sent once per check and never raises.
- The threaded mode, used only on a single VM, does not send it.

**Status:** FROZEN.

## DR-043: One navigation and one name per feature (2026-12-09)

This decision amends DR-036 (interview prep in the nav) and the v2 top bar in `DESIGN.md`. Evidence: `docs/design/RESEARCH-4.md`, findings J1 to J4.

### Context

- **Two navs.** The landing had one (How the score works, Check a JD, Interview prep, Privacy) and every other page another (Feed, Check a JD, Saved, Tracker, Interview prep, Connect).
- **Six items**, two of them (Saved, Tracker) were two pages over the same rows.
- **Guests hit 401 pages.** "Prepare for the interview" showed to guests on the pane, the job page and the tracker cards, and led to a 401 page.
- **Many names for one feature.** The AI check that cites resume lines was "Deep check" on the feed, "Full fit report" on the job, "JD Fit report" on the report and "Check a JD" in the nav. The quota was "free checks", "deep checks" or "free deep checks".
- **No way back to the profile.** "Your resume" had no nav item, and Connect was in the main nav although most visitors never use it.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** One nav for everyone: Jobs, Check a job, Applications, Prep. Your resume, Add jobs, Account and Sign out in the account menu (and the phone sheet). `/applications` with Board and List views; `/saved` and `/tracker` redirect there. One glossary: Estimate, Fit check, Fit report, Fit checks left. A guest's Prepare link opens the sign-in dialog. | 9 | 10 | 9 | 7 | 7 | **88.0** |
| **B.** Keep the six items, rename only. | 5 | 10 | 10 | 9 | 4 | 73.5 |
| **C.** A side navigation with every page. | 6 | 10 | 9 | 4 | 5 | 70.0 |

### Decision

**A.** Saumya approved the plan on 2026-12-09.

- **Nav:** `base.html` `nav_links`. The landing uses the same nav; How the score works and Privacy stay in the footer, and Add jobs is added there.
- **Applications:** `GET /applications` (board) and `?view=list` (list, with `status=`). `/saved` and `/tracker` answer 301. The POST paths `/saved/{id}` and `/tracker/{id}` are unchanged. Form `next` values point at Applications.
- **Glossary**, in every template, message and the privacy page:

  | Term | Meaning |
  |---|---|
  | Estimate | High / Medium / Low |
  | Fit check | The AI check of the top 10 in the feed, or of one job |
  | Fit report | The page that shows a fit check's result |
  | Fit checks left | The guest allowance |

  Code names (`deep_check`, `#deep-check`, analytics events) are unchanged, so dashboards keep working.
- **Prep for guests:** the `prep_href` macro links to `/signin?next=/jobs/{id}/prep` with `data-signin`, so a click opens the dialog with its own reason line.

### Consequences

- 4 items instead of 6 in the main nav.
- Every page uses one name for each feature.
- No 401 page on a guest's normal path through the product.

**Status:** FROZEN.

## DR-042: The "Loupe" look (2026-12-09)

This decision supersedes DR-023 (type) and DR-024 (the "Cited" direction).

### Context

The 2026-12-09 revamp asked for a new look. Three directions were prototyped with the same fictional content and the DR-043 navigation, at 1440 and 390 px, with 0 overflow and 0 serious axe issues in each (`docs/design/prototype-3/`, `checks.json`):
- **A, Marked:** Hanken Grotesk, a highlighter yellow.
- **B, Strip:** Instrument Sans, marigold, a strip of requirement marks.
- **C, Loupe:** Atkinson Hyperlegible Next, an indigo field, the lens ring.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** Marked | 7 | 10 | 9 | 7 | 7 | 80.5 |
| **B.** Strip | 7 | 10 | 9 | 6 | 8 | 80.0 |
| **C.** Loupe: the most legible face, a phone tab bar, the lens ring as the one signature | 9 | 10 | 9 | 6 | 8 | **86.0** |

### Decision

**C.** Saumya chose it on 2026-12-09 ("go for C then if thats best"). He did not answer whether to redraw the J-loupe mark, so the existing mark stays.

- **Type and tokens:**
  - `static/fonts/atkinson-next.woff2` (OFL 1.1, variable weight 200 to 800, subset to Latin and punctuation, 31 KB) replaces Public Sans. The mono face is subset to basic Latin (10 KB). Still two self-hosted faces, 42 KB together, under the 50 KB budget.
  - The tokens and component overrides are the Loupe layer at the end of `app.css`.
- **Lens ring:** `score()` marks a checked score `data-ring` (and `data-capped`), with `--pct` set to the score.
- **Tab bar:** a `<nav class="tabbar">` in `base.html`, shown at 600 px and below.

### Consequences

- An indigo top bar on every page.
- Pill buttons.
- Checked scores read as rings, so they never look like estimates.
- **Not done, deferred:** bringing `app.css` under 40 KB. It is about 128 KB. The Loupe layer overrides the "Cited" rules instead of rewriting them.

**Status:** FROZEN.

## DR-044: First visit, the free first check and honest states (2026-12-09)

This decision amends DR-038 (fit checks counted per guest session) and DR-037 (the score explainer open on the first feed). Evidence: `docs/design/RESEARCH-4.md`, findings J5, J7, J8 and J12, and RESEARCH-3 findings F6 and F7.

### Context

A guest's first fit check (the automatic top 10) cost 1 of their 3 daily checks. That check was not something they chose, yet the bar then read "2 left today" before they had asked for anything.

Other problems on the first feed:
- **Phones:** at 390 px the first job card began about 790 px down, under the open score explainer and a long fit-check paragraph.
- **F6:** the bar's checked count could change after a reload, because it counted only the checked jobs on the current page.
- **F7:** the desktop pane said "Select a job" while the first job loaded, and stayed empty if that request failed.
- **Expired feeds:** an expired guest feed showed the generic 404.
- **Silent fallback:** a guest whose AI resume reads were used up got the rules parser without being told.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** The first automatic check is free: its own allowance of 1 per session, under the same per-IP backstop of 10 and the 600-call site cap. Plus the state fixes below. | 9 | 9 | 8 | 8 | 8 | **86.5** |
| **B.** Keep charging the first check; fix only the states. | 6 | 10 | 9 | 9 | 5 | 77.5 |
| **C.** Raise the guest allowance to 4 a day. | 7 | 8 | 7 | 10 | 5 | 74.0 |

### Decision

**A.** It is in the plan Saumya approved on 2026-12-09.

- **Free first check:**
  - `trial.SESSION_LIMITS["first_check"] = 1`.
  - The automatic check (`deep_check_trigger == "auto"`) spends `first_check` while one is left, and falls back to the usual `deep_check` allowance otherwise.
  - A button press always spends `deep_check`.
  - The per-IP backstop counts `first_check` and `deep_check` separately, so one network can use at most 20 AI checks a day, still under the site cap.
- **Copy:** the landing and `/start` say the first check is free.
- **F6:** the bar counts every fit the check produced (`n_checked`); only the cards are limited to the page.
- **F7:** the pane's placeholder says "Opening the top job…", and a failed pane request shows a retry line with a link to the job page.
- **First screen:**
  - "How scores work" is closed at every width.
  - The running bar is one line shorter and gives the measured time: 15 to 45 seconds for 10 jobs (RESEARCH-4: 12 to 40 s).
- **Expired feed:** "This feed has expired", with "Upload again" and the sign-in invitation.
- **Read limit:** the upload passes `read_limited`; the feed then opens with `?read=rules` and says the rules parser read this resume.
- **Not done:** CDN caching of `/` and `/jobs/sample` for visitors without a session. Vercel's CDN leaves cookies out of the cache key and has no cookie condition for caching, so one cached copy would be served to signed-in visitors too. A safe version needs a cookie-free landing (the personal parts fetched separately) or a static landing built at deploy time. Cold first hits measured 2026-12-09: `/` 9.3 s, `/jobs/sample` 13.4 to 14.5 s.

### Consequences

- A guest sees a cited result and still has 3 checks to spend.
- The first phone screen shows the fit-check bar sooner.
- The count, the pane and the expired feed now say what is true.

**Status:** FROZEN.

## DR-045: A new resume keeps your preferences; sign-in asks before replacing a resume (2026-12-09)

This decision amends DR-020 and R11 (a guest upload brought in at sign-in replaces the account's profile). Evidence: `docs/design/RESEARCH-4.md`, finding J4.

### Context

**Replace.** The only way to replace a resume was to find `/start` again. The replacement then reset every preference to what the new resume suggested: target titles, places, the salary floor and dealbreakers the person had typed were lost.

**Sign-in.** A guest who uploaded a resume and then signed in to an account that already had one lost the account's resume without being asked (`joblens/auth/store.py`, `_move_guest_data`). The fit reports made from it were lost too.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** Keep preferences the person set when a resume is replaced. At sign-in, hold a *different* guest upload on its guest session and ask which resume the account keeps. | 9 | 10 | 8 | 7 | 7 | **85.5** |
| **B.** Keep preferences; at sign-in always keep the account's resume and drop the upload. | 6 | 10 | 8 | 9 | 4 | 74.0 |
| **C.** Keep both resumes on the account and let the person switch. | 8 | 10 | 5 | 3 | 7 | 69.5 |

### Decision

**A.** It was in the plan Saumya approved on 2026-12-09. No schema change was needed.

- **Replacing keeps preferences.** `profile.store.kept_preferences` reads the newest owned profile whose `preferences_user_set` is 1, never the /demo sample's. An upload copies those preferences and keeps the flag, so the AI resume read does not overwrite them.
  - Untouched preferences are suggested again from the new resume.
  - `/start` says before the file is picked whether the upload replaces a resume and whether preferences stay.
  - The resume page (now titled "Your resume") has a Replace resume button.
- **Sign-in asks.** When the account already has a resume read from a different file, the guest upload is not moved.
  - It stays on its guest session, with the fit reports made from it.
  - The browser gets a `jl_held` cookie (the guest token; HttpOnly, Secure, SameSite=Lax, 24 h), and the callback goes to `/resume/choose`.
  - **"Use the new resume"** replaces the account's resume as a signed-in upload would. The fit reports come along. The upload keeps its own preferences if the guest set them, otherwise the account's.
  - **"Keep my saved resume"** deletes the upload and its fit reports.
  - Either way the guest session ends. Saved jobs and applications from both sides are kept, as before.
  - An upload nobody chose goes with the guest session in the 24-hour purge.
  - Delete my data also deletes a held upload.
  - The same file at sign-in needs no choice.

### Consequences

- No resume, preference or fit report is lost without the person choosing it.
- One extra page appears only in the conflicting case.
- R11 still holds for the same file and for accounts without a resume.

**Status:** FROZEN.

## DR-046: Applications: stage dates and a next step (2026-12-09)

Evidence: `docs/design/RESEARCH-4.md`, finding J10, and the desk scan (Teal, Huntr and Simplify track dates; JobLens tracked only the last edit).

### Context

Applications showed "Updated 3 days ago": the time of the last edit of any kind, so a note edit reset it. Nothing recorded when a job reached its stage, and there was nowhere to put the next step and its date. People in a search track exactly that: when they applied, and what they owe whom, by when.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** Three nullable columns on `saved_jobs`: when the stage last changed, a next-step date and a next-step line. Shown on the board, the list and the job page; next steps first. | 9 | 10 | 8 | 8 | 6 | **85.5** |
| **B.** A full stage-history table (every move with its date). | 9 | 10 | 6 | 4 | 7 | 75.0 |
| **C.** Next steps in the free-text note only. | 4 | 10 | 10 | 10 | 2 | 72.0 |

### Decision

**A.** It is in the plan Saumya approved on 2026-12-09.

- **Migration 0025** adds `stage_changed_at`, `next_step_on` (YYYY-MM-DD) and `next_step` (at most 140 characters) to `saved_jobs`, plus a partial index on `next_step_on`.
  - It adds nullable columns and does not rewrite any row. Rows from before the migration read `COALESCE(stage_changed_at, updated_at)`.
  - A dump of the production user database was taken on the office PC before the deploy, with row counts checked before and after. The dump was deleted afterwards.
- **Stage date.** A real stage change stamps `stage_changed_at`; a note, a next step or the same stage does not. Cards read "Applied 6 days ago", "Moved to Interview 2 days ago".
- **Next step.** One disclosure per card ("Add a note or next step") holds the next step, its date and the note, on the board and the list. The job page's tracker panel has the same fields.
  - The line reads "Next: Follow up with the recruiter, Mon 14 Dec, in 5 days".
  - A passed date reads "5 days ago". It is not called overdue or styled as a failure.
- **Order.** Rows with a next-step date come first, soonest first, then the most recently updated. This applies on the list and inside each board column.
- **API.** `PATCH /api/saved/{job_id}` takes `next_step_on` and `next_step` ('' clears); an invalid date is 422.
- **Analytics.** `tracker_next_step_saved` with `has_date` only, never the text or the date.
- **Not done:**
  - The Supabase mirror (off since DR-033) does not carry the new columns yet. Add them to `supa/serialize.py` before turning the mirror on.
  - No reminders: the digest (DR-047) is where a due next step could appear.

### Consequences

- Applications answers "when did I apply?" and "what's next?".
- A schema change on the live user database, additive and reversible: the columns can be ignored.

**Status:** FROZEN.

## DR-047: A return loop: new since your last visit, and an opt-in email digest (2026-12-09)

Evidence: `docs/design/RESEARCH-4.md`, finding J9 (no return loop since email went with SES on 2026-12-04), and the desk scan (LinkedIn, Indeed, Wellfound, Welcome to the Jungle, Naukri and Jobright all send job alerts).

### Context

A signed-in person who came back saw "12 new matches since Tuesday" with no way to see them. Nothing brought anyone back between visits. Email went away with SES on 2026-12-04. SES's free tier ended for new customers on 2026-07-21, so bringing it back means an AWS bill. Saumya chose Resend's free plan ($0, 3,000 emails a month, 100 a day) on 2026-12-09.

### Options

| Option | User value (30) | $0 (25) | Risk (20) | Effort (15) | Differentiation (10) | Total |
|---|---|---|---|---|---|---|
| **A.** Welcome-back note links to the new jobs. An opt-in daily or weekly digest of new estimates through Resend, sent by a GitHub Actions cron and shipped off. | 9 | 9 | 8 | 7 | 6 | **83.0** |
| **B.** In-app only: the link, plus a "New" count on the Jobs nav item. | 6 | 10 | 9 | 7 | 3 | 73.0 |
| **C.** Browser push notifications. | 6 | 10 | 5 | 4 | 5 | 63.5 |

### Decision

**A.** It was in the plan Saumya approved on 2026-12-09.

- **New since your last visit.** The welcome-back note ("12 new matches since Tuesday") gains "Show jobs posted since then". The link opens the feed with the narrowest Posted filter that covers the time since the last visit (24 hours, 3, 7, 14 or 30 days).
  - **Not done: a count on the Jobs nav item.** It would cost one ranking per page view. The note already gives the count on the feed.
- **Digest (migration 0026):**
  - **Columns.** `users.digest` (NULL is off and the default; or 'daily' or 'weekly'), `digest_sent_at` and `digest_token` (for unsubscribing), all nullable.
  - **Choice.** Signed-in users choose Off, Daily or Weekly on Account. The section exists only while `JOBLENS_DIGEST_ENABLED=1`.
  - **Contents.** `python -m joblens.cli digest` (`.github/workflows/digest.yml`, 03:30 UTC) sends each due user the top 10 jobs of their feed first seen since the last email. The feed uses their newest profile and preferences, best estimate first.
  - **Limits.** Nothing is sent when nothing is new. At most 90 emails go out a UTC day, under Resend's 100.
  - **Unsubscribe.** Every email carries `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` (RFC 8058). The link's GET only shows a button, because link scanners follow GETs. The POST turns the digest off.
  - **Privacy.** The email holds job titles, companies and places, never resume text. It has no images and no tracking pixel. Job links carry `?from=digest`, and the job page counts `digest_click` without content. Account lists the choice under "What we keep".
- **Shipped off.** The workflow runs only when the repo variable `JOBLENS_DIGEST_ENABLED` is 1. It needs the secrets `RESEND_API_KEY` and `JOBLENS_DIGEST_FROM` (a sender on a domain verified at Resend). The Vercel app shows the Account choice only with `JOBLENS_DIGEST_ENABLED=1` in its environment.
  - **Owner actions to switch on:** create the Resend account; verify joblens.club (three DNS records at GoDaddy); add the two secrets and the variable; set the Vercel env var and redeploy. Then run the workflow with `dry_run` first.

### Consequences

- A reason to come back, at $0, with the person in control of it.
- One more scheduled job reads the user database. It is capped, and off until the owner actions above are done.

**Status:** FROZEN.

## DR-048: Add jobs: what works today first (2026-12-09)

This decision amends the DESIGN.md Connect order (Gmail, extension, paste) and the page name (DR-043: "Add jobs"). Evidence: `docs/design/RESEARCH-4.md`, finding J11.

### Context

The page led with a Gmail card that said "Coming soon", because both Gmail ways (DR-029 sign-in sync, DR-030 forwarding inbox) are off in production. The extension, which needs developer mode, came second. The two tools that work for everyone today, paste a link and import an alert email, came last.

### Decision

- **Title and lead.** The page is "Add jobs" with a one-line lead.
- **Order.** The sections and jump links are: paste a job link, import an alert email, the browser extension, then the Gmail card.
  - Gmail moves back to first only when one of its ways is switched on (`JOBLENS_GMAIL_CONNECT` or the alerts inbox).
  - The extension keeps its honest limits and its install steps behind a disclosure.
- **Not done: the Chrome Web Store listing.** It needs the $5 developer fee, which is Saumya's call. Until then the extension installs in developer mode.

**Status:** FROZEN.

## DR-049: Analytics a funnel can be read from (2026-12-18)

Evidence: the PostHog read of 2026-12-18 (project 712125, events since 2026-11-06), the repo at `68eef6e`, and a delivery probe against production. The vault note "JobLens — Funnel Analysis 2026-12" holds the full read.

### Context

The first funnel read found five problems in the data before any product question could be answered:

- **Events can arrive late or not at all on Vercel.** The SDK queues events for a background thread (`joblens/analytics/client.py`), and nothing flushes them before the function freezes. Of 20 probe pageviews sent on 2026-12-18, 2 had arrived after about 2 minutes and 18 after about 5.
- **Server pageviews count scanners.** In 6 weeks there were 3,388 landing ids on real pages and 1,218 more on 404s. Only 288 of the 3,388 opened a second page, and most came from datacentre countries with no referrer. There was no signal that a page's JavaScript had run.
- **`signin_started` counts link scanners.** It was split almost evenly across Google, LinkedIn and GitHub (253, 235, 234). Most of its sessions held one provider and no pageview. `signed_in` came from 1 person.
- **Every event says `release: dev`.** The release tag reads a path that only existed on the VM, so before and after a deploy cannot be compared.
- **J6 and J8 cannot be read.** Deep-check events carry no score bands, and pageviews carry no server time.

### Decision

- **Flush after each response on Vercel.** `JOBLENS_ANALYTICS_FLUSH=1` is set in `deploy/vercel/app/api/index.py`. The pageview middleware then runs `analytics.flush`, which waits at most 2 seconds, as a background task after the response.
- **Release tag.** It comes from `JOBLENS_RELEASE`, else from a `joblens/RELEASE` file that `build.sh` writes with the deployed commit, else from the VM path.
- **`page_ready` beacon.** It is sent once per tab session from `app.js`, with the page name. It is the funnel's JavaScript-confirmed visit.
- **`resume_file_chosen` beacon.** It is sent when a resume file is picked, before upload, with the page, the file kind (pdf, docx, txt or other), `ok` and `too_big`. It never sends the file name or size.
- **Pageview timing.** `$pageview` carries `server_ms` and `cold`, which is true for the first request a process serves.
- **Score bands.** `deep_check_first_result` and `deep_check_completed` (steps mode) carry `band_high`, `band_medium`, `band_low` and `score_median` over the AI-checked jobs. They never name a job or a resume line.
- **Sign-in source.** `signin_started` carries `from_page`, which is true when the referer is the same site.
- **Dashboards.** `docs/ops/posthog_dashboards.py` reads the key from the environment first. It adds the stitched weekly visit-to-value table, entry pages, sources, sign-in from a page, time to first checked score, verdict bands, tracked events per day, traffic quality, server time cold against warm, and events by release.

### Options not taken

- **PostHog `sync_mode`.** It sends each event inside the request, which adds a network round trip to every page before it renders.
- **posthog-js in the browser.** It means a third-party script and cookie on every page, against DR-027, which keeps analytics server-side only. The two beacons go through the existing same-origin `/api/ux`.

### Cost

One extra function call per tab session (`page_ready`) and one per picked file. The flush runs after the response is sent, so whether it adds anything to time-to-first-byte on Vercel has to be checked after deploy.

**Status:** FROZEN (live 2026-12-18, `2d9584d`).

## DR-050: The sample ranking is shared by every instance (2026-12-18)

Evidence: the funnel read of 2026-12-18 (DR-049). Right after the DR-049 deploy, `/jobs/sample` reported `server_ms` 23,409 with `cold=false`, and earlier the same day it took 13.1 s on a first hit. The time is the ranking itself inside the handler, not process start-up.

### Context

`joblens/web/sample.py` caches the sample ranking in process memory for 10 minutes. On Vercel that cache is empty on every new function instance, so the first visitor to reach each instance waits for a full ranking. The background refresh thread is frozen with the function (DR-034).

The landing page's live card reads the same cache and never ranks (DR-026 R1). On a cold instance it falls back to the fictional window. So `/`, the most visited page, usually showed the static card on Vercel.

A CDN cache of the page was ruled out: `render()` puts per-visitor content into every page (account initial, sign-in links, the last profile), and Vercel's cache key ignores cookies (DR-044).

### Decision

- **Migration 0027 adds `page_cache`** (`k`, `v`, `made_at`) to the user database. It is one additive table and no row is rewritten. It holds only the sample ranking: public jobs and the fictional sample's cached fits, with no personal data.
- **`JOBLENS_SAMPLE_CACHE_DB=1`** (set in the Vercel entry point; off by default and in tests) makes `sample_feed` and `cached_sample_feed` read the stored ranking before ranking. After any ranking, `sample_feed` writes it back. A copy older than 24 hours (`MAX_STALE_S`) is ranked again in the request, which is the old behaviour, so a stopped refresher cannot leave the page stale forever.
- **`POST /api/sample/refresh`** ranks and stores the sample only if the stored copy is older than 10 minutes. It answers counts and timings only, and is rate-limited to 30 calls an hour per IP.
- **`.github/workflows/warm.yml`** calls the refresh every 10 minutes, then times `/jobs/sample`. The repo is public, so the schedule costs no Actions minutes.

### Options not taken

- **CDN caching of `/jobs/sample`.** The pages carry per-visitor content.
- **Ranking in the collector and publishing to the catalog.** The collector ranks over its local state, not the served catalog (DR-032 overlap@10 is 0.92), so the sample could differ from what the app ranks.
- **A warm-only ping.** It cannot reach new instances, which are exactly the slow case.

**Status:** FROZEN.
