# Documentation index

Start with the [project README](../README.md). Paths below are relative to this folder.

## Product and plan

| Doc | What it covers |
|---|---|
| [BRIEF.md](BRIEF.md) | The owner's original ask, up-front decisions, must-haves and non-goals for v1 |
| [PRD.md](PRD.md) | Problem, users, jobs to be done, core flows F1-F6, v1 scope, success metrics and risks |
| [PLAN.md](PLAN.md) | Phases P0-P8 with run budgets and acceptance criteria, plus scope changes after P0 |
| [DECISIONS.md](DECISIONS.md) | Decision records DR-001 to DR-014 with weighted option scores and spike evidence |
| [BUILD_LOG.md](BUILD_LOG.md) | What each build run did, with the commands and numbers that back each claim |
| [INBOX.md](INBOX.md) | Steering notes from the owner to the build runs, marked when handled |

## How it works

| Doc | What it covers |
|---|---|
| [sources.md](sources.md) | Every connector: endpoint, auth, cadence, rate limits, closure, posting date, ToS; retention, re-split and ingest reliability |
| [matching.md](matching.md) | Stages 1 and 2: embeddings, hard filters, BM25 + dense + local channel with RRF, the 0-100 score, diversity, latency, known limits |
| [WEB.md](WEB.md) | Web app page map, design notes, accessibility checks, browser walkthroughs and known gaps |
| [accounts.md](accounts.md) | OAuth sign-in (Google, GitHub, LinkedIn), guest upgrade, Gmail alert sync, token encryption, account deletion |
| [user-sync.md](user-sync.md) | Job-alert email parsers and their accuracy, alert import API, paste-a-link flow and SSRF rules |
| [extension.md](extension.md) | The JobLens Sync Chrome extension: install, pairing, sync, privacy, permissions, per-platform parsers, API |
| [deploy.md](deploy.md) | How the public URL works: systemd units, Cloudflare quick tunnel, Vercel rewrite, proxy-sync (tunnel URL and env keys), uptime check, failure modes |
| [aws.md](aws.md) | AWS EC2 production: the nightly S3 backup of the job catalog (joblens-s3backup timer), enabling it, restore |
| [LAUNCH_REPORT.md](LAUNCH_REPORT.md) | v1 launch report: what shipped, acceptance metrics, known gaps, v2 backlog |
| [../AGENTS.md](../AGENTS.md) | Conventions for anyone (human or agent) working in the repo |
| [../deploy/systemd/README.md](../deploy/systemd/README.md) | Installing the ingestion and embedding systemd units |
| [../extension/README.md](../extension/README.md) | Short install and pairing guide for the extension |

## Evals

| Doc | What it covers |
|---|---|
| [../evals/REPORT.md](../evals/REPORT.md) | P4 matching report: known-item recall and MRR, constraint checks, latency, JD Fit summary, limitations |
| [../evals/match/README.md](../evals/match/README.md) | How the known-item set is built and how to run the harness |
| [../evals/match/DIAGNOSIS.md](../evals/match/DIAGNOSIS.md) | Root causes of the DEV-half misses and the fixes chosen from them |
| [../evals/match/LATENCY.md](../evals/match/LATENCY.md) | Feed latency (stages 1+2) on the live index, per stage and per persona |
| [../evals/jdfit/REPORT.md](../evals/jdfit/REPORT.md) | JD Fit (stage 3) band accuracy, evidence validation, gap detection and drift, per JD |
| [../evals/jdfit/NOTES.md](../evals/jdfit/NOTES.md) | Hand-written notes for the JD Fit report: models used, validation examples, prompt history |
| [../evals/profile/REPORT.md](../evals/profile/REPORT.md) | Resume parsing: golden set and hold-outs, rules vs LLM vs hybrid, remaining failures |
| [../evals/dedupe/README.md](../evals/dedupe/README.md) | Dedupe eval files and the labelling rule for "same opening" |
| [../evals/dedupe/RESULTS.md](../evals/dedupe/RESULTS.md) | Labelled-pair dedupe precision and recall, with every disagreement listed |
| [../evals/dedupe/PROD_CHECK.md](../evals/dedupe/PROD_CHECK.md) | Production spot check of 50 merged jobs, the merge vetoes and the re-split |
| [../evals/web/FIRST_FEED.md](../evals/web/FIRST_FEED.md) | Upload-to-first-feed timing over 5 fictional resumes |

## Spikes (P0 evidence)

| Doc | What it covers |
|---|---|
| [../spikes/001-source-reachability/README.md](../spikes/001-source-reachability/README.md) | S1: which of 24 job sources are reachable from the VM, with fields, limits and ToS; Common Crawl board seeding |
| [../spikes/002-embeddings/README.md](../spikes/002-embeddings/README.md) | S2: local bge-small embeddings on ARM, throughput, brute-force search and title/body fusion |
| [../spikes/003-resume-parsing/README.md](../spikes/003-resume-parsing/README.md) | S3: rules vs LLM resume parsing on 10 fictional resumes and 2 hold-outs |
| [../spikes/004-vercel-proxy/README.md](../spikes/004-vercel-proxy/README.md) | S4: Vercel external rewrite to a Cloudflare quick tunnel: cookies, redirects, uploads, OAuth round trip, limits |
| [../spikes/005-alert-email/README.md](../spikes/005-alert-email/README.md) | S5: first synthetic job-alert email parsing test |
