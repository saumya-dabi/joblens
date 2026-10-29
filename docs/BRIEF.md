# JobLens: product brief

## The ask (owner, 29 Oct 2026, lightly edited)
> I'm planning to build a job platform where you can sync all the job platforms and upload your resume. It
> analyses all the relevant listings on the job portals and gives you the jobs that best fit your requirements.
> Iterate until you reach the best decision, then build it end to end.

## Decisions the owner made up front
| Question | Answer |
|---|---|
| Who v1 is for | A public web app anyone can use: upload a resume and get ranked jobs. Sign-in is only needed to save and track. |
| Sources to sync | All of them: company career pages through public ATS APIs (Greenhouse, Lever, Ashby, Workable), free aggregator APIs (Adzuna, Jooble), LinkedIn and Naukri public listings, job-alert email sync (Gmail), and startup boards (Wellfound, Instahyre, Cutshort, iimjobs). Also: "sign-in options should be there for all the platforms, and use them to get the jobs available per user". |
| Jobs and market | All roles and industries, global. |
| Code and hosting | A public GitHub repo and a free live URL served from the VM (Cloudflare tunnel behind a stable Vercel URL), linked from the owner's portfolio. |
| Build budget | Build until v1 is live and the evals pass, with a hard cap of 24 autonomous runs and a Telegram update per milestone. |

## Product in one line
Upload your resume once. JobLens pulls jobs from every board and from your own job-alert feeds, then ranks them
by evidence-backed fit, freshness and competition, so you apply early to the roles you can actually win.

## Why this can win (thesis to validate in P0)
1. **Fragmentation.** Seekers check 5 to 10 boards plus alert emails. Duplicates and stale posts waste hours.
2. **Freshness decides outcomes.** Applying in the first 24 to 48 hours of a posting matters more than volume.
   In the owner's own search, applications to postings that were weeks old converted 0 of 67, while interviews
   came from fresh postings.
3. **Trust.** Most "AI match scores" are unexplained numbers. JobLens shows the resume line behind every point
   of the score, and caps the score when a must-have is missing.

## Must-haves for v1
- Upload a resume (PDF, DOCX or TXT) without an account, get an editable profile and preferences, and see a
  ranked feed in under 60 seconds.
- The feed covers many sources, with dedupe, freshness, source badges and the original apply link.
- Every score can be explained: each requirement maps to an evidence line, and must-have gaps are visible.
- Sign-in with Google, GitHub or LinkedIn (plus an email magic link if it can be done for $0) saves the profile,
  saved jobs and an application tracker.
- "Connect your platforms": a per-user sync that relies on the user's own sign-ins (see DR-001).
- Live at a stable public URL, with a public repo, a README and evals/REPORT.md.

## Non-goals for v1
- Applying to jobs on the user's behalf.
- Anything for employers (posting jobs, an ATS).
- Paid infrastructure, paid data or a custom domain.
