# JobLens: build plan (v1)

Runs are numbered 1 to 24 (hard cap). An item is done only when its acceptance check has passed and the
evidence is recorded in BUILD_LOG.md.

| Phase | Goal | Run budget |
|---|---|---|
| P0 Decide | Iterate the decisions to convergence and freeze the v1 scope | 2 |
| P1 Foundation | Repo, app skeleton, data model, checks, GitHub | 1 |
| P2 Ingestion | A global job index from many sources, deduplicated and fresh | 4 |
| P3 Profile | Resume to structured profile plus preferences | 2 |
| P4 Matching and evals | Retrieval, scoring and explainable rerank, with a passing eval harness | 4 |
| P5 Web app | Upload, feed, job detail, save and track, polished and responsive | 4 |
| P6 Accounts and per-user sync | OAuth sign-in, Gmail alert sync, browser extension, paste a link | 3 |
| P7 Deploy | systemd, tunnel, stable Vercel URL, public end-to-end test | 2 |
| P8 Launch | README, eval report, portfolio link, launch report | 1 |
| Buffer | | 1 |

## Scope changes after P0 (run 3, see DR-010 and DR-011)
- Server-side sources follow DR-006. Naukri, Indeed, iimjobs/hirist, Wellfound, Instahyre and Cutshort come in only
  user-side (alert emails, extension, paste link). Remotive is dropped (ToS).
- ATS seeding streams Common Crawl `cluster.idx` (the index API timed out) and merges the free board directory.
- No SSE; progress is polled. No request may run longer than 120 s (Vercel external-rewrite limit).
- Embeddings: bge-small-en-v1.5 via fastembed, a title vector plus a 500-char body vector, numpy search.
- Resume parsing: rules first, then an LLM merge in the background.
- P1 health route is `/healthz` on port 8710; interpreter is Python 3.12 in `.venv`.

## P0 Decide: the decision loop
Loop until the decisions converge (at most 2 runs):
1. For each OPEN or PROVISIONAL decision in DECISIONS.md, list 2 to 4 real options and score them against weighted
   criteria: user value 30, feasibility on $0 infrastructure from this VM 25, legal/ToS and privacy risk 20, build
   effort within the run budget 15, differentiation 10. Record the score table in the DR.
2. Find the assumption that would change the ranking the most, and test it with a spike (`spikes/NNN-name/`,
   with a README and a verdict). Required spikes:
   - **S1 Source reachability.** From this VM, fetch a real sample from every candidate source: Greenhouse, Lever,
     Ashby, Workable, SmartRecruiters, Recruitee, Workday (public `wday/cxs` JSON), Adzuna and Jooble (if keys
     exist), Remotive, Arbeitnow, RemoteOK, Himalayas, The Muse, Jobicy, USAJobs, LinkedIn guest, Naukri public
     search, Wellfound, Instahyre, Cutshort, iimjobs/hirist and Indeed. Produce a table: works or not, auth needed,
     jobs per request, fields present (posting date, location, salary, description), rate limit, ToS note.
     Also test how to seed company boards at scale for free (for example the Common Crawl index API for
     `boards.greenhouse.io/*`, `jobs.lever.co/*`, `jobs.ashbyhq.com/*`, `apply.workable.com/*`,
     `*.myworkdayjobs.com/*`).
   - **S2 Embeddings on this ARM CPU.** Run a local model (for example bge-small or MiniLM through fastembed/ONNX)
     and measure jobs per second, RAM use, and whether the nearest neighbours look sane.
   - **S3 Resume parsing.** Parse 6 or more synthetic resumes from different industries into profile JSON and
     measure field accuracy.
   - **S4 Stable URL.** Point the Vercel project `joblens` at a Cloudflare quick tunnel with an external rewrite
     (proxy). Check that cookies, redirects, a 5 MB upload and an OAuth-style callback round trip all work.
   - **S5 Alert-email parsing.** Parse synthetic fixture emails modelled on LinkedIn, Naukri, Indeed and Glassdoor
     alerts into job records. Don't read anyone's real inbox in P0.
3. Re-score with the spike evidence. A decision has converged when its top option didn't change after the evidence,
   or its margin is more than 10 points. Mark converged decisions FROZEN.
4. Exit criteria: every DR is FROZEN or FIXED, docs/PRD.md is written (users, jobs to be done, flows, v1 scope,
   success metrics, risks), and this plan is updated with any scope cuts.

## P1 Foundation
- A project venv, a FastAPI app, a SQLite schema (WAL and FTS5) with migrations, settings from the environment,
  structured logging, `make check` (ruff plus pytest) and a health endpoint.
- A public GitHub repo, saumya-dabi/joblens, created through the API and pushed, with an MIT license.

Acceptance: `make check` passes, `curl localhost:8710/healthz` returns ok, and the repo is visible.

## P2 Ingestion
- A connector interface (fetch, normalize, upsert) with per-source rate limits, retries and a health table.
- Normalization covers title, company, location (city, country, remote or hybrid), employment type, seniority,
  salary (min, max, currency, period), posted_at, clean description text, apply_url and source(s).
- Dedupe across sources using the canonical URL, a company/title/location fingerprint and near-duplicate text.
  The merged record keeps every source badge.
- Expiry: a job is marked closed when its source drops it. Jobs older than 45 days are hidden by default.
- A company seed list for ATS boards (from open lists and the S1 method), grown by a discovery script.
- On-demand fan-out: when a user's profile is ready, query the search-style sources (LinkedIn guest within its
  caps, Himalayas and The Muse search, and Adzuna and Jooble when keys exist) for their titles and locations, cache
  the results for 6 hours, and respect global daily caps. Naukri is out (reCAPTCHA; DR-010).
- Scheduled ingestion through systemd timers.

Acceptance: at least 8 live sources, at least 20,000 unique open jobs, at least 25 countries, at least 50% posted in
the last 30 days, dedupe precision of at least 0.95 on a labelled set of 100 pairs, and a `joblens sources` health
table that lists every source.

## P3 Profile
- Upload a PDF, DOCX or TXT (up to 5 MB). Extract the text, then build profile JSON (titles, years, seniority,
  skills, industries, education, locations, links) through the free LLM pool with a JSON schema. A deterministic
  fallback runs when no LLM is available.
- Preferences: target titles, locations or remote, countries, seniority, salary floor, job types, industries,
  dealbreakers and work authorization.

Acceptance: on a golden set of 10 labelled synthetic resumes from mixed industries, title, years and skills reach an
F1 of at least 0.8, and parsing works with the LLM disabled.

## P4 Matching and evals
- **Stage 1, retrieval:** hard filters, BM25 (FTS5) and dense embeddings, fused.
- **Stage 2, deterministic score:** title fit, skills overlap, seniority and years fit, location fit, salary fit,
  freshness decay and competition (applicant count), combined into 0 to 100 with a component breakdown.
- **Stage 3, explainable rerank of the top N:** port the JD Fit Engine (requirements, evidence-cited credit, the
  must-have cap, the fabrication guard). Cache results per (resume hash, job id). Fall back to the Stage 2 score
  when the LLM quota runs out.
- **evals/:** a known-item retrieval set of at least 60 persona/job pairs across at least 12 industries. Each pair is
  built by writing a synthetic resume for a real indexed job; that job must rank in the top 10. Add hard negatives,
  constraint checks and the JD Fit Engine's labelled set.

Acceptance (all reported in evals/REPORT.md): Recall@10 of at least 0.85, MRR of at least 0.6, zero hard-constraint
violations in the top 20, JD Fit band accuracy of at least 9/10, zero credit without evidence, and a feed p95 under
2 s for Stages 1 and 2 on the full index.

## P5 Web app
- Pages: a landing page (value proposition and privacy), upload, the profile and preferences editor, the ranked
  feed (filters for posting age, remote or location, seniority, source and minimum fit), the job detail page with its
  evidence map, saved jobs, a tracker (Saved, Applied, Interview, Offer or Rejected), the connect-platforms page,
  privacy, and delete-my-data.
- A distinctive, accessible and responsive UI (load the claude-design or impeccable skills).

Acceptance: a browser-tool walkthrough of the whole flow at desktop and mobile widths with no console errors, and
the first feed in under 60 s from upload.

## P6 Accounts and per-user sync (see DR-001)
- Sign-in with Google, GitHub and LinkedIn (OIDC) through OAuth. Each provider is enabled once its keys exist.
  Guest mode always works. Callback contract: `https://getjoblens.vercel.app/auth/callback/{google|github|linkedin}`.
- Gmail job-alert sync (Google OAuth, gmail.readonly, testing mode), with parsers for at least 6 senders (LinkedIn,
  Naukri, Indeed, Glassdoor, Wellfound, and Instahyre, foundit or others). The parsed jobs become the user's private
  jobs and merge into their feed.
- A browser extension (Chrome MV3, loaded unpacked for v1). When the user is signed in to LinkedIn, Naukri, Indeed,
  Wellfound or Instahyre, "Sync" captures the jobs on their recommendation or search pages and posts them to their
  JobLens account using a pairing token. No password ever leaves the user's browser.
- Paste any job URL to fetch, parse and score it. This is the universal fallback for every platform.

Acceptance: OAuth works for every provider whose keys exist (the others show "coming soon"), the alert parsers pass
their fixture tests, the extension's content scripts pass fixture tests on saved HTML, and pairing works.

## P7 Deploy
- systemd units for the API, ingestion timers, the tunnel and the Vercel proxy-sync timer, with MemoryMax limits,
  restart policies, log rotation and an uptime check.
- The stable URL https://getjoblens.vercel.app (Vercel project `joblens`) uses an external rewrite to the current tunnel
  and is redeployed only when the tunnel URL changes.

Acceptance: from the public URL, a fresh browser completes upload, feed, detail and save (as a guest) with no errors.
The service survives `systemctl restart`, and the URL re-syncs within 10 minutes.

## P8 Launch
- A README (problem, what it does, design trade-offs table, evals, architecture, running it locally, privacy), the
  headline numbers from evals/REPORT.md, and screenshots.
- docs/LAUNCH_REPORT.md covering what shipped, the metrics, known gaps and the v2 backlog.

Acceptance: every link is live and the final report has been sent.

## P9 Iterate to launch quality (added 2026-10-30, owner request)
The v1 plan is done. P9 is an open-ended improvement loop that runs until the scorecard below is green for two
consecutive runs. Then the builder sets status `AWAITING_SIGNOFF` and the owner decides whether it is done.

### Scope changes
- Adzuna and Jooble are dropped (owner decision: not free for this use). Remove their connectors from the
  "coming soon" UI and docs; keep the code behind its flag or delete it, recording a DR.
- Sign-in with Google, GitHub and LinkedIn stays in scope. The OAuth apps are created by the operator outside the
  builder; keys appear in the environment and proxy-sync enables them. The builder verifies each provider end to end
  as soon as its keys exist.
- Target: a Product Hunt launch. A first-time visitor must get value in under a minute without signing in.

### The judge: `scripts/scorecard.py`
First P9 item. A deterministic script that measures every row below and writes `evals/SCORECARD.md` plus
`evals/scorecard.json` (one row per metric: value, target, pass/fail, command). It is the only thing that decides
whether a row passes. Each run ends with a fresh scorecard run by a subagent that did not write that run's code.

| # | Metric | Target |
|---|---|---|
| S1 | `make check` | green; test count never below the previous run's |
| S2 | Known-item match eval, HELD-OUT split | R@10 >= 0.90, MRR >= 0.70, 0 constraint violations |
| S3 | JD Fit eval (`--fresh`) | >= 9/10 band accuracy, 0 credit without evidence, fallbacks 0 |
| S4 | Dedupe production spot-check (fresh 50-job sample) | <= 1 false merge in 50 |
| S5 | Feed latency via the public URL | p95 < 1.0 s; first feed after resume upload < 10 s |
| S6 | Lighthouse on the public URL (mobile: landing, public sample feed `/jobs/sample`, private feed) | Perf >= 90, A11y >= 95, Best Practices >= 95, SEO >= 95; the private feed's SEO is waived only when `is-crawlable` (deliberate noindex) is its sole failing SEO audit (DR-017) |
| S7 | Browser QA (desktop + mobile, guest flow upload/feed/detail/save/track) | 0 console errors, 0 open high/medium findings in `evals/QA.md` |
| S8 | Security review (OWASP checklist, `pip-audit`, `bandit -ll`, auth/cookie/SSRF tests) | 0 open high/medium findings in `evals/SECURITY.md` |
| S9 | Uptime from `joblens-uptime` logs, trailing 24 h | >= 99.5% |
| S10 | Ingest health | every live source fetched in its last scheduled run; failed targets < 5% |
| S11 | Alert-parser hold-out accuracy (new hand-labelled holdouts) | >= 90% of fields |
| S12 | Launch readiness | OG/Twitter meta + 1200x630 image, sample-resume demo with no upload, privacy and terms pages, favicon, 404 page, `robots.txt` and `sitemap.xml`; each checked by the script |
| S13 | OAuth | every provider whose keys exist completes a real sign-in end to end (evidence in BUILD_LOG) |

### Loop per run
1. Run the scorecard (the measure).
2. Pick the 2 or 3 failing rows that matter most to a first-time Product Hunt visitor, plus any INBOX notes.
3. Fix them with tests, commit, and re-measure only those rows.
4. A judge subagent re-runs the full scorecard; record before/after per row in BUILD_LOG.
5. A row that fails 3 runs in a row with no progress becomes a NEEDS_USER item with the reason, and the loop moves on.

### Boundaries (anti-gaming)
- Never edit eval labels, golden sets, held-out splits, fixtures' expectations or scorecard targets to pass a row.
- Never delete, skip or weaken a test. Never lower a target. Never hard-code results for eval inputs.
- Tune on DEV splits only; report HELD-OUT separately.
- No paid services, no social posting, no Product Hunt actions (the operator handles the launch).
