# JobLens launch report (v1)

Date: 30 Oct 2026 (build run 5 of a 24-run budget). Live: https://getjoblens.vercel.app. Code:
https://github.com/saumya-dabi/joblens (MIT). Evidence for every line below is in docs/BUILD_LOG.md (runs 3 to 5).

## What shipped
- **A global job index.** 13 live sources (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Workday,
  Himalayas, The Muse, Arbeitnow, Jobicy, RemoteOK, LinkedIn guest on demand under strict caps), deduplicated across
  sources with every source badge kept, refreshed by systemd timers. `joblens stats` at launch: 336,758 unique open
  jobs, 159,499 served (posted or first seen in the last 45 days), 203 countries.
- **Resume to profile.** PDF, DOCX or TXT up to 5 MB; a rules parser that works with no LLM, then an optional free-LLM
  merge in the background; editable profile and preferences.
- **Explainable ranking.** Stage 1 hybrid retrieval (hard filters, BM25, bge-small dense vectors, RRF); Stage 2 a
  deterministic 0-100 match score with its components; Stage 3 a "deep check" of the top 10 (ported from the author's
  JD Fit Engine) that cites the resume line behind each requirement, caps the score when must-haves are missing and
  refuses credit without evidence, falling back to the match score when the free LLM quota runs out.
- **Web app.** Landing, upload, profile editor, ranked feed with filters, job detail with the evidence map, saved jobs,
  tracker (Saved, Applied, Interview, Offer, Rejected), connect page, privacy, delete-my-data. Desktop and mobile.
- **Per-user sync without anyone's password (DR-001).** Paste any job link (ATS JSON APIs and JSON-LD, SSRF-guarded);
  import job-alert emails (parsers for LinkedIn, Naukri, Indeed, Glassdoor, Wellfound, Instahyre, foundit,
  iimjobs/hirist, Cutshort); Gmail alert sync and Google/GitHub/LinkedIn sign-in (built, waiting for OAuth apps); a
  Chrome MV3 extension that syncs the job cards on the page the user is viewing on LinkedIn, Naukri, Indeed, Wellfound
  and Instahyre, paired with a one-time code. Brought-in jobs stay private to their owner (DR-014).
- **$0 hosting.** systemd services on an Oracle free-tier VM, a Cloudflare quick tunnel, and a Vercel edge rewrite
  that a timer re-points within minutes when the tunnel URL changes; uptime checks restart the tunnel or API.

## Metrics (acceptance criteria)
| Criterion | Target | Result | Source |
|---|---|---|---|
| Live sources | >= 8 | 13 | `joblens stats` |
| Unique open jobs | >= 20,000 | 336,758 | `joblens stats` |
| Countries | >= 25 | 203 | `joblens stats` |
| Posted in last 30 days (served index, DR-012) | >= 50% | 78.7% (run 4) | BUILD_LOG run 4 |
| Dedupe precision, 100 labelled pairs | >= 0.95 | 1.000 (prod spot check 0/50 false merges) | evals/dedupe/ |
| Resume parsing, title / skills F1, LLM off | >= 0.8 | 0.96 / 0.95 | evals/profile/REPORT.md |
| Known-item Recall@10 (70 pairs, 16 industries) | >= 0.85 | 0.871 | evals/REPORT.md |
| MRR | >= 0.6 | 0.666 | evals/REPORT.md |
| Hard-constraint violations in top 20 | 0 | 0 | evals/REPORT.md |
| JD Fit band accuracy / credit without evidence | >= 9/10 / 0 | 10/10 / 0 | evals/jdfit/REPORT.md |
| Feed p95, stages 1+2, full index | < 2 s | 719 ms (quiet machine) | evals/match/LATENCY.md |
| First feed after upload | < 60 s | 2.9 to 7.5 s via the public URL | BUILD_LOG run 5 |
| Browser walkthrough, desktop + mobile | 0 console errors | 0 / 0 (local and public URL) | BUILD_LOG run 5 |
| Public URL re-sync after tunnel restart | <= 10 min | 31 s, 81 s, 125 s | BUILD_LOG run 5 |
| Tests | `make check` green | 612 passed + 24 extension tests | `make check` |

## Known gaps
- **OAuth sign-in and Gmail sync are built but off**: no Google, GitHub or LinkedIn OAuth app exists yet, so the
  buttons show "coming soon". Keys added to the server environment are picked up automatically within 2 minutes, but
  the first real sign-in per provider is untested (LinkedIn's PKCE support for web apps needs checking).
- **Adzuna and Jooble connectors are inert** until their free keys are added.
- **Alert parsers and extension selectors are tuned on synthetic fixtures** modelled on each platform; the hold-out
  alert set scored 62.5% of fields before fixes. Real emails and pages will drift.
- **Quick-tunnel URL churn**: a tunnel restart means 30 s to about 2.5 min of downtime; a silent tunnel drop is caught by
  the uptime check in 10 to 15 minutes. A named tunnel would need a domain (not $0).
- **Latency depends on VM load**: p95 rose to 2.2 s while the embedding backfill and tests competed for CPU.
- **Free LLM quotas**: deep checks partly fall back to the match score when the free pool is exhausted (3 of 10 in the
  README screenshot run); each card says so.
- Brought-in jobs are ranked honestly and so are usually far down the feed; a "Your jobs" strip surfaces them.

## v2 backlog
1. Create the three OAuth apps, verify each sign-in and a real Gmail sync with consent; publish the extension to the
   Chrome Web Store.
2. Validate alert parsers and extension parsers on real, consented samples; add a feedback button for wrong parses.
3. Named Cloudflare tunnel or another stable origin when a domain is available.
4. Competition signal: applicant counts are sparse; add a recency-of-repost and source-count proxy.
5. Salary normalization across currencies and periods for the salary filter; INR lakh parsing in the ingest normalizer.
6. Saved searches with email digests (to the user's own address only).
7. Workday and SmartRecruiters seed growth through the Common Crawl discovery script; dead-board pruning report.
