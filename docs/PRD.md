# JobLens PRD (v1)

Status: frozen at the end of P0 (run 3). Inputs: docs/BRIEF.md, docs/DECISIONS.md (DR-001 to DR-011) and the spike
evidence in spikes/001 to 005.

## 1. Problem
Job seekers check 5 to 10 boards plus a pile of alert emails. The same role shows up three times, half of what they
see is weeks old, and "match scores" are unexplained numbers. Their time goes into triage instead of applying early
to roles they can actually win. The owner's own search showed the cost: applications to postings that were weeks
old converted 0 of 67, while interviews came from fresh postings.

## 2. Users
| Segment | Who | What they need from v1 |
|---|---|---|
| Active switcher (primary) | Employed professional, 2 to 12 years of experience, any industry, applying to 5 to 30 roles a week. India and global remote are the first markets; the index is global. | One deduplicated, fresh feed ranked by real fit, with the reasons visible and their own alert emails folded in. |
| Early-career or graduate | 0 to 2 years, broad search across titles | To separate roles they qualify for from roles that hard-require 5+ years. |
| Career changer | Moving industry or function (for example, teacher to L&D, or engineer to PM) | Transferable-skill evidence, with must-have gaps shown honestly instead of a flattering score. |
| Not for v1 | Recruiters, employers, agencies | Explicit non-goal (brief). |

## 3. Jobs to be done
1. "When I start a search, I want every relevant open job from every board in one list, so I stop tab-hopping."
2. "When I look at a job, I want to know in 10 seconds whether I'm a credible applicant, and why."
3. "When a role is new, I want to see it first, so I apply in the first 24 to 48 hours."
4. "When my alert emails pile up, I want them merged and deduplicated with everything else."
5. "When I've applied, I want to track where each application stands without a spreadsheet."
6. "When I find a job somewhere JobLens doesn't index, I want to paste the link and get the same analysis."

## 4. Core flows
**F1 Guest upload to feed (the must-win flow, under 60 s)**
1. Landing page, then upload a PDF, DOCX or TXT (5 MB cap).
2. The rules parser returns a profile at once (DR-011), and the user edits titles, locations, seniority and
   dealbreakers.
3. The feed renders from Stages 1 and 2 (DR-005) in under 2 s.
4. In the background, the LLM profile merge and the Stage 3 rerank of the top N run while the page polls (no SSE,
   DR-002).
5. The on-demand fan-out adds results within about a minute: LinkedIn guest within its caps, Himalayas and The Muse
   search, and Adzuna and Jooble when keys exist.

**F2 Job detail**
- A score breakdown: title, skills, seniority and years, location, salary, freshness and competition.
- An evidence map: each requirement links to the resume line that supports it, or is marked as a gap.
- The must-have cap, explained in plain words.
- Every source badge, the posting age and the original apply link.

**F3 Save and track.** Saved, then Applied, Interview, and Offer or Rejected. Guests keep this for 24 hours
(DR-008); signing in keeps it.

**F4 Sign in.** Google, GitHub or LinkedIn OIDC through https://getjoblens.vercel.app/auth/callback/{provider}.
Each provider appears once its keys exist and shows "coming soon" until then.

**F5 Connect platforms (DR-001)**
- Gmail, read-only: alert emails from LinkedIn, Naukri, Indeed, Glassdoor, Wellfound and Instahyre become private
  jobs.
- Browser extension: "Sync" captures the job cards the user is already looking at on LinkedIn, Naukri, Indeed,
  Wellfound or Instahyre, using a pairing token.
- Paste any job URL.

JobLens never asks for a platform password.

**F6 Delete my data.** One click removes the profile, saved jobs, tracker, private jobs and Gmail tokens.

## 5. v1 scope
**In**
- A server-side index (DR-006):
  - ATS boards: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee and Workday cxs, seeded from Common
    Crawl plus the open board directory;
  - aggregators: Himalayas, The Muse, Arbeitnow, Jobicy and RemoteOK;
  - Adzuna, Jooble and USAJobs once their keys exist;
  - LinkedIn guest, on demand only, within its caps.
- Dedupe that merges source badges, closed-job detection, and a 45-day default visibility window.
- Resume parsing with rules plus an LLM merge, and a preferences editor.
- Three-stage matching with evals (evals/REPORT.md).
- Web app pages: landing, upload, profile and preferences, feed with filters, job detail, saved, tracker, connect
  platforms, privacy, and delete my data.
- OAuth sign-in, Gmail alert sync, the MV3 extension (loaded unpacked) and paste-a-link.
- Deployment: systemd, a quick tunnel, the Vercel external rewrite and the proxy-sync timer.

**Out of v1**
- Applying on the user's behalf, employer features, paid data or infrastructure, and a custom domain.
- Server-side scraping of Naukri, Indeed, iimjobs/hirist, Wellfound, Instahyre or Cutshort. They are blocked or
  their terms prohibit it (DR-010), so they come in from the user's side instead.
- Remotive (its terms) and streaming progress (SSE).
- Email magic link: no free sending path is verified yet; revisit in P6.
- A Chrome Web Store listing for the extension, which needs a $5 developer fee.

## 6. Success metrics
| Metric | v1 target | Where measured |
|---|---|---|
| Index size | 20,000+ unique open jobs, 25+ countries, 8+ live sources | `joblens sources`, P2 log |
| Freshness | 50%+ of open jobs posted in the last 30 days | P2 log |
| Dedupe precision | 0.95+ on 100 labelled pairs | evals |
| Profile accuracy with the LLM off | Title, years and skills F1 of 0.8+ on 10 labelled resumes | evals |
| Ranking quality | Recall@10 of 0.85+ and MRR of 0.6+ on 60+ persona/job pairs across 12+ industries | evals/REPORT.md |
| Trust | 0 credit without evidence, 0 hard-constraint violations in the top 20, JD Fit band accuracy of 9/10+ | evals/REPORT.md |
| Speed | First feed under 60 s from upload; feed p95 under 2 s for Stages 1 and 2 | P5 walkthrough, evals |
| Reliability | The public URL re-syncs within 10 min of a tunnel restart | P7 log |
| After launch (tracked, no target) | Conversion from guest upload to a saved job; share of saves from the top 10 | App counters and PostHog product analytics (DR-027) |

## 7. Risks and mitigations
| Risk | Likelihood / impact | Mitigation |
|---|---|---|
| The quick-tunnel URL changes, or Vercel's 120 s limit breaks flows | Medium / high | REST API redeploy in about 6 s (S4), background jobs with polling, an uptime check |
| LinkedIn guest blocks the VM's IP, which other services share | Medium / medium | 1 request per 4 s, 400 a day, a 6 h stop on 429/999, on-demand only, a kill switch |
| Undocumented ATS endpoints (Workday cxs, the Workable widget) change | Medium / medium | Per-source health table, retries with backoff, graceful drop; many sources, so none is critical |
| Free LLM quota or model churn (in S3 the 2.5-series returned 404) | High / low | A rules fallback for every LLM feature, the model list in config, caches |
| Embedding throughput on ARM (about 5 jobs/s for long bodies) | Medium / medium | Title vectors (131/s) plus 500-char bodies, incremental embedding, a nice'd worker |
| The rules parser breaks on unseen resume layouts | High / medium | LLM merge in the background, fresh hold-outs in P3 |
| Privacy: resume text goes to a free LLM provider | Low / high | Disclosed on the privacy page, an LLM toggle, a 24 h guest TTL, no raw files stored |
| A source complains about ToS | Low / medium | Respect robots and terms per S1, attribution and link-back, per-source kill switches |
| The 24-run budget overruns | Medium / high | Riskiest work first; cut scope with a DR when a phase overruns by 2 runs |
