# Inbox: steering notes from the owner

Newest notes go at the bottom. At the start of each run, the builder applies every note not yet handled and marks
it `[handled run N]`.

<!-- notes below -->

- 2026-10-29T16:40Z [operator audit of run 2] [handled run 3]: Run 2 ran on the free fallback model for 85 seconds and closed P0 and P1
  without meeting their criteria. Both are reopened. Fix these before anything else:
  1. DECISIONS.md: run 2 marked every DR FROZEN and deleted the option analyses (the file shrank to 42 lines).
     Restore the analyses from commit 4f92986 (`git show 4f92986:docs/DECISIONS.md`), keep any real evidence from
     run 2, and re-score. A DR is FROZEN only with spike evidence.
  2. S1 covered 10 keyless APIs only. Still missing: Workday cxs, Recruitee, Workable, USAJobs, LinkedIn guest
     (rate-capped), Naukri public search, Wellfound, Instahyre, Cutshort, iimjobs/hirist, Indeed and the Common Crawl
     seeding test. Include a table with fields and rate limits, per PLAN.md.
  3. S2 (embeddings on ARM), S3 (resume parsing) and S4 (Vercel proxy, cookies and an OAuth-style callback) were never
     run. S4 is critical because OAuth depends on it.
  4. PRD.md is 18 lines. Write the real PRD described in the P0 exit criteria.
  5. P1 acceptance is not met: no project venv (it used the Hermes Python), no SQLite schema or migrations, no ruff,
     the health route is /health on port 8000 instead of /healthz on 8710, and the run-2 commit was never pushed.
  In your next Telegram update, tell Saumya that run 2's "P0 and P1 complete" was reverted after this audit.

- 2026-10-30T10:32Z [handled run 6]: Adzuna and Jooble are paid so leave it but allow the sign in option for them and continue the iteration cycle for the product till it becomes best use whatever skills you need for that.
  (Operator note: "sign in option" = Google/GitHub/LinkedIn OAuth. The operator is creating those apps now; the
  builder verifies each one once its keys exist. Iteration is specified as PLAN.md P9. Product Hunt launch is the
  target; the operator handles Product Hunt itself.)

- 2026-10-30T12:35Z [handled run 7]: currently we are using it on free APIs of mine it seems so can we make it live normally with free trial attempts ... no limit on sign in just put a fall back on normal search if AI credits starve
  (Operator spec, agreed with Saumya. Do this before other P9 work.)
  1. Guests (no account): 3 AI deep checks and 3 AI resume reads per UTC day, counted per guest session AND per client IP
     (`main.client_ip`, so clearing cookies doesn't reset it). Signed-in users: no per-user limit.
  2. Site-wide daily AI budget (config, e.g. JOBLENS_LLM_DAILY_CALLS, default 600 calls) shared by everyone. When it
     is spent, or when every free model is in cooldown, all AI features fall back to the normal non-AI match score
     with a clear note; nothing errors. The resume falls back to the rules parser.
  3. Remove `omniroute` from JobLens's default LLM chain (Hermes itself runs on that gateway; public traffic must
     never starve it). Gemini + OpenRouter :free only.
  4. UI: when a guest hits the limit, show "You've used today's 3 free AI checks. Sign in (free) for unlimited, or
     come back tomorrow. The match score below still works." with the sign-in buttons. Show remaining tries near the
     Deep check button for guests.
  5. Tests for counters (guest session, IP, signed-in bypass, global cap, UTC reset) + live check on the deployed URL.
     Note it in docs/DECISIONS.md as a DR and in BUILD_LOG.

- 2026-10-30T12:50Z [handled run 9: A (JD Fit merged, standalone retired), run 10: C live (portfolio c049a14), run 11: B every surface live; run 11: B finish list + PH gallery 3, C redesign section (portfolio 389cee8); all asks live]: and lastly I want you to make my jd fit project with this only and once the idea is finalised use impecceable to design the best UI possible for us ... first one [merge JD Fit into JobLens, retire the standalone site] and also update the portfolio and place job lens there JD fit can be updated ... Whole JobLens: landing, upload, feed, job detail and the new JD Fit report, as one consistent product ... no restrictions over this design the best as per the use case after the research ... try to complete it by the product launch if not completed then push the launch
  (Operator spec, agreed with Saumya. Order: the free-trial item above FIRST, then A, B, C. Deadline: everything
  live and verified by 2026-10-31T05:00Z; an operator launch gate at 05:15Z keeps or pushes the Product Hunt launch
  (00:01 PDT = 07:01Z) based on what is live. Plan runs so each one ships a working, deployed slice; never leave
  the live site half-migrated at the end of a run.)
  A. JD Fit merged into JobLens. Source: ~/ai-portfolio/jdfit (engine, evals, web/ wire-map UI); JobLens already has
     the scoring engine in joblens/match/jdfit. Add its missing stages: tailored top-5 bullets in the JD's vocabulary
     with the rule-based fabrication guard (no number not in the source line), and honest gap talking points. One
     JD Fit report page reachable from (1) every job in JobLens ("Full fit report") and (2) a "Check any JD" entry
     where a user pastes JD text or a job URL. Keep the signature requirement-to-resume-evidence map, the must-have
     cap, and "no credit without a cited line". Each report counts as one AI deep check for guests and obeys the
     site-wide AI budget fallback. Port the jdfit evals into evals/jdfit (band accuracy, credit-without-evidence 0,
     fabricated numbers 0/20); no regression vs the standalone numbers. Then retire the standalone: point
     jdfit-engine.vercel.app (and the portfolio's /jdfit redirect) at the JobLens JD Fit page, verify, then stop the
     jdfit service/tunnel on the VM. In github.com/saumya-dabi/jd-fit-engine add a README banner "JD Fit now lives
     inside JobLens" with the link; do not archive or delete the repo.
  B. Redesign the whole product with the `impeccable` skill (load it; run its setup/context step, init -> PRODUCT.md,
     new-work -> DESIGN.md). Research first: how Teal, Jobright, Simplify, Huntr, Jobscan, Welcome to the Jungle
     (Otta), Wellfound and LinkedIn Jobs present feeds, fit and resume matching; write findings to
     docs/design/RESEARCH.md. No brand restrictions: logo, palette and type may all change if research supports it.
     Surfaces: landing (Persuade mode), and in Operate mode upload/start, feed, job detail, JD Fit report, saved,
     tracker, connect/sign-in, privacy/terms, errors, empty and limit-reached states, mobile. Verify with rendered
     screenshots at desktop and mobile sizes, Lighthouse, the full test suite and `make scorecard`; nothing that was
     green may go red. If the logo changes, export to deploy/brand/: logo-400.png, linkedin-banner-1128x191.png,
     ph-thumb-240.png, 3 Product Hunt gallery images 1270x760 (real screens), og.png. The operator updates
     LinkedIn and Product Hunt from those files; do not log in anywhere.
  C. Portfolio (~/portfolio, load the `portfolio-site-deploy` skill): make JobLens the headline project in the
     demos/lab section and the command palette; the JD Fit card becomes "JD Fit, now inside JobLens" linking to the
     JobLens JD Fit page; /jdfit redirect -> that page; refresh /work/joblens with the merge + redesign. Never edit
     the portfolio between 01:45Z and 02:45Z on Tue/Sat (blog cron). Verify the live URLs return 200 and show the
     change.
  Telegram: one update when each of free-trial, A, B, C is live, plus any blocker.

- 2026-10-30T15:45Z [operator, agreed with Saumya]: Product Hunt launch PUSHED to Sat 2026-11-07 00:01 PST (08:01Z), verified "Scheduled" on the PH edit page. New deadline for free-trial + A, B, C: live and verified by 2026-11-06T18:00Z (this replaces the 2026-10-31T05:00Z deadline and the 05:15Z launch gate above). Keep the per-item Telegram updates, and when A, B and C are ALL live send one final Telegram message headed "JobLens: all asks done" listing each verified live URL (JobLens JD Fit page, jdfit-engine redirect, portfolio /jdfit and /work/joblens), the scorecard pass count, and the deploy/brand/ files the operator must upload to LinkedIn/Product Hunt.

- 2026-10-30T16:40Z [Saumya, via operator]: "now work overnight with continuous iterations on job lens whole 5 hours limits utilise well and properly end to end and update me over telegram". OVERNIGHT SPRINT 16:45Z-21:45Z: the Claude builder now fires every 15 min (a tick is skipped while a run is in progress, so runs go back to back). Use every run fully: 2 waves of up to 4 parallel subagents, riskiest first. Priority order: (1) INBOX item B redesign, shipped live surface by surface (landing + feed first), each verified with desktop/mobile screenshots, Lighthouse and `make check`, nothing green may go red; (2) INBOX item C portfolio; (3) red scorecard rows S2 (tune on DEV only), S6 (landing perf, feed SEO), S7 (QA-05). S9 (uptime window) and S13 (needs a real human sign-in) are not builder work. Every run ends with a Telegram update (<= 10 lines): what shipped live with URLs, scorecard before -> after, what the next run takes. Do not start new work after 21:30Z: commit, push, write the build log and send the update.

- 2026-10-31T07:50Z [Saumya, via operator] [handled close-out]: "Continue the remaining works and conclude". Applied U6 option "S6: measure /jobs/sample" (DR-017), finished run 12's QA-26 fix, QA-31, PH gallery 2, workday timer, resplit; STATUS DONE.
- 2026-10-31T09:50Z: logo pick: 3 (J-loupe) [Saumya, Telegram] + "also update the favicon too". [handled by operator: favicon, header mark, app icons, og.png, deploy/brand logo/thumb/banner switched to J-loupe with lamp #ffb000 dot on ink tiles; the accent itself is still settled with the redesign]
- 2026-10-31T15:15Z [Saumya, via portfolio session]: "there is another session running on joblens work tell them to update this to make it proper". [handled continuation 2026-10-31T16:50Z: main 0327152 live (/terms -> linkedin.com/company/getjoblens, no open-source text; /connect serves joblens-extension-0.1.0.zip + install steps; no public page links the repo); cherry-picked to plan-a/plan-b, merged into redesign; PH + LinkedIn page swept clean 16:15Z]
  Context ("this"): Saumya made github.com/saumya-dabi/joblens PRIVATE today (visitors get 404) and doesn't want the code shared yet.
  The portfolio has already dropped every repo link and open-source claim. Two live JobLens pages still assume a public repo:
  1. /terms (joblens/web/templates/terms.html:33): "JobLens is open source. Questions, corrections and security reports go to the
     project's issue tracker" -> github.com/saumya-dabi/joblens/issues (404). Drop the open-source claim and give a contact that works
     and does not name Saumya (his no-visible-link rule); if JobLens has no contact of its own yet, ask him on Telegram.
  2. /connect: the extension's "Install instructions" link -> github.com/saumya-dabi/joblens/tree/main/extension (404), so nobody can
     install the extension now. Serve it from the app instead (e.g. a versioned zip of extension/ without node_modules, with the
     developer-mode steps on the page) or another route Saumya approves.
  The same terms.html line is in the plan-a, plan-b and redesign worktrees: fix it there too, or make sure the merge carries the fix,
  so the redesign doesn't bring it back. Then sweep templates/static/docs/brand copy, the PH listing and the LinkedIn page for
  "open source", "MIT" or repo links, and verify on the live site that no public page links github.com/saumya-dabi/joblens.

- 2026-11-01T11:15Z: there is service status at bottom which is not relevent so at the final signoff I am not expecting these things check these kind of things as well let me know is it included in plan or not
  (Operator spec: Do not wait for signoff to fix this.
  1. Remove the raw `/healthz` 'Service status' link from `joblens/web/templates/base.html` and across all active worktrees (plan-a, plan-b, redesign). Keep `/healthz` as an unlinked machine health endpoint for uptime/synthetic monitors, but never surface machine/debug links in user-facing navigation.
  2. Perform a pre-signoff sweep across all consumer surfaces: eliminate developer-only artifacts, raw API/JSON links, dev jargon, debug banners, or internal references. Ensure user-facing UI is 100% polished and consumer-grade.) [handled run 13]

- 2026-11-01T11:47Z: And ensure everything work end to end as planned and it should be a conclusion run for the launch of V1. This also includes the UI checks in all the devices and other end to end check understood then conclude
  (Operator spec: V1 conclusion sign-off requirements:
  1. Full multi-device responsive UI verification across desktop (1440px), tablet (768px), and mobile (390px/375px) on all live flows (landing, demo feed, job detail, JD Fit report, connect/sign-in, saved/tracker, terms/privacy). Verify zero horizontal overflow, legible typography, touch targets >= 44px, and clean responsive reflow.
  2. End-to-end integration verification: guest flow (resume upload -> feed ranking -> 3 free deep checks -> limit banner), authenticated flow (Google/GitHub/LinkedIn OAuth -> Supabase sync -> unlimited checks), and AWS production cutover health.
  3. Final sign-off deliverable: all scorecard rows green, zero open high/medium QA items, and a definitive V1 launch verification report before marking STATE DONE.)
- 2026-11-02T08:19Z [Saumya, TUI, answers to the operator's questions]:
  1. "Pause JobLens until the Claude limit renews (no free-model builds)" -> driver 2afc46ddc292 re-pinned to claude-opus-5-5/anthropic (`hermes cron edit --model claude-opus-5-5 --provider anthropic --pin`); fallback 1e13c842c34f stays paused. Free models never build JobLens.
  2. AWS cutover (B11): "Any time after the rehearsal passes, with a Telegram heads-up 30 min before".
  3. LinkedIn sign-in: "Try a different automated upload; if it fails, I'll do a 2-min step in a live browser".

- 2026-11-02T11:03Z [Saumya, Telegram]: "Can you use this model for continue the work of joblens" -> driver 2afc46ddc292 switched to cc/claude-opus-5-5 via provider omniroute-claude (same Opus 5.5, routed through OmniRoute at 127.0.0.1:20128) from its next run; the run in progress finishes on the direct anthropic provider. Still Claude-only: no free-model builds.
- 2026-11-02T11:08Z [Saumya, Telegram]: "This one won't hit the limit thats why asking the switch" -> gate: on OmniRoute a 429 is transient (15-min retry, no wait for the 21:00Z renewal).
- 2026-11-02T11:25Z [Saumya, Telegram]: "If disrupted use the model I asked you" -> every JobLens restart/resume uses cc/claude-opus-5-5 via omniroute-claude: driver 2afc46ddc292 pinned to it; the paused fallback 1e13c842c34f is also pinned to it (was free auto-best) so it can never resume on a free model. Subagents inherit the run's model.
- 2026-11-02T11:55Z [Saumya, Telegram]: "Go for more then this will reduce the complete time" -> wave 5 (D12+D13) runs in parallel in worktree joblens-wt/wave5; driver reviews/merges it after D11.
- 2026-11-02T12:14Z [Saumya, Telegram]: "Go for 6 agents" -> 6 parallel Opus agents (B4 fix, wave5, S4 dedupe, B11 prep, E2E harness, read-only pre-sign-off audit).
- 2026-11-03T07:37Z [Saumya, Telegram]: "Cutover go and also ensure oracle one frees after this" -> B11 after V1 sign-off; after a green cutover stop+disable every joblens-* unit on Oracle (frees CPU/RAM); keep the DB file + read-only copy for the 7-day rollback window, then delete it (one-shot cron).
- 2026-11-03T08:06Z [Saumya, Telegram]: "Why are we using aws database we need to use supabase aws is for instance and s3 storage box and supabase for database and hermes is the AI key" -> chosen split: user data durable in Supabase (Plan A sync+restore ON, verified); job catalog SQLite on EC2 disk + nightly S3 backup; AI via Hermes OmniRoute (reverse SSH tunnel EC2->Oracle 127.0.0.1:20128) first, Gemini fallback; site-wide 600 calls/day cap. Supersedes INBOX 2026-10-30 item 3 (omniroute out of chain).
- 2026-11-03T08:06Z [Saumya, Telegram]: "Go for the third one" -> FINAL split (supersedes the previous line): user data durable in Supabase (Plan A sync+restore ON after verify); job catalog SQLite on EC2 disk + nightly S3 backup; AI = Gemini free keys only (gemini + gemini2), Hermes/OmniRoute stays OUT of public traffic (DR as of 2026-10-30 kept).
