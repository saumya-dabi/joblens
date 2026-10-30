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
