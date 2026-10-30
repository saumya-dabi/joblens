# Known-item misses: diagnosis (DEV half only)

The 70 pairs are split by pair number: **DEV = even** (p002, p004, ... 35 pairs), **HELD-OUT = odd** (35 pairs).
Only DEV misses were inspected while choosing fixes; HELD-OUT was run once the fixes were frozen and is the honest
number. `eval.py --split dev|held` runs one half and every run reports both halves (`summary.by_split`).

Commands (2026-10-29, live DB read-only, LLM off, body-vector backfill running):
```
.venv/bin/python evals/match/diagnose.py --split dev --json .cache/diag_dev_before.json   # on the committed feed results
.venv/bin/python evals/match/diagnose.py --split dev --results evals/match/results.json      # after the fixes
```
`diagnose.py` re-parses each missed persona, re-checks the target against the hard filters, finds its rank in the
uncapped BM25 list and the full dense ranking (allowed jobs only), re-runs Stage 2 and prints the target's
components next to the top 10.

## DEV misses before the fixes (10 of 35; rank > 10)

| pid | industry | parsed profile (titles; skills n; years; seniority; locations) | prefs | target (title @ company; location; cc; workplace; seniority) | before: where lost | after rank |
|---|---|---|---|---|---|---:|
| p016 | product_management | Product Manager; Associate Product Manager; 14 skills; 6.0y; mid; Bengaluru, India | IN, remote_ok=True, mid/senior | Product Manager - AI @ Getwingapp; India; IN; remote; mid | bm25 122, dense 31 (title cos 0.9062), stage-2 rank 17; stage-2 score 67.28 vs rank-10 70.19; target comps title 0.97 loc 0.90 fresh 0.54 skills 0.25 | 14 |
| p032 | finance_accounting | Financial Controller; Senior Accountant; 10 skills; 6.0y; mid; Waukesha, WI, USA / Milwaukee, WI, USA / Wisconsin, USA | US, remote_ok=False, mid/senior | Financial Controller - Waukesha, WI @ Cobalt Service Partners; Waukesha, Wisconsin, United States; US; onsite; mid | bm25 1, dense 176 (title cos 0.8567), stage-2 rank 37; stage-2 score 71.63 vs rank-10 75.46; target comps title 0.86 loc 1.00 fresh 0.45 skills 0.50 | 1 |
| p034 | finance_accounting | Junior FP&A Analyst; Corporate Finance Associate; 15 skills; 2.0y; junior; Bengaluru, India | IN, remote_ok=False, junior/mid | Associate, Financial Planning and Analysis (FP&A) - Mumbai @ Galaxy; India; IN; onsite; junior | bm25 None, dense 36 (title cos 0.7549), stage-2 rank 13; stage-2 score 57.99 vs rank-10 59.38; target comps title 0.47 loc 0.70 fresh 0.45 skills 0.50 | 9 |
| p036 | healthcare_nursing | Nurse Practitioner; Clinical Nurse Specialist; Registered Nurse; 12 skills; 6.2y; mid; Worcester, MA, USA / Framingham, MA, USA / Boston, MA, USA | US, remote_ok=False, mid/senior | Per Diem Nurse Practitioner @ Circadiahealth; Marlborough, MA; US; onsite; mid | bm25 31, dense 143 (title cos 0.8517), stage-2 rank 15; stage-2 score 61.31 vs rank-10 66.03; target comps title 0.85 loc 1.00 fresh 0.53 skills 0.00 | 1 |
| p048 | operations_supply_chain | Senior Procurement Manager; Supply Chain Specialist; 12 skills; 11.1y; senior; Emeryville, CA, USA / Oakland, CA, USA / California, USA | US, remote_ok=False, senior/lead | Senior Buyer / Global Supply Chain Manager @ Foundry Robotics; Emeryville, CA; US; onsite; senior | bm25 223, dense 166 (title cos 0.8386), stage-2 rank 12; stage-2 score 70.1 vs rank-10 70.81; target comps title 0.71 loc 1.00 fresh 0.94 skills 0.50 | 10 |
| p052 | customer_support | Senior Application Support Engineer; Application Support Specialist; 11 skills; 6.1y; senior; Los Angeles, CA, USA / California, USA | US, remote_ok=False, mid/senior | Technical Support Engineer @ Orbital; Los Angeles; US; hybrid; mid | bm25 None, dense 4006 (title cos 0.7992), stage-2 rank None; not retrieved (bm25 rank None, dense rank 4006; pools cut at 300/300); target comps title 0.62 loc 1.00 fresh 0.94 skills 0.25 | 25 |
| p056 | hr_recruiting | Senior Talent Acquisition Specialist; Talent Acquisition Specialist; 14 skills; 6.0y; senior; Boston, MA, USA / Massachusetts, USA | US, remote_ok=False, mid/senior | Business Recruiter, GTM @ Harvey; Boston; US; hybrid; mid | bm25 None, dense 18086 (title cos 0.6379), stage-2 rank None; not retrieved (bm25 rank None, dense rank 18086; pools cut at 300/300); target comps title 0.04 loc 1.00 fresh 0.50 skills 0.88 | None |
| p060 | hospitality_retail | Sales Associate; Retail Consultant; 12 skills; 2.0y; mid; New York, NY, USA / York City, NY, USA | US, remote_ok=False, junior/mid | Sales Associate, Jewelry @ Brilliant Earth; New York, NY - Flatiron; US; onsite; junior | bm25 3939, dense 233 (title cos 0.852), stage-2 rank 197; stage-2 score 60.53 vs rank-10 72.12; target comps title 0.85 loc 0.70 fresh 0.47 skills 0.25 | 23 |
| p064 | manufacturing_engineering | Quality Assurance Engineer; Junior QA Specialist; 10 skills; 2.0y; mid; Tysons, VA, USA / Arlington, VA, USA / Virginia, USA | US, remote_ok=False, junior/mid | Quality Engineer I @ Alarm.com; Tysons, Virginia; US; onsite; junior | bm25 None, dense 51 (title cos 0.8795), stage-2 rank 13; stage-2 score 60.84 vs rank-10 62.14; target comps title 0.80 loc 1.00 fresh 0.37 skills 0.25 | 3 |
| p068 | government_public_sector | Senior Software Engineer; Software Engineer; 14 skills; 10.4y; senior; San Francisco, CA, USA / California, USA | US, remote_ok=False, senior/lead | Member of Technical Staff (AI Policy and Strategic Initiatives) @ Perplexity; San Francisco; US; onsite; lead | bm25 2309, dense 17876 (title cos 0.6551), stage-2 rank None; not retrieved (bm25 rank 2309, dense rank 17876; pools cut at 300/300); target comps title 0.08 loc 1.00 fresh 0.75 skills 0.75 | None |

"before" columns come from the committed feed on the live index at diagnosis time. No target was removed by a hard
filter. Three were never retrieved (p052, p056, p068), one was retrieved but scored at rank 197 (p060), six were
retrieved and lost in Stage 2 by 0.7 to 5 points.

DEV also had the one top-20 constraint violation (p058): job 306205 "Recruitment Coordinator Intern" (seniority
intern, employment_type full_time) at rank 14 for a junior/mid persona (on the current index, also job 212269 at
rank 15). The retrieval filter allowed it because "intern" is the band next to "junior".

## Root causes (counts over the 10 DEV misses; one miss can have several)

| # | root cause | DEV misses | evidence |
|---|---|---:|---|
| A | **Location too coarse and too light.** Same city 1.0 vs anywhere else in the country 0.7, weight 0.10: a job 3,000 km away lost only 3 points to the one in the persona's own city. No state tier, no city aliases ("New York City" in jobs vs "New York" in resumes never matched). All 8 US/onsite personas had remote_ok=false and lived in the target's city. | 8 (p032, p036, p048, p052, p056, p060, p064, p068) | decisive margin for p048 (0.7 pts), p064 (1.3), p036 (4.7), p032 (3.8) |
| B | **Freshness too strong.** Weight 0.10 with a 14-day half-life: a 14-day-old posting lost 5 points to a new one, more than the whole location component. | 5 (p016, p032, p034, p036, p064) | target freshness 0.37-0.54 vs 0.7-0.99 above it |
| C | **No per-company diversity / duplicate postings.** The same company's same job in several cities took several slots. | 5 (p016 Jobgether x3, p034 Bottomline x2 + Control Risks x2, p036 three companies x2, p060 EquipmentShare x5, p064 Strive x2) | top-10 lists above |
| D | **Query construction dropped the role noun.** Seniority words were removed everywhere, so "Sales Associate" became `title : "sales"` (15,842 BM25 hits; target at BM25 rank 3,939). | 1 (p060) | fts_query in the table |
| E | **Older resume titles weighed the same as the current one.** "Senior Accountant" (the persona's previous role) jobs scored title 1.0 and beat the "Financial Controller" target. | 1 (p032) | top 10 all "Senior Accountant" |
| F | **Title-family gap.** The target title shares no family with the parsed titles (Talent Acquisition Specialist vs "Business Recruiter, GTM", title cosine 0.64; Software Engineer vs "Member of Technical Staff (AI Policy ...)", 0.66). Only the skills match (7/8 and 6/8), and neither target has a body vector yet. Not fixed: it needs skills- or body-led retrieval and a title component that trusts them. | 2 (p056, p068) | dense rank 17,876-18,086 |
| G | **Near-equivalent competitors.** Title wording one step away (Technical vs Application Support Engineer) with many close alternatives. | 2 (p052, p016) | still within 2-3 points of rank 10 |

Not causes: the hard filters (0 targets filtered), RRF k / pool size for the 7 retrieved targets (all were already
candidates), skills normalization (matched-skill counts were similar for target and competitors).

## Fixes (generic; none reads pids, companies or titles of the set)

1. Location (A): `score.place_prefs()` parses "City, ST, Country" strings into cities + states/provinces (US, CA,
   AU code tables; England/Scotland/...); `norm_city()` aliases ("new york city"/"nyc" -> "new york", "bangalore" ->
   "bengaluru", ...). Tiers: city 1.0 (also matched inside multi-city location strings), remote and allowed 0.9
   (0.5 when remote_ok is false), same state 0.75, same country 0.5 when the user named places (0.8 when only
   countries are known), elsewhere 0.2. Weight 0.10 -> 0.15. Plus a **local retrieval channel**: dense top 100
   among allowed jobs in the user's own cities, fused into RRF (p052's LA target now enters through it at local rank 55).
2. Freshness (B): weight 0.10 -> 0.07, half-life 14 -> 21 days (salary and competition 0.05 -> 0.04 each).
3. Diversity (C): `feed.diversify()` collapses same-company + same-title postings (title minus "(...)" codes and the
   job's own location words) into the best-scoring entry with `evidence.also_ids` / `also_locations`, then allows
   at most 2 entries per company in any 10 consecutive results. `eval.py` counts a target found in `also_ids` as
   a hit (same posting) and a hard negative there as a leak.
4. Role noun (D): `score.title_words()` keeps a trailing "Associate"/"Lead" of the main title part ("Sales
   Associate, Jewelry" -> sales, associate, jewelry; "Associate Product Manager" -> product, manager), used by
   both the BM25 query and the title-token overlap.
5. Title recency (E): resume titles weigh 1.0, 0.9, 0.85, ... (titles the user typed as preferences all 1.0); the
   title component is computed per target title with per-target cosines (`VectorIndex.title_sims_for`).
6. Intern rule (p058): `retrieve.violations()` and the snapshot mask exclude seniority=intern or
   employment_type=internship unless the prefs include the intern level or the internship job type (agrees with
   `constraints.py`). The row-wise re-check also applies dealbreakers as whole words in the description, as
   `constraints.py` does.

## After (same index, same day)

| | DEV R@10 | DEV MRR | HELD R@10 | HELD MRR |
|---|---:|---:|---:|---:|
| committed feed, re-run on the current index | 0.7143 | 0.5491 | 0.8571 | 0.6778 |
| fixed feed | 0.8571 | 0.6257 | 0.8857 | 0.7066 |

DEV misses left: p016 (14), p052 (25), p060 (23), p056 and p068 (not retrieved, cause F). No DEV or HELD-OUT pair
that was a hit before became a miss. Five hits moved down one to three places (p010 3 -> 6, p047, p054, p059,
p061 by one).

No labels were changed.

## S2 second pass (2026-10-30, DEV only; after bf051a9)

Start (DEV, live index, `eval.py --split dev`): R@10 0.9429, MRR 0.7750, 0 violations. Misses: p052 (rank 20),
p068 (not retrieved). `diagnose.py --split dev --results .cache/s2b/dev_base.json`.

| pid | where lost | class | finding |
|---|---|---|---|
| p052 | Stage 2: 64.12 vs rank-10 67.74 (with body sim) | G, near-equivalent titles | Persona "Senior Application Support Engineer". The title query keeps "senior", and with bge-small the shared level word dominates short-title cosines: "Senior Full Stack Engineer" 0.836, "Senior IT Systems Engineer" 0.856, "Senior QA Engineer" 0.817, "Senior DevOps Engineer" 0.830, but the target "Technical Support Engineer" only 0.799. Without the level ("application support engineer") these are 0.707 / 0.718 / 0.696 / 0.710 and the target 0.856. The level was counted twice: in the title cosine and in the seniority component. |
| p068 | not retrieved (BM25 2834, dense 39955); Stage-2 score if retrieved 75.1 vs rank-10 80.4 | F, title-family gap | Resume titles "Senior Software Engineer"/"Software Engineer", target "Member of Technical Staff (AI Policy ...)", title component 0.43 vs 1.0 for ten literal Senior/Staff Software Engineer jobs that also match 6-8 skills. Retrieval alone cannot fix it: even when retrieved it needs +5.3 points, i.e. the title component would have to trust skills over the literal title, which buries the exact-title hits of every other persona. Left unfixed. |

Change (generic, `feed._title_sims` / `feed.role_title`): Stage 2's per-target title cosines compare the job title
with the target title WITHOUT seniority words (leading senior/sr/junior/jr, trailing level I-IV/1-3; "Lead",
"Principal", "Staff", "Associate" are kept because they can name the role). The same principle the BM25 query
already follows (score.title_words). Retrieval is unchanged (title_query_texts still embeds the full titles), the max
cosine shown as evidence is unchanged, exact titles still get 1.0 via the main-title rule.

Rejected: scoring remote jobs below 0.5 when "Remote jobs are fine" is unchecked (5 of p052's top 10 were remote):
it would contradict the existing location_fit unit test (0.5), and by the component arithmetic (not run) it would
move p052 only to about rank 18.

| | DEV R@10 | DEV MRR | HELD R@10 | HELD MRR | violations |
|---|---:|---:|---:|---:|---:|
| HEAD (bf051a9) | 0.9429 | 0.7750 | 0.8857 | 0.7619 | 0 |
| role-only title cosines | 0.9714 | 0.7764 | 0.8857 | 0.7619 | 0 |

DEV per-pair: p052 20 -> 10; every other DEV pair has the same rank (0 regressions). HELD-OUT was run once after
freezing: 31/35 as before (misses p037 rank 12; p043, p045, p047 not retrieved; not inspected). Scoring-stage latency
(latency.py, 50 runs, HEAD archive vs working tree, same hour): score p50 167 -> 166 ms, p95 296 -> 294 ms.

## S2 third pass: candidate recall (2026-10-30, DEV only; after 9d86088)

Start (DEV, live index): R@10 0.9714 (34/35), MRR 0.7764, 0 violations. The only DEV miss, p068, is not retrieved
(cause F above; even when retrieved it needs +5 points in Stage 2). DEV has no other "not retrieved" miss, so the
retrieval work was measured per channel: for every DEV target, its rank in each uncapped channel and whether each
capped channel (BM25 300, dense 300, local 100, local body 50) returns it (scratch probe over `retrieve()`).

| finding (DEV) | evidence |
|---|---|
| **Dense ranking was biased against jobs WITH a description vector.** The channel ranked by 0.7*title + 0.3*body, title alone without a body vector. A resume-to-description cosine runs ~0.70-0.80 while close titles score 0.85-1.0, so a job with a body vector of the same title always ranked below one without. | share of jobs with a body vector: 22-36% of the allowed jobs, but 0% of the dense top 300 for p036, p060, p068 (hundreds of exact-title jobs without a body vector fill it) and 2% for p052 (37% when ranked by title alone). The known-item targets come from ATS boards, which mostly have body vectors. |
| **BM25 was starved for reworded titles.** The strict query needs every word of one target title within a NEAR window; 20 of 35 DEV personas got fewer than 300 allowed BM25 hits (p042: 0, p034/p040: 20, p030: 56). | p030 "Lead Client Account Manager" vs resume "Lead Account Director"/"Senior Client Partner"; p034 "Associate, Financial Planning and Analysis (FP&A)" vs "Junior FP&A Analyst"/"Corporate Finance Associate"; p040 "ELA Associate Instructor" vs "Secondary ELA Instructor"; p042 "Mathematics Teacher" vs "Secondary Mathematics Teacher": none in BM25. |

Changes (generic, `joblens/match/retrieve.py`):
1. `dense_rank_scores` (DENSE_MODE "centered"): the dense and local dense channels rank by title cosine +
   (0.3/0.7) x (body cosine - the mean body cosine of the top 300 allowed jobs by title that have a body vector);
   no body vector = title alone. Same order as before within each group, but the groups now compare fairly.
2. Relaxed BM25 fill (`fts_relaxed_query`, BM25_RELAX): when the strict query returns fewer than 300 allowed jobs,
   `title : ("a" AND "b") OR ...` over every pair of the target titles' words (seniority words dropped, at most 8
   words) fills the BM25 list after the strict hits.

DEV target coverage per channel (35 targets): dense top 300 25 -> 28, BM25 top 300 25 -> 29, targets found by >= 2
channels 28 -> 31, in the candidate pool 34 -> 34 (p068 still missing); mean pool 498 -> 522. Dense ranks of DEV
targets moved e.g. p002 222 -> 104, p016 132 -> 55, p030 160 -> 65, p034 121 -> 44, p036 2595 -> 1254, p046 226
-> 85, p048 407 -> 142; local ranks p052 79 -> 62, p060 116 -> 63.

Tried and rejected on DEV:
- global body channel (BODY_K 20/50/100): p052 10 -> 11/12, p060 2 -> 3 (description look-alikes; as before).
- role-title queries (feed.role_title) added to dense retrieval: helped p012/p034/p052, but moved most other DEV
  targets down (p046 dense 85 -> 540, p070 7 -> 35, p038 22 -> 81); net channel recall 28 -> 27.
- larger pools alone (dense 500/1000, local 200/300, local body 100/150, BM25 600): no DEV rank change at 500/200,
  p036 1 -> 2 and p052 10 -> 16 at 1000/300; only latency.
- ranking the dense channel by title alone: lost p030 (it needs its description to be retrieved).

End-to-end, every variant that adds candidates moved p052 down: it sits at rank 10 (66.81, rank 9 at 67.74) with
skills 0.26, so any newly retrieved job scoring above it pushes it out, and those jobs are relevant (IT Support Specialist, IT Support Analyst -
Application Operations). With the frozen change: p052 10 -> 12 and p036 1 -> 2 (a same-company "Nurse Practitioner"
posting, now retrieved, scores 0.3 points above the target); no other DEV pair moved.

| | DEV R@10 | DEV MRR | HELD R@10 | HELD MRR | violations (top 20) | neg leaks |
|---|---:|---:|---:|---:|---:|---:|
| HEAD 9d86088 (same hour) | 0.9714 (34/35) | 0.7764 | 0.8857 (31/35) | 0.7571 | 0 | 0 |
| centered dense + relaxed BM25 | 0.9429 (33/35) | 0.7617 | 0.9143 (32/35) | 0.7629 | 0 | 0 |

HELD-OUT was run once after freezing (HEAD from a `git archive` copy, same index, same hour); one held pair moved
(a not-retrieved target now at rank 5) and none got worse. HELD misses were not inspected.

The job page now scores with `feed._title_sims` (role-title cosines per target, as the feed has since run 10), so a
job's detail score equals its feed card score; `tests/test_job_detail.py::
test_score_matches_the_feed_with_seniority_words_in_target_titles` failed before (80.16 vs 72.73) and passes now.
