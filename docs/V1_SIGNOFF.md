# JobLens V1 sign-off (2026-11-03)

Live: https://getjoblens.vercel.app (Vercel brand URL) -> CloudFront `d2csfv4efcx1d0.cloudfront.net` -> EC2
t4g.large, ap-south-1 (Mumbai), since **2026-11-03 09:43Z**. Oracle VM (`hermes-a1`) no longer serves JobLens.

## Architecture (owner decision 2026-11-03, option 3)
- **AWS EC2**: app server + the job catalog (SQLite, ~8.7 GB, 970,915 jobs at cutover) on its EBS disk; daily EBS
  snapshots (keep 7), recovery alarms, SNS alerts.
- **AWS S3**: `joblens-backups-788575282739` (private, SSE-S3, 7-day lifecycle on `catalog/`); nightly
  `joblens-s3backup.timer` 21:30Z (consistent snapshot + quick_check + gzip + vectors + manifest).
- **Supabase** (eu-west-1): durable, field-encrypted copy of signed-in users' data (users, identities, profiles,
  saved jobs, tracker, fit reports) via the SQLite outbox + `joblens-supa` worker; restore on sign-in ON.
- **AI**: free Gemini keys only, two Google projects (`gemini` + `gemini2`); Hermes/OmniRoute stays out of public
  traffic; site-wide 600 calls/day cap, guests 3 deep checks/day.

## Evidence
| Check | Result | When |
|---|---|---|
| Scorecard 13/13 (Oracle, before cutover) | all rows PASS (S1 1907 tests, S3 band 10/10 fallbacks 0, S4 0/50, S13 real Google+GitHub+LinkedIn sign-ins) | 08:02-08:21Z |
| Scorecard on AWS (S1,S2,S5,S6,S7,S8,S12) | 7/7 PASS: S1 1930 tests, S2 R@10 0.909 MRR 0.736, S5 p95 0.041 s / first feed 2.37 s, S6 Lighthouse 100/100/100/100 (private feed SEO 66 noindex, waived), S7 0 console errors, S8 0 open, S12 10/10; scorecard 13/13 | 10:04-10:12Z |
| 4-viewport sweep (1440/768/390/375 x 11 pages) on AWS | 220/221; only FAIL = 404 at 1440 "not_blank" heuristic (54 KB PNG; vision-checked: complete, sparse page) | 10:05Z |
| Cutover data integrity | `PRAGMA quick_check` ok on EC2, jobs 970,915 = Oracle snapshot; vectors 842 files identical; dead lists identical | 09:31-09:40Z |
| Public pages after cutover | / /jobs/sample /check /privacy /connect /terms /healthz 200, /demo 303, OAuth google/github/linkedin 302 | 09:44Z, 10:03Z |
| Supabase runbook steps 0-7 | key fingerprints match; migrate + canary; 7/7 live tests; backfill 9 = expected 9; push 9/0 failed; healthz enabled, pending 0, dead 0; verify ok (7 tables local == remote); scratch restore drill ok (3 users, 0 orphans); restore flag on | 09:47-10:03Z |
| Guest E2E on AWS | landing, upload, feed, deep check 1 PASS; deep check 2 fell back (only one Gemini key on EC2 at the time, fixed in 58bf8a2); re-run blocked by the per-IP daily guest quota (resets 00:00Z) | 09:45Z, 09:50Z |

## Fixed today (commits on main)
261b0db clock-dependent test; 9eb5df7/328d32e/87bd963/58bf8a2 LLM chain (dead quota + OpenRouter 401 -> two free
Gemini projects, also on EC2); venv editable install re-pointed from the stale plan-a worktree (ingest/resplit ran old
code); live resplit (163 false merges -> 0); c313fef S4 scorer rule; d84f41a S13 LinkedIn handshake judge; 4bb505d
LinkedIn sign-in (no PKCE); 8e13519 44 px touch targets + phone card <= 240 px + compact /saved (sweep 176/221 ->
220/221); 1263b84 J-loupe extension icons + versioned favicon URLs; b873e98 Supabase pre-enable fixes (migration
0019); d7b2eb7 nightly S3 backup.

## Open (not blocking V1)
- Guest E2E deep checks 2-3 on AWS: re-run after 00:00Z (quota); a direct LLM call on EC2 worked (47.5 s on the 5th
  model while the first four cooled down after the morning's evals).
- OpenRouter key dead (401): renew to add a third free AI fallback.
- Check a JD form redesign: moved to the redesign session (hand-off in `joblens-wt/redesign/.superpowers/jdcheck-handoff/`).
- LinkedIn company page logo is still the old magnifier mark (operator task in the cloud browser).
- Oracle rollback copy (read-only, services disabled) deleted by one-shot cron `abff90ccee8a` on 2026-11-10 10:00Z if AWS is healthy.
- Product Hunt launch moved to 2026-11-04 08:01Z (12:01 AM PST); see "Launch day" below.
- LinkedIn company page logo = J-loupe and cover = v3 banner since 2026-11-03.

## Launch day (2026-11-04, verified 06:00-06:30Z, before the 08:01Z Product Hunt launch)
- Production: EC2 release 165600c (v3 redesign + one-score pane fix), CloudFront + getjoblens.vercel.app. joblens-api,
  joblens-supa, s3backup timer active; disk 48%, 5.9 GB RAM free; ingest/embed/purge/uptime timers scheduled.
- Public routes: / /signin /jobs/sample /check /privacy /terms /connect /robots.txt /sitemap.xml /healthz = 200,
  /demo = 303, unknown path = 404. No "open source", repo link or owner name on any public page; /healthz not linked.
- Layout and fitness: v1_signoff sweep 221/221 PASS (11 pages x 1440/768/390/375); integration renders 15 screens,
  0 horizontal overflow, 0 targets under 44 px, 0 fonts under 12 px; vision review of landing + demo feed at 1440/390:
  no blocking defects. Card-vs-pane probe on /demo: 20 cards, 0 mismatches (10 checked). Sign-in popup check ALL PASS.
- Product Hunt (joblens-3): "Scheduled November 4th, 2026 12:01 AM PST" re-verified; added categories (Resume tools,
  Job boards, Hiring software) and pricing Free (were empty); logo J-loupe and 3 v3 gallery frames unchanged.
- Portfolio: headline JobLens card links getjoblens.vercel.app, /check and /work/joblens (all 200); /jdfit 307 -> /check.
- Scorecard 06:14Z: 11/13. S1-S8, S11-S13 PASS (S1 2008 tests). S9/S10 FAIL only because the judges still read Oracle's
  logs/uptime.jsonl and journal, frozen at the 2026-11-03 cutover. Same checks on EC2: uptime 242/243 ok in 24 h
  (99.6%), ingest feeds/ats/workday last runs Result=success. Follow-up: point S9/S10 at EC2 (ssh joblens-prod).
- Fixed on EC2 06:20Z: joblens-embed.service failed every run since the cutover (PermissionError on
  shared/data/vectors/.lock, owned by `ubuntu` from the manual copy). chown'd every ubuntu-owned file under
  shared/ (except joblens.db, group-writable) to joblens; embed restarted, backlog 71,318 jobs / 35,842 new titles.
  Those jobs still ranked via BM25 meanwhile.
- Polish noted, not blocking: footer has no "Check a JD" link; "235 countries" counts territories.
- 06:40Z: LinkedIn page tagline changed to "Every job board, ranked by the lines in your resume. Every score cites the
  line that earned it." (member view verified; share-edits post declined). PH maker comment drafted in
  .builder/ph_maker_comment.txt; PH allows comments only after launch, so one-shot cron 15d0b94e5582 (08:06Z) posts it
  and confirms the post is live. Cloudflare challenged the cloud browser on PH at 06:41Z; if it still does, the cron
  sends the text for a manual paste.
- 06:50Z: closed the open items. Scorecard S9/S10 now judge the production host over ssh (`JOBLENS_PROD_SSH`,
  default `joblens-prod`; "" or "local" = this machine): S9 100% (249/249), S10 12 live sources, 1.11% failed
  targets -> scorecard 13/13. Footer gains "Check a JD"; the landing count reads "countries and territories".
  Shipped as 8e63817 at 07:15Z: a5fd3a7 and 1d4e70d each rolled back on /jobs/sample 000, because the health gate's
  60 s per-request cap is shorter than a fresh release's first snapshot load under embed CPU (40-65 s); 8e63817 raises
  it to 180 s. Post-deploy: every public route 200 (/demo 303, unknown 404), sweep 221/221, no failed units.
- 08:01Z Product Hunt launch LIVE ("Launching today", producthunt.com/products/joblens-3); maker comment posted 08:05Z
  (present once after reload). LinkedIn page post published 08:10Z as JobLens (urn:li:activity:7523656946692837376,
  "Post to Anyone"; share-to-profile prompt declined). Free directories (Saumya OK'd Google sign-in with his name):
  Launching Next submitted (#174445, free queue ~4 months); TinyLaunch listed (startup 32974, free launch Dec 7 2026,
  awaiting approval); Indie Hackers product page indiehackers.com/product/joblens (published). Refused for the
  vercel.app domain: SaaSHub, Uneed, BetaList (also paid-only), StartupBase. Skipped: Fazier free tier (needs badge on
  our homepage), Future Tools + PeerPush (human-verification check; not bypassed), Microlaunch (paid).
- 10:43Z: public address moved to https://joblens.club (DR-025). Deployed e7a062e (PUBLIC_BASE_URL default, UAs,
  extension 0.1.1), envpush PUBLIC_BASE_URL=https://joblens.club to EC2 (api + supa restarted), Vercel domains:
  joblens.club serves; getjoblens.vercel.app, www.joblens.club and joblens-azure.vercel.app 308 with path and query.
  OAuth: joblens.club callbacks added beside the old ones (Google client + branding homepage/privacy + authorised
  domain, GitHub app + homepage, LinkedIn app); all three accept the new redirect_uri. Verified: 13 public routes on
  joblens.club (200, /demo 303, unknown 404), canonical/og/sitemap/robots on joblens.club, same-origin POST passes
  CSRF, sign-in starts send redirect_uri=https://joblens.club/auth/callback/*, sweep 221/221, uptime public ok.
  Listings moved: Product Hunt website + maker comment, LinkedIn page website/overview + launch post, Indie Hackers,
  TinyLaunch. Launching Next (#174445, in the free review queue) has no edit form; its old link 308s here.
- 11:40-11:55Z (Saumya asked for the optional items; he set up Google Search Console himself): Uneed listing created at
  joblens.club (description corrected to fit-first ranking, Free pricing, not open source) and booked in the free
  waiting line for 2027-06-13 (no paid upgrade). StartupBase listing complete (100% checklist: tagline, description,
  5 job/AI tags, India, J-loupe logo, 3 launch screenshots, Free pricing, first comment) as a Draft; its standard free
  queue unlocks only after the account upvotes 3 launches and leaves 1 comment, which is community participation left
  to Saumya. SaaSHub not submitted: its submit page asks AI agents to have the human submit (guidance kept in
  .builder/directory_submissions.md). Portfolio Amplify mirror: /jdfit and /creditlens fallback pages (eaba37f).

