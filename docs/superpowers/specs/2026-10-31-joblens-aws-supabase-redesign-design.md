# JobLens: production on AWS, Supabase user store, returning users, LinkedIn sign-in, end-to-end redesign

Status: approved 2026-10-31 ("continue working"); builder-check questions settled by the operator in section 2. Author: operator session (Claude). Builder: operator + subagents.

## 1. Intent

JobLens is live at https://getjoblens.vercel.app and launches on Product Hunt on **7 Nov 2026 08:01Z** (launch
gate 6 Nov 18:00Z). Saumya wants it to stand on proper footing before launch:

1. **Users can come back properly.** A signed-in user's account, resume profile, preferences, saved jobs, tracker,
   own jobs and fit reports must survive anything that happens to the server, and be there on any device.
   Supabase is already set up by Saumya for this.
2. **Production moves off the shared Oracle VM to AWS** (his $100 credits, pay-as-you-go plan, Mumbai), using AWS's
   free services where they help.
3. **LinkedIn sign-in is switched on** (Google and GitHub are already live).
4. **The design is improved end to end after deep research**, including a new logo: the current magnifier with a
   red half and a green half inside the lens looks odd (and the halves look identical to red-green colour-blind
   users, about 1 in 12 men).

## 2. Decisions made with Saumya (2026-10-31)

| Topic | Decision |
|---|---|
| Hosting | Move production to AWS: **pay-as-you-go plan, EC2 t4g.large (2 vCPU, 8 GB, arm64) in ap-south-1**. ~$40/month all-in; the $100 credit lasts ~2.5 months. Oracle VM stays as the dev box and a standby. |
| User data | **Option A**: the server keeps the fast live copy (SQLite); Supabase keeps a durable copy of everything signed-in users own, pushed within seconds; restore from Supabase when the server lacks a user's data. |
| Scope of the copy | Everything a signed-in user owns: account (email, name, sign-in identities), resume profile (encrypted), preferences, saved jobs + tracker, their own jobs, fit reports. |
| Guests | Keep the 24-hour guest window and the privacy promise; invite guests to sign in to keep their feed. Guest data never goes to Supabase. |
| Email sign-in | Not now (Supabase's built-in mailer is limited to 2 emails/hour to team addresses; a proper sender needs a domain). |
| LinkedIn | Activate "Sign In with LinkedIn using OpenID Connect". |
| Design | Delegated: research deeply, then do what is best. Saumya picks the logo from a shortlist. |
| Budget alerts | saumyadabi7@gmail.com (personal project). Budget `joblens-monthly` $45, gross of credits: 50% and 80% actual, 100% forecast. Created 31 Oct. |
| Go-ahead | After the builder check Saumya said "continue working": the doc is approved; the three builder questions below were settled by the operator (marked) and can be overridden. |

### Builder-check questions, settled by the operator (31 Oct)
1. **Two devices signed in at once both keep their feed** (operator's call: yes). Signed-in ownership moves from the
   session to the user: profile, feed, rerank, deep-check, fit-report and status routes check `user_id` when the
   session is signed in (guests keep session ownership). A re-upload by a signed-in user replaces their current
   profile for every device. This retires the "known v1 limit" in docs/accounts.md.
2. **CloudFront to EC2 hop** (operator's call): first choice is a **CloudFront VPC origin** (CloudFront reaches the
   instance over private AWS networking; the security group admits only CloudFront's VPC-origin security group, so
   the instance has no public inbound at all; it keeps a public IP only for outbound traffic). If AWS refuses a VPC
   origin for an instance in a public subnet, fall back to an HTTP custom origin restricted to CloudFront's
   origin-facing prefix list plus the secret origin header (traffic between CloudFront and an AWS origin stays on
   the AWS network, which AWS encrypts at the physical layer between facilities), and record that trade-off in
   DECISIONS.md. A NAT gateway ($40+/month) is ruled out by the budget.
3. **Account page can add sign-in methods** (operator's call: yes). "Add Google / GitHub / LinkedIn" runs the OAuth
   flow in link mode (signed state cookie carries the current user id) and attaches the identity to the signed-in
   user; an identity already attached to another JobLens account is refused with a clear message (no account
   merge). A method can be removed only if another remains. S13 is then done on one account.

### Builder-check findings applied
- `JOBLENS_SECRET_KEY` existed only in the project `.env`; it was copied to `~/.hermes/.env` on 31 Oct. The EC2
  bootstrap must carry this exact key; env sync on EC2 runs with a "require existing secret" guard and fails loudly
  instead of generating a new key.
- No signed-in users exist yet (0 users with identities, 0 Gmail grants), so the backfill is trivial and no existing
  user needs a consent notice.
- Supabase is in eu-west-1 (Ireland): the privacy page names Ireland.
- Backups outlive deletions: EBS snapshots (7 days) and the Oracle standby copy can hold deleted or guest data for up
  to 7 days. The privacy page says so; the Oracle copy's user tables are scrubbed after the rollback week.

## 3. Goals, non-goals, anti-goals

Goals
- Signed-in data has three independent copies: the live SQLite on the AWS box, daily EBS snapshots, and Supabase.
- Production on its own machine with a fixed origin (no quick tunnel), releases deployed from tested commits, and
  the site never reading files that are mid-edit.
- Returning users land in their own feed with "new since your last visit"; guests are invited, not nagged, to
  sign in.
- A coherent, research-backed visual system across every surface, a new logo, and refreshed launch assets.
- Nothing that is green on the P9 scorecard goes red; S9 (uptime) and S13 (real sign-ins) end green.

Non-goals
- Moving the job index (7 GB, ~716k jobs, embeddings) to Supabase (Free caps the DB at 500 MB). Jobs stay in SQLite
  on the app server.
- Supabase Auth, email sign-in, magic links.
- A custom domain (optional later step: buy a domain, point it at CloudFront, retire the Vercel hop).
- New product features beyond returning-user flows and an account page.

Anti-goals (failure even if it "works")
- The live site depends on Supabase being up (a paused free project must never take sign-in, saves or the tracker
  down).
- Resume content, preferences, notes, pasted JDs or fit-report text stored in Supabase in plaintext.
- A redesign that breaks the honesty principles: invented numbers, testimonials, user counts, or a score without
  its evidence.
- An unrehearsed cutover days before launch, or a cutover that loses any user write.
- Surprise AWS bills: no resource without a tag and a budget alert.

## 4. Constraints

- Stack stays: FastAPI + server-rendered Jinja + HTMX (vendored), one app.css (+ fit.css), small app.js, no build
  step. CSP stays strict (self-hosted fonts, max 2 families, no inline scripts or `on*` handlers).
- Lighthouse mobile >= 90 / 95 / 95 / 95 on landing and /jobs/sample; WCAG 2.1 AA; keyboard operable; reduced motion.
- The public URL stays **https://getjoblens.vercel.app** (Google/GitHub OAuth redirect URIs, Product Hunt, LinkedIn
  page all point at it). Vercel remains only as the brand-URL rewrite.
- Secrets live in `~/.hermes/.env` on the Oracle VM (added by Saumya with `~/ai-portfolio/set-key.sh NAME`), are
  never printed, never pasted in chat, and reach the app server by an automated, names-only sync.
- `JOBLENS_SECRET_KEY` is never rotated (it decrypts Gmail grants and, after this work, Supabase copies).
- Test suite (`make check`, ~1,092 tests) stays green; new code comes with tests (TDD).
- The VM's `~/job_search`, its crons and cloud-browser sessions are not touched except for the LinkedIn app task,
  which uses Saumya's LinkedIn cloud-browser profile as the operator has done before.

## 5. Workstream 1: production on AWS

### Approaches considered
| Approach | Trade-off | Verdict |
|---|---|---|
| Stay on Oracle, Supabase only | $0, 22 GB RAM, but shared with the agent and job bots (all 4 uptime failures in the last 24 h came during heavy agent runs) and the quick-tunnel origin | Rejected by Saumya |
| AWS free plan (m7i-flex.large 8 GB) | ~$81/month in Mumbai, credits last ~5 weeks; account closes at 6 months unless upgraded | Rejected |
| **AWS pay-as-you-go, t4g.large** | ~$40/month, ~2.5 months of credits, then billed; full control, own box | **Picked** |

### Target architecture
```
browser ─HTTPS─> Vercel (getjoblens.vercel.app; vercel.json rewrite + X-Robots-Tag rules only)
                   │
                   ▼
                 CloudFront distribution (*.cloudfront.net, free TLS, always-free 1 TB/10M req)
                   │  adds secret header X-JobLens-Origin-Key; /static/* cached, everything else not cached
                   ▼
                 EC2 t4g.large, Ubuntu 24.04 arm64, ap-south-1, Elastic IP
                   security group: app port only from the CloudFront origin-facing prefix list;
                                   SSH only from the Oracle VM's public IP
                   uvicorn joblens.main:create_app (1 worker) + ingest/embed/purge/uptime timers + supasync service
                   SQLite data/joblens.db (WAL) + data/vectors + models/   on a 40 GB gp3 volume
                   │                                   │
                   ▼                                   ▼
          EBS snapshots daily (DLM, keep 7)     Supabase Postgres (schema `joblens`, encrypted user copy)
```
- The app rejects requests without the correct `X-JobLens-Origin-Key` (except loopback health checks), so the origin
  only answers CloudFront. Client IP handling (`X-Vercel-Forwarded-For`) is unchanged.
- CloudFront origin read timeout 60 s; all viewer methods allowed; cookies, query strings and all headers except Host
  forwarded; static assets cached per the app's immutable versioned cache headers.

### AWS account setup
- Saumya signs in once (`aws login --remote --profile portfolio --region ap-south-1`) and upgrades to the
  pay-as-you-go plan. With that short-lived root session the operator creates an IAM user **`joblens-deployer`**
  limited to what this design needs (EC2/EBS/EIP/SG, CloudFront, DLM, Budgets read/write, CloudWatch alarms, SSM
  public parameters for AMI lookup) and stores its key as profile `joblens` in `~/.aws/credentials` (0600). The
  root session is not used again.
- Every resource is tagged `Project=joblens`. An **AWS Budget** of $45/month alerts by email at 80% actual and 100%
  forecast. A CloudWatch alarm on `StatusCheckFailed_System` recovers the instance.

### Deploy model (fixes "the live site reads my working tree")
- Layout on EC2: `/srv/joblens/releases/<git-sha>/`, `/srv/joblens/shared/{data,models,logs,.cache,.env}`, a venv
  keyed by the requirements hash, and `/srv/joblens/current` -> the active release.
- `scripts/deploy.sh <ref>` runs from the Oracle VM: requires `make check` green and a pushed commit; builds the
  release dir on EC2, links shared state, takes a SQLite backup if a migration is pending, flips `current`,
  restarts the API, checks local and public `/healthz` plus key pages, and flips back automatically on failure.
- Secrets: an Oracle timer pushes the managed keys from `~/.hermes/.env` to EC2's `shared/.env` over SSH when they
  change (names only in logs) and restarts the API, keeping the "key live within ~2 minutes" behaviour.

### Migration and cutover
1. Provision; bootstrap packages, users, units (adapted from `deploy/systemd/`), CloudFront; deploy HEAD.
2. Rehearsal: copy the DB with SQLite's online backup API from Oracle, rsync data + models (Mumbai to Mumbai,
   minutes), run the app on EC2 behind CloudFront (not public yet). Measure S5 (feed p95, first feed) and memory
   on 8 GB; check ingest and embed runs complete; run the browser QA walkthrough against the CloudFront URL.
3. Cutover (target **by 4 Nov 08:00Z**, at least 2 days before launch): pause Oracle ingest timers, put the Oracle
   API into a short read-only maintenance mode (writes get a friendly 503), take a final online backup, copy, start
   EC2 services, point the Vercel rewrite at CloudFront, verify the public URL and key flows, then stop the Oracle
   API, tunnel, proxy-sync and ingest timers. Expected write-blocked window: under 10 minutes.
4. Rollback (if EC2 misbehaves in the first week): point Vercel back at an Oracle tunnel; copy back the small user
   tables from EC2 (or restore them from Supabase). The Oracle units stay installed but disabled.

### After the move
- Ingest, embed, purge, uptime and supasync run only on EC2 (single writer).
- The Oracle VM is the dev box: tests use temp DBs as today; evals that need the live index run against a refreshed
  dev copy or over SSH. Scorecard rows that read production state (S4 DB sample, S9 uptime log, S10 ingest journal,
  S13 identities) fetch it from EC2 over SSH; S6/S7 browser checks still run from the Oracle VM.
- An external watchdog on the Oracle VM checks the public URL every 5 minutes and alerts Saumya on Telegram after
  3 consecutive failures (two vantage points instead of one).
- The JobLens LinkedIn connector keeps its 1 request / 4 s, 400/day cap.
- `docs/deploy.md`, the RUNBOOK and the `joblens-build` skill are rewritten for the new topology.

## 6. Workstream 2: Supabase as the durable copy of user data

### Approaches considered
| Approach | Trade-off | Verdict |
|---|---|---|
| **A. Durable copy** (server SQLite live, Supabase mirror + restore) | No added latency, site independent of Supabase; two copies to keep consistent | **Picked** |
| B. Supabase as the live user DB | One source of truth; every signed-in page waits on Supabase, a paused free project takes accounts down, large rewrite of ~8 modules and their tests | Rejected |
| C. Supabase Auth + data | Adds email links; Google's consent screen would show `<ref>.supabase.co`; OAuth apps redone; mailer still needs a domain | Rejected |

### What is copied (signed-in users only)
| Local data | In Supabase | Plaintext columns | Encrypted (`enc`) |
|---|---|---|---|
| users | `joblens.users` keyed by a new stable `uid` (UUID) | email, display name, providers, created_at, last_seen_at | - |
| identities | `joblens.identities` | provider, subject, user uid | - |
| profiles | `joblens.profiles` | uid, timestamps, parser, llm status, resume sha256 | profile JSON, preferences, resume text |
| saved_jobs | `joblens.saved_jobs` | uid, status, updated_at | note, job snapshot (title, company, place, apply URL, source keys) |
| user_jobs + private jobs | `joblens.user_jobs` | uid, via, platform, added_at | external ref, private job snapshot (full job fields) |
| fit_reports | `joblens.fit_reports` | id, status, created_at, finished_at | title, company, source URL, JD text, stage-2 and AI results |

Not copied, by design: sessions, OAuth grants (Gmail tokens), extension pairing tokens (credentials: after a
disaster users sign in and reconnect), guest data, caches (llm/match/rerank), AI usage counters, the job index.

### Mechanism
- **Capture**: SQLite triggers on the copied tables write `(table, key, op)` rows to a local `sync_outbox` in the
  same transaction as the change. Every current and future write path is covered without editing it. Trigger
  `WHEN` clauses skip guest rows and public jobs, so ingest is unaffected.
- **Push**: a `joblens-supasync` systemd service (long-running, polls every few seconds) reads the outbox in batches,
  loads the current local row, upserts it (or deletes it) in Supabase in one transaction, then clears the outbox
  rows. Supabase unreachable -> exponential backoff; the outbox keeps everything; the site is unaffected.
- **Backfill** (`joblens supasync backfill`), **verify** (`joblens supasync verify`: counts and content hashes local
  vs remote), and `/healthz` exposes sync lag and pending count (no data, no secrets).
- **Restore**: on an OAuth callback, if no local identity matches but Supabase has one, the user and all their data
  are imported (saved jobs re-link to local jobs by source keys, else become closed placeholders so the tracker
  stays intact). `joblens supasync restore --email` does the same by hand, and a full-server restore re-imports all
  users.
- **Delete**: "Delete my data" deletes locally; the triggers delete the user row in Supabase, which cascades to every
  child table there.
- **Encryption**: Fernet with a key derived by HKDF from `JOBLENS_SECRET_KEY` (info `joblens-supabase-v1`), separate
  from the OAuth-state and Gmail-token keys. The secret is backed up in the Oracle VM's `~/.hermes/.env` (never in
  the git-synced vault). Losing it makes the Supabase copies unreadable, by design.
- **Supabase security**: tables live in a dedicated schema `joblens` that is not exposed to the Data API, RLS is on
  for every table with no policies, and the app connects through the IPv4 session pooler as a least-privilege role
  `joblens_sync` (created by the first migration) that can only touch schema `joblens`. Schema changes are SQL
  migration files applied by a small runner.
- **Free-plan pausing**: a heartbeat row is written every 6 hours so the project never looks idle.
- New dependency: `psycopg[binary]` 3.x (pip-audit and bandit stay clean).

### Local data-model fixes this needs (found while designing)
- `fit_reports` belong only to a session today (`session_id NOT NULL ... ON DELETE CASCADE`), so a signed-in user's
  reports disappear when they sign out or their session expires, and the guest upgrade does not move them. Add
  `user_id`, allow `session_id` NULL, move reports on sign-in, detach them on sign-out.
- Signed-in sessions expire 30 days after sign-in even for active users: make them sliding (renew when less than
  15 days remain).
- Add `users.uid`, `users.last_seen_at`, `users.prev_seen_at` (for "new since your last visit"), and stable `uid`s
  on profiles, saved jobs and user jobs for cross-system identity.

## 7. Workstream 3: returning users and guests

- **Signed-in user opens `/`**: goes straight to their feed with a dismissible "Welcome back, {first name}. {N} new
  matches since {last visit}." line. The landing stays reachable from the footer. Crawlers and guests always get the
  landing.
- **Guest with a live session opens `/`**: a slim "Continue where you left off" bar on the landing with the time
  left before deletion and "Sign in to keep it".
- **Sign-in invitations** (inline, never modal, dismissible, shown at most once per moment): after the first feed
  renders, on the first save, on the tracker and saved pages, and in the "session ended" page. Copy states what is
  kept, that it is free, and that everything can be deleted with one click.
- **Account page `/account`** (signed in): email, connected sign-in methods (Google, GitHub, LinkedIn), what is
  stored and where (AWS Mumbai server; encrypted copy in Supabase), last sign-in, sign out, delete everything.
  Reached from an account menu in the top bar.
- **Privacy page**: updated for AWS hosting, Supabase as a processor (its region), what is encrypted, what is
  plaintext, retention (signed-in data kept until the user deletes it; guests 24 h), deletion.

## 8. Workstream 4: LinkedIn sign-in

- Create the LinkedIn developer app "JobLens" in Saumya's logged-in cloud-browser profile, associated with the
  existing company page (linkedin.com/company/getjoblens), with the privacy policy URL and the **new logo** (so this
  runs after the logo is picked). Previous attempt stalled on the logo upload: use CDP file upload into the cloud
  session; if that fails, hand Saumya a held-open live-view link for that one click.
- Verify the page association, add "Sign In with LinkedIn using OpenID Connect", set the redirect URL
  `https://getjoblens.vercel.app/auth/callback/linkedin`, then write `JOBLENS_LINKEDIN_CLIENT_ID/SECRET` straight
  into `~/.hermes/.env` without printing them. The code path already exists and is tested.
- Done when `/auth/login/linkedin` returns 302 to LinkedIn and Saumya completes one real sign-in (S13).

## 9. Workstream 5: end-to-end redesign and new logo

Process (impeccable skill):
1. **Research** (running now): fresh critique of every live surface at 1440 and 390 px; competitors (Jobright, Teal,
   Simplify, Huntr, Careerflow, Welcome to the Jungle, Wellfound, LinkedIn, Indeed, Naukri, Instahyre, Cutshort,
   Glassdoor, recent Product Hunt launches); craft references (Linear, Vercel, Raycast, Stripe, Superhuman...); logo
   research. Output `docs/design/RESEARCH-2.md`.
2. **Direction**: the lead decides (delegated by Saumya) whether to evolve the eye-test world or replace it, records
   it in `DESIGN.md` v2 and `docs/design/DIRECTION.md`, and shows Saumya a short preview (logo shortlist + 2-3
   rendered screens) before rolling it out. Red/green as brand colours and the full-bleed duochrome band go; verdict
   colours stay meaningful and always pair with a shape/label so they work for colour-blind users.
3. **Logo**: concepts are being explored now (lens kept, no red/green halves, legible at 16 px). Saumya picks from a
   shortlist on a preview link.
4. **Build**, surface by surface, each shipped and verified: tokens and components, top bar/footer, landing,
   upload/start, feed (including card density and the repeated "not deep-checked" text), job detail, JD Fit report,
   Check any JD, saved, tracker, connect, account (new), privacy/terms, errors, empty and limit states, mobile.
5. **Brand exports** to `deploy/brand/`: logo-400.png, ph-thumb-240.png, linkedin-banner-1128x191.png, og.png
   (1200x630), three PH gallery images 1270x760 from real screens, favicon.svg, apple-touch-icon, icon-192, manifest.
   The operator updates the LinkedIn page and Product Hunt listing from these files.

Quality bar per surface: desktop and mobile screenshots reviewed, Lighthouse budgets met, `make check` green, the
S6/S7/S12 scorecard rows green, no console errors.

## 10. Workstream 6: launch items already pending

- S13: Saumya completes one real sign-in with each enabled provider (best done after Supabase sync is live, so his
  account is the first one copied).
- S9 clears with time once production is stable; S10 depends on Workday's maintenance window (timer at 00:30Z).
- Product Hunt: first comment, gallery and thumbnail refreshed from the new brand exports before 6 Nov; video and
  pricing stay optional. The 6 Nov 18:00Z gate (cron 2aa67f50afc3) decides keep or push.
- Backlog not in this scope: ingest-time dedupe root cause, S2 DEV robustness, app.css size (the redesign may shrink
  it).

## 11. Sequencing (target dates, UTC)

| When | Work |
|---|---|
| 31 Oct | This doc approved; research + logo shortlist; Saumya: AWS login + plan upgrade, Supabase keys, logo pick; IAM user; EC2 provisioned and bootstrapped; Supabase schema applied |
| 1 Nov | Local model fixes + outbox + supasync + restore (TDD); deploy pipeline; EC2 rehearsal behind CloudFront; DESIGN.md v2; tokens, top bar, landing |
| 2 Nov | Returning-user flows + account page; LinkedIn app; feed, job detail, fit report, check |
| 3 Nov | Remaining surfaces; brand exports; second rehearsal |
| 4 Nov (by 08:00Z) | Cutover to AWS |
| 4-5 Nov | Full scorecard on the new topology, Lighthouse, QA; Saumya's real sign-ins; docs, RUNBOOK and skill updated |
| 6 Nov 18:00Z | Launch gate |

## 12. Risks and mitigations

- **8 GB vs today's 22 GB of page cache**: feed latency could rise. Measured in rehearsal against the S5 targets; if
  p95 > 1 s, tune SQLite cache/mmap and the warm-up, or run on t4g.xlarge only temporarily with Saumya's OK (cost).
- **Burstable CPU**: ingest and embed bursts may draw surplus credits ($0.04/vCPU-hour); monitor
  `CPUSurplusCreditsCharged`; ingest keeps Nice/CPUWeight limits.
- **Credits run out (~mid-January 2027)**: budget alerts; prepare an AWS Activate Founders application ($1,000;
  JobLens has a site and a LinkedIn page); Oracle standby can take production back.
- **LinkedIn guest endpoints may treat an AWS IP differently**: keep the caps; watch S10.
- **Supabase pooler/limits/pausing**: heartbeat, backoff, outbox; site never depends on it.
- **Redesign vs time**: ship surface by surface; never leave the site half-migrated at the end of a day; launch gate.
- **Secret loss**: `JOBLENS_SECRET_KEY` backed up on the Oracle VM; documented.

## 13. What Saumya needs to do

1. Approve this doc.
2. AWS: run `aws login --remote --profile portfolio --region ap-south-1` once, and upgrade the account to the
   pay-as-you-go plan (Billing and Cost Management -> Upgrade plan). Tell the operator which email should get the
   budget alerts.
3. Supabase: `~/ai-portfolio/set-key.sh SUPABASE_DB_URL` (Connect -> Session pooler URI, keep `[YOUR-PASSWORD]` in it)
   and `~/ai-portfolio/set-key.sh SUPABASE_DB_PASSWORD`.
4. Pick a logo from the shortlist link.
5. Later: one real sign-in with Google, GitHub and LinkedIn; possibly one click in a live browser for the LinkedIn
   logo upload or page verification.

## 14. Left to the builder

IAM policy JSON, AMI and package details, CloudFront policy choices within section 5, systemd unit adaptations,
outbox/batch sizes and backoff, Supabase column types and migration numbering, restore edge cases within section 6,
visual details within the direction recorded in DESIGN.md v2, and copy within the existing voice (plain, specific,
honest, sentence case).
