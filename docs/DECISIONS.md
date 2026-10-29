# Decision records

Statuses: **OPEN** (decide in P0), **PROVISIONAL** (default chosen, validate in P0), **FROZEN** (decided;
change it only with a new DR), **FIXED** (set by the owner's brief or a hard constraint).

| ID | Decision | Status |
|---|---|---|
| DR-001 | How "sign in to every platform and sync jobs per user" works | PROVISIONAL |
| DR-002 | A stable public URL for $0 | PROVISIONAL |
| DR-003 | The OAuth callback contract | FIXED |
| DR-004 | LLM usage on free tiers | FIXED |
| DR-005 | Matching architecture | PROVISIONAL |
| DR-006 | Source mix for the global index | OPEN |
| DR-007 | App stack (backend, frontend, storage) | OPEN |
| DR-008 | Guest data and privacy | PROVISIONAL |
| DR-009 | Name | PROVISIONAL |

## DR-001: Per-user platform sync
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

**Provisional choice: B, with C as the baseline every user gets.** A is rejected for three reasons:
- it breaks the platforms' terms of service;
- it gets users' accounts restricted, because LinkedIn and Naukri challenge automated logins from data-centre IPs
  with CAPTCHA and 2FA;
- storing third-party passwords is an unacceptable security liability for a public app.

LinkedIn's official APIs don't expose job recommendations, so "Sign in with LinkedIn" provides identity only. The
extension and the alert emails provide the personalised feed.

**P0 score (criteria: user value 30, $0 feasibility 25, legal/privacy risk 20, effort 15, differentiation 10; each subscore /10, weighted to /100).** Scores are initial evidence-based assessment; S5 validates only synthetic parsing feasibility, not real sender templates.

| Option | Value | Free | Legal/privacy | Effort | Differentiation | Weighted |
|---|---:|---:|---:|---:|---:|---:|
| A. Server-side user credentials | 8 | 6 | 0 | 3 | 7 | 49.5 |
| B. User-side extension + read-only alerts + identity OAuth + URL paste | 9 | 8 | 9 | 5 | 9 | 81.5 |
| C. Public listings only | 5 | 10 | 10 | 9 | 3 | 76.5 |

S5 verdict (`spikes/005-alert-email/`): four fictional plain-text fixtures (LinkedIn, Naukri, Indeed, Glassdoor) parse source/title/company/location/apply URL; 4/4 unit cases pass. This shows deterministic parsing is feasible, but **does not** establish actual sender layouts, broad coverage or real message accuracy. Option B remains provisional pending connector/extension validation; alert parsing remains fixture-first.

## DR-002: A stable public URL for $0
Quick-tunnel URLs change on every restart, and OAuth needs fixed redirect URIs.

**Provisional:** the Vercel project `joblens` serves https://getjoblens.vercel.app with an external rewrite (a
reverse proxy) to the current tunnel. A timer re-points it whenever the tunnel URL changes.

**Validate in S4:** cookies, redirects, upload size and latency. **Fallback:** a static frontend hosted on Vercel,
with API calls proxied the same way.

## DR-003: OAuth callback contract (FIXED)
The callback is `https://getjoblens.vercel.app/auth/callback/{provider}` for google, github and linkedin. The app builds
every absolute URL from PUBLIC_BASE_URL, never from the request's Host header.

## DR-004: LLM usage (FIXED)
Free tiers only: the Gemini free tier (with model rotation that respects per-day quotas), OpenRouter free models, and
a local OpenAI-compatible gateway. Every LLM result is cached. Every feature must still work, in a degraded form,
when no LLM is available.

## DR-005: Matching architecture (PROVISIONAL)
Retrieve (filters, BM25 and local embeddings), then apply a deterministic multi-factor score, then use an LLM rerank
with cited evidence for the top N only (ported from the JD Fit Engine).

**Rationale:** running an LLM on every job doesn't scale to a global index on free tiers, and deterministic scoring
keeps the feed fast and explainable.

## DR-006: Source mix (OPEN)
Decide from the S1 evidence.

## DR-007: Stack (OPEN)
**Default proposal:** Python FastAPI, SQLite (WAL and FTS5) and in-process vector search. For the frontend, either
server-rendered pages (Jinja and HTMX) or a Vite/React single-page app served by the API.

Decide on build speed, UX quality and the constraints of the Vercel proxy.

## DR-008: Guest data and privacy (PROVISIONAL)
**Guests:** the resume is processed on the server. The profile is kept against an anonymous session for 24 hours,
then deleted. The raw file is never stored.

**Signed-in users:** the profile and saved jobs are stored, and one click deletes all of it. No resale and no
third-party tracking.

## DR-009: Name (PROVISIONAL)
JobLens: "every job board, one lens". The `getjoblens.vercel.app` subdomain is reserved.
