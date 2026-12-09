# Product

<!-- impeccable:product-schema 1 -->

> Written by `impeccable init` in a delegated subagent run (30 Oct 2026) with no way to ask the owner questions.
> Every fact below comes from README.md, docs/BRIEF.md, docs/PRD.md, docs/DECISIONS.md, AGENTS.md, the live site
> and the delegation brief. Lines marked **[inferred]** are reasonable readings of that evidence that the owner has
> not confirmed. Lines marked **[open]** are undecided.

## Platform

web

## Users

- **Active switcher (primary).** An employed professional with 2 to 12 years of experience, any industry, applying to
  5 to 30 roles a week. India and global remote are the first markets; the index is global. They need one
  deduplicated, fresh feed ranked by real fit, with the reasons visible and their own alert emails folded in.
- **Early-career or graduate.** 0 to 2 years, a broad search across titles. They need to separate roles they qualify
  for from roles that hard-require 5+ years.
- **Career changer.** Moving industry or function (teacher to L&D, engineer to PM). They need transferable-skill
  evidence, and must-have gaps shown honestly instead of a flattering score.
- **Product Hunt visitor (launch day, 31 Oct 2026 07:01 UTC).** Curious, skimming, comparing JobLens to Jobright,
  Teal, Simplify and LinkedIn in their head. Often not job hunting today. **[inferred]** Mostly desktop first visit,
  then a mobile revisit.
- Not for: recruiters, employers, agencies (explicit non-goal).

Usage scene **[inferred]**: evenings and lunch breaks, on a laptop at home or a phone on a commute, in a tense and
repetitive task (triage, tailor, apply, track) that the user wants to finish quickly and trust.

## Product Purpose

Upload a resume once. JobLens pulls open jobs from many boards, company career pages (Greenhouse, Lever, Ashby,
Workable, Recruitee, SmartRecruiters, Workday) and the user's own job-alert emails, then ranks them by
evidence-backed fit, freshness and competition, so the user applies early to roles they can actually win.

Success: a first-time visitor sees a ranked, explained feed in under 60 seconds without an account; later, the
conversion from guest upload to a saved job, and the share of saves coming from the top 10 (tracked by app counters
and PostHog product analytics, DR-027).

Jobs to be done (PRD 3): one list across every board; know in 10 seconds whether I'm a credible applicant and why;
see new roles first; merge my alert emails; track applications without a spreadsheet; paste any link and get the same
analysis.

## Positioning

The score is a set of claims you can check. Every credited requirement cites a specific resume line; a requirement
without a cited line earns nothing; a missing must-have caps the score (69 with one gap, 49 with more) so a
flattering number cannot hide a dealbreaker. Competitors show a percentage and a keyword list (Jobscan, Teal,
Simplify), a band with sub-scores (Jobright, Huntr) or a paywalled rank (LinkedIn Top Applicant). None of them show
the line-to-requirement evidence or cap themselves. JobLens is also free, needs no account for the first result, and
ranks freshness and competition alongside fit.

## Operating Context

- Flow F1 (must-win, under 60 s): landing, upload PDF/DOCX/TXT (5 MB), editable profile from a rules parser at
  once, feed in under 2 s, background LLM merge and rerank polled from the page, on-demand fan-out adds results
  within about a minute.
- `/demo` opens a ranked feed for a fictional sample resume (Alex Rivera, product manager) with no sign-up.
- Deep check (JD Fit) reads the top 10 requirement by requirement. Guests get 3 free AI deep checks a day; signing in
  with Google or GitHub (free) makes them unlimited. LinkedIn sign-in shows "coming soon" until keys exist.
- Job detail: score breakdown (title, skills, seniority and years, location, salary, freshness, competition),
  evidence map, must-have cap explained in plain words, every source badge, posting age, original apply link.
- Being built now by another agent: a **JD Fit report** (requirement-to-resume-evidence wire map, must-have cap
  gauge, tailored top-5 bullets with a fabrication guard, honest gap talking points) and a **Check any JD** paste
  page.
- Applications: Saved, Applied, Interview, Offer, Rejected. Keyboard-operable, no drag-only UI. Guests keep this
  for 24 hours; sign-in keeps it.
- Add jobs (was Connect): paste a link, import a job-alert email, or the MV3 browser extension (loaded unpacked).
  JobLens never asks for a platform password.
- Delete my data: one click removes everything.

## Capabilities and Constraints

- Server-rendered Jinja + HTMX 2.0.4 (vendored). No JS framework, no build step, one CSS file
  (`joblens/web/static/app.css`) and one small `app.js`.
- CSP: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src
  'self'`. No inline scripts, no `on*` handlers, no external CDNs or hosted fonts.
- Self-hosted woff2 fonts, two families at most, subset.
- Budgets: Lighthouse mobile Performance >= 90, Accessibility >= 95, Best Practices >= 95, SEO >= 95. WCAG AA
  contrast. `make check` and `make scorecard` must stay green.
- $0 infrastructure: one Oracle free-tier ARM VM behind a Cloudflare quick tunnel and a Vercel rewrite. Requests
  must finish within 120 s; long work polls (no SSE).
- Free LLM quota is flaky; every AI feature has a rules fallback and every fallback card says so.
- Terminology in use: match score (first-pass, 7 signals, 100 points), fit check, estimate band (High / Medium / Low),
  must-have, nice-to-have, strong / partial / gap, capped, source badge, "Your jobs" (private jobs the user brought
  in), tracker stages.
- Decided: one score per job (DR-022, DR-037), an estimate band until a fit check gives a cited number. Glossary
  (DR-043): Estimate, Fit check, Fit report, Fit checks left; Applications (one page, Board and List).

## Brand Commitments

- Name: **JobLens**. Tagline in use: "Every job board, one lens." **[inferred]** The name and the lens metaphor stay;
  logo, palette and type may change (the delegation brief says "no brand restrictions").
- Voice (from current copy): plain, specific, honest about limits, no hype; sentence case; numbers stated exactly
  ("19 h ago", "capped at 69"); says what the product does not do.
- Privacy promises shown to users: the resume file is never stored, guest data is deleted after 24 hours, the AI step
  is optional, one click deletes everything, no ads or ad pixels, no resale; product analytics named on /privacy.

## Evidence on Hand

- Live index counts from `/healthz`-backed stats on the landing page (about 900k open jobs claimed in the brief;
  the landing showed 705,524 open in the last 45 days, 198,603 in the last 7 days, 13 sources and 234 countries on
  30 Oct 2026). Always render live numbers; never hardcode them (Jobright was publicly criticised for hardcoded
  counts).
- Eval results in `evals/REPORT.md` (ranking Recall@10, MRR, 0 credit without evidence, band accuracy).
- Fictional sample resumes in `evals/profile/resumes/` and the `/demo` persona Alex Rivera.
- Screenshots in `docs/screenshots/`.
- **Absent, must not be fabricated:** testimonials, user counts, press, "featured by" badges, interview-rate
  claims, company logos implying partnership. Product Hunt badges only after they are real.

## Product Principles

1. Evidence before number: never show a score the user cannot trace to a line in their resume.
2. Honest over flattering: gaps and caps are shown as plainly as strengths.
3. Value before account: the first ranked, explained result needs no sign-up.
4. Fresh first: a role's age and competition are part of fit, not metadata.
5. The user's data is theirs: minimal retention, one-click deletion, no platform passwords.

## Accessibility & Inclusion

WCAG 2.1 AA contrast and keyboard operability everywhere (the tracker already works without drag). Lighthouse mobile
Accessibility >= 95. Respect `prefers-reduced-motion`. Users read in English across India and global remote markets
**[inferred]**: long company names, non-Latin place names and mixed currencies (INR lakh, USD, EUR) must not break
layouts.
