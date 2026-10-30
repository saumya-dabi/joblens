# P4 evaluation report: matching (stages 1-3)

Date: 2026-10-29. Machine: aarch64 VM, 4 cores shared with the ingest timers and the body-embedding backfill
(`joblens-embed.service` was running during every run below; load average 5-6.5). Live DB `data/joblens.db`
opened read-only, LLM disabled for the known-item eval (rules parser only).

## Run 5 re-measure (30 Oct 2026, 01:00-01:20 UTC)

Run 5 changed the feed's candidate pooling (on-screen filters now apply to one cached pool per profile) and the
resume parser's locations (P3 follow-up, `evals/profile/REPORT.md`), so the P4 numbers were measured again on the
same live index, read-only, LLM off, with `nice -n 10`:

```
unset JOBLENS_DB_PATH
nice -n 10 .venv/bin/python evals/match/latency.py                                  # -> evals/match/LATENCY.md
nice -n 10 .venv/bin/python evals/match/eval.py --ranker feed --out evals/match/results.json
# "before the parser fix" = the committed run 5 feed code (HEAD 3a87686), same index, 01:01 UTC:
nice -n 10 .venv/bin/python evals/match/eval.py --ranker feed --no-readme --out .cache/results_before.json
```

| run | split | Recall@10 | Recall@20 | MRR | viol@20 | neg leaks | eval p50 / p95 ms |
|---|---|---:|---:|---:|---:|---:|---|
| run 4 (29 Oct, section 1) | total | 0.8714 | 0.9000 | 0.6661 | 0 | 0 | 886 / 1,435 |
| run 5 HEAD feed, old parser | total | 0.8714 | 0.9000 | 0.6634 | 0 | 0 | 1,445 / 2,465 (load, see below) |
| **run 5 final** | DEV | 0.8571 | 0.8857 | 0.6253 | 0 | 0 | |
| **run 5 final** | HELD-OUT | 0.8857 | 0.9143 | 0.7062 | 0 | 0 | |
| **run 5 final** | **total** | **0.8714** | **0.9000** | **0.6658** | **0** | **0** | 609 / 1,088 |

No regression from the pooling change: the same 61 of 70 hits and the same 9 misses as run 4 (p016, p027, p037,
p043, p045, p052, p056, p060, p068), MRR within 0.001 (one hit moving a place is 0.002-0.005), 0 violations and 0
hard-negative leaks, so `diagnose.py` wasn't needed. The parser fix changed the parsed locations of 11 of the 70
resumes (three "York City" -> "New York City", Montréal / Manila / Bogota found, two job titles no longer read as
places); none changed hit/miss, and p059 (Montréal now parsed) moved from rank 3 to 2. The only other rank change
between the two run 5 evals is p052 (miss) 26 -> 27.

**Latency** (`evals/match/LATENCY.md`, 10 personas x 5 runs, 01:16 UTC, quiet box: no embed or ingest unit
running): **p50 507 ms, p95 719 ms** (max 747; first run per persona 553 / 744; cold first call 3.0 s). Per stage
p95: embed 49, filter 25, BM25 267, dense 60, fetch 82, score 367 ms. Peak RSS 575 MB. PASS (< 2 s).
**Body-vector coverage**: 136,890 of 154,338 indexed jobs (88.7%) have a body vector (run 4: 26,323 of 148,453,
17.7%); 101,710 unique titles. A first run at 01:00 UTC, while the embed backfill was finishing and the test suite
ran alongside, measured p50 1,289 / p95 2,219 ms (dense p95 1,463 ms, cold page cache for the new body
segments); a re-run five minutes later on the idle box gave p50 523 / p95 771 ms. Latency on this VM is dominated
by concurrent load, so compare runs taken under the same conditions.

## Acceptance (PLAN P4)

| criterion | target | result | status |
|---|---|---|---|
| known-item Recall@10 (all 70 pairs) | >= 0.85 | **0.8714** (61/70) | PASS |
| known-item Recall@10, held-out half only (35 pairs, not used for tuning) | (>= 0.85) | **0.8857** (31/35) | PASS |
| MRR (all pairs) | >= 0.6 | **0.6661** (held-out 0.7066) | PASS |
| hard-constraint violations in the top 20 | 0 | **0** (70 queries x 20 results) | PASS |
| hard-negative leaks into the top 20 | 0 | **0** of 85 negatives (43 personas) | PASS |
| feed p95, stages 1+2, full index | < 2 s | **1,084 ms** (latency.py, 50 runs); 1,435 ms in the eval run (70 cold-ish queries) | PASS |
| JD Fit band accuracy | >= 9/10 | **10/10** (strict primary label 9/10) | PASS |
| JD Fit credit without evidence | 0 | **0** | PASS |

## 1. Known-item retrieval (`evals/match/`)

70 pairs: a real visible job from the live index plus a synthetic, clearly fictional resume written for it; 16
industries, 13 countries (set description in `evals/match/README.md`). Pairs are split by number: **DEV = even**
(used to diagnose misses and choose fixes), **HELD-OUT = odd** (run only after the fixes were frozen).

Commands:
```
unset JOBLENS_DB_PATH
.venv/bin/python evals/match/eval.py --ranker feed --out evals/match/results.json      # after (21:48 UTC)
.venv/bin/python evals/match/eval.py --ranker stub --out evals/match/results_stub.json # lexical baseline
# "before": the committed (HEAD) feed code, run the same evening on the same live index:
git archive HEAD | tar -x -C <scratch>; ln -s $PWD/data $PWD/models <scratch>/
(cd <scratch> && .venv/bin/python evals/match/eval.py --ranker feed --no-readme --out .cache/results_head_now.json)
```

| ranker | split | n | Recall@10 | Recall@20 | MRR | viol@20 | neg leaks | eval p50 / p95 ms |
|---|---|---:|---:|---:|---:|---:|---:|---|
| before (HEAD feed) | DEV | 35 | 0.7143 | 0.8571 | 0.5491 | 2 | 0 | |
| before (HEAD feed) | HELD-OUT | 35 | 0.8571 | 0.8857 | 0.6778 | 0 | 0 | |
| before (HEAD feed) | total | 70 | 0.7857 | 0.8714 | 0.6134 | 2 | 0 | 983 / 1,370 |
| **after** | DEV | 35 | **0.8571** | 0.8857 | 0.6257 | 0 | 0 | |
| **after** | **HELD-OUT** | 35 | **0.8857** | **0.9143** | **0.7066** | 0 | 0 | |
| **after** | total | 70 | **0.8714** | **0.9000** | **0.6661** | **0** | **0** | 886 / 1,435 |
| stub (BM25 + filters) | total | 70 | 0.6714 | 0.7286 | 0.5094 | 0 | 0 | 1,526 / 2,021 |

The held-out gain is smaller than the DEV gain (+1 pair vs +5), as expected when the DEV misses drove the fixes:
the honest improvement is 0.857 → 0.886 Recall@10 and 0.678 → 0.707 MRR. No pair that was a hit before became a
miss; five hits moved down 1-3 places (p010 3 → 6, p047, p054, p059, p061 by one). The eval-run latencies above
include the query embedding of every persona (first call) and ran under the backfill's CPU load; the HEAD feed
measured the same evening had a similar p95 (1,370 ms), so the new code didn't make the feed slower.

Per industry, Recall@10 (after; n = pairs):

| industry | n | before | after |
|---|---:|---:|---:|
| customer_support | 4 | 0.75 | 0.75 |
| data_ml | 5 | 1.00 | 1.00 |
| design | 4 | 0.75 | 1.00 |
| education | 4 | 0.75 | 0.75 |
| finance_accounting | 4 | 0.50 | 1.00 |
| government_public_sector | 3 | 0.67 | 0.67 |
| healthcare_nursing | 4 | 0.50 | 0.75 |
| hospitality_retail | 4 | 0.75 | 0.75 |
| hr_recruiting | 4 | 0.75 | 0.75 |
| legal | 4 | 0.75 | 0.75 |
| manufacturing_engineering | 4 | 0.75 | 1.00 |
| marketing | 5 | 1.00 | 1.00 |
| operations_supply_chain | 4 | 0.75 | 1.00 |
| product_management | 5 | 0.80 | 0.80 |
| sales | 6 | 0.83 | 0.83 |
| software_engineering | 6 | 1.00 | 1.00 |

Per country (Recall@10, after): US 0.75 (before 0.50), GB 0.87, IN 1.00 (before 0.75), AU / CA / DE / FR / NL / SG
1.00, remote 0.75.

**Constraint violations**: 0 in the top 20 of all 70 queries. Before, p058 (a junior/mid persona) was shown
"Recruitment Coordinator Intern" jobs (seniority intern, employment_type full_time) at ranks 14-15; retrieval now
excludes intern-level and internship jobs unless the prefs ask for them, the same rule as
`evals/match/constraints.py`. **Hard negatives**: 0 of 85 leaked (56 wrong country, 9 internship, 20
dealbreaker); collapsed `also_ids` are checked too.

### What changed (diagnosis in `evals/match/DIAGNOSIS.md`)

Root causes over the 10 DEV misses: coarse, light location scoring (8), freshness too strong (5), no per-company
diversity (5), the role noun dropped from "Sales Associate" in the BM25 query (1), older resume titles weighed like
the current one (1), title-family gaps the title channels can't bridge (2, not fixed), near-equivalent competitors
(2). No target was lost to a hard filter. Fixes: location tiers (city with aliases > remote > same state > same
country) at weight 0.15 plus a local dense retrieval channel over the user's cities; freshness weight 0.07 with a
21-day half-life; per-company diversity (same-company same-title postings collapsed with `also_ids`, at most 2 per
company in any 10 results); trailing "Associate"/"Lead" kept as the role noun; resume titles weighted 1.0 / 0.9 /
0.85 by recency; the intern rule; dealbreakers also checked as whole words in the description. Details in
`docs/matching.md`.

## 2. Latency (`evals/match/LATENCY.md`)

```
.venv/bin/python evals/match/latency.py      # 2026-10-29 21:51 UTC
```
10 fictional personas x 5 runs, `feed.rank_all` (stages 1+2, diversity included) on the live index: 148,453 jobs
with a title vector (96,915 unique titles), 26,323 with a body vector.

| metric | ms |
|---|---:|
| p50, all 50 runs | 864 |
| **p95, all 50 runs** | **1,084** |
| max | 1,125 |
| p50 / p95, first run per persona (includes query embedding) | 906 / 1,084 |
| cold first call in a fresh process | 3,599 |

Per stage p95: embed 149, filter 24, BM25 277, dense 378, fetch 155, score 370 ms. Peak RSS 477 MB.

## 3. JD Fit (stage 3, `evals/jdfit/`)

Not re-run in this session (no stage-3 code was changed); numbers read from `evals/jdfit/results.json` and
`evals/jdfit/REPORT.md`, run 2026-10-29 21:34 UTC, prompt `jdfit-v3`, command
`.venv/bin/python -m evals.jdfit.eval --fresh`. 10 synthetic JDs against one fictional resume, labels set by hand
before any run, fallbacks 0.

| metric | result |
|---|---|
| band accuracy | **10/10** (strict, primary label only: 9/10) |
| credit without evidence | **0** (0 revoked by validation) |
| must-have gap detection on the 4 non-fit JDs | **4/4** |
| Spearman, run-1 scores vs labels | **0.823** |
| drift, cached re-run | 0 (no band changes) |
| drift, uncached re-run | mean 2.5, max 8 points, 0 band changes |

## 4. Body-vector coverage at eval time

`data/vectors/manifest.json` at 21:48 UTC (known-item eval start): 26,323 body rows; LATENCY.md (21:51 UTC):
26,323 of 148,453 indexed jobs (17.7%) have a body vector. Jobs without one are retrieved and scored on the title
vector alone (dense = title similarity). The backfill (`joblens-embed.service`, ~11 bodies/s) was still running,
so later runs will see more body vectors and can differ.

## 5. Limitations (read before trusting the numbers)

- **Small sample.** 35 held-out pairs: one pair is 2.9 points of Recall@10. The held-out 0.886 has a wide
  uncertainty band (31/35; a 95% Wilson interval is roughly 0.74-0.96). Total Recall@10 includes the DEV half the
  fixes were chosen on.
- **The set favours location features.** Each synthetic resume was written for its target job, so the persona
  usually lives in the target's city and (for 8 of 10 DEV misses) set remote_ok=false. The location changes help
  this set more than they may help real users who search beyond their city. The held-out gain (+1 pair) is the
  fairer estimate of the generic effect.
- **One resume per job.** Near-identical postings from other companies in the same city can legitimately outrank
  the target and count as misses (p052, p060 are close cases).
- **Unfixed misses** (all 9, both halves): p016 (14), p027 (21), p037 (14), p052 (25), p060 (23), and four not
  in the top 50: p043, p045 (held-out; not inspected, by design), p056, p068 (title-family gaps: the target title
  shares nothing with the parsed resume titles and has no body vector yet).
- **Parser follow-ups (P3; fixed in run 5, see `evals/profile/REPORT.md`).** `joblens/profile/rules.py` turned "New
  York City" into "York City" and sometimes put a job title into locations ("Nurse Practitioner, MA, USA"). Retrieval compensates only
  generically (city aliases; the correct first location still matches). Location strings without a state code
  ("Bengaluru, India") can't match a job that only carries a state ("Karnataka").
- **Index drift.** Results are on a live index that ingests every 2 h and a body backfill in progress; the same
  code gives slightly different numbers later (the committed results of the HEAD feed earlier the same day gave
  Recall@20 0.857 and 1 violation; the re-run on the later index gave 0.871 and 2).
- **Latency under load.** All timings were taken while the body backfill used ~3 of 4 cores; numbers on an idle
  box should be lower.
- **JD Fit** is one resume x 10 JDs on free-tier models; see `evals/jdfit/REPORT.md` for its own caveats.
