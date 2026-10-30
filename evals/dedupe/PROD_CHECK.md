# Production dedupe spot-check

`evals/dedupe/eval.py` measures `is_duplicate` on 140 hand-labelled candidate pairs. This check looks at the other side:
jobs the live store actually merged. `prod_check.py` drew 50 jobs with at least two source badges from
`data/joblens.db` (read-only, 2026-10-29 ~18:50 UTC, while the first ingest runs were still filling it), re-fetched every
badge's own posting from its source (board API, SmartRecruiters posting API, Workday cxs detail, or the feed's page
title), and printed them side by side. The sample is frozen in `prod_sample.jsonl` (re-running the script re-uses its job
ids). Labels follow the rule in `README.md`.

```
.venv/bin/python evals/dedupe/prod_check.py          # re-uses prod_sample.jsonl; --resample for a new draw
.venv/bin/python evals/dedupe/eval.py                # labelled-pair eval (unchanged: P=1.000 on the 100 pairs)
```

At sampling time the index had 4,974 merged jobs: 570 cross-source and 4,404 same-source (two or more postings on one
board folded into one job). The sample is stratified 25 + 25.

## Result: 6 false merges in 50 (job-level precision 0.88)

| Stratum | Jobs | False merges | Notes |
|---|---|---|---|
| Cross-source | 25 | 1 (#17) | Every cross-source badge pair was the same opening. #17 is false because of its *same-board* part |
| Same-source | 25 | 5 (#30, #34, #43, #45, #49) | Same title and place on one board, but another site, region, team or requisition |
| **All** | **50** | **6** | Weighted by stratum size, about 18% of merged jobs (~900 of 4,974), which is ~1% of open jobs |

A stricter reading of labelling rule 2 ("different cities are different openings even when the text is identical") would
add 10 more: #28, #29, #31, #32, #37, #40, #41, #42, #44 and #50 are one fully remote role (identical text, "Remote" or
"Work From Home" in the title) that one agency (9×) or consultancy (1×) posted under many city names. We count them as
correct merges because a seeker would see the same remote opening repeatedly, but under the strict reading the
precision is 34/50 = 0.68.

So the labelled-pair precision (1.00) does not carry over to production: the labelled set has few same-board pairs with
the same title *and* the same place, which is where all the false merges are.

## False merges

| # | Job | Badges | Why it is two (or more) openings |
|---|---|---|---|
| 17 | Machine Learning Engineer @ Faculty, London | arbeitnow + ashby×6 | The 6 Ashby postings are 6 business units (Defence, National Security, Energy, Financial Services, Life Sciences, Public Services); shared boilerplate gives text J 0.69–0.76 ≥ 0.5 |
| 30 | Part-Time Brand Representative @ CASETiFY, Osaka | greenhouse×2 | Different stores: 梅田 (Umeda) vs 心斎橋 (Shinsaibashi). `normalize_title` folds to ASCII, so the store names vanish |
| 34 | Patient Services Representative (Cantonese) @ Asian Health Services, Oakland | lever×2 | Different clinics (Rolland & Kathryn Lowe vs Chenming & Margaret Hu Medical Center); text J 0.80 |
| 43 | Customer Delivery Driver @ Carvana | greenhouse×2 | Norfolk, **MA** vs Norfolk, **VA**: the location check compares city and country, not region |
| 45 | Data Scientist @ Accenture Federal Services, Chantilly VA | greenhouse×3 | Three requisitions with different duties (text J 0.60–0.64) |
| 49 | Principal Engineer, Digital Regulatory Assurance @ AbbVie, North Chicago | smartrecruiters×2 | Different requisitions (R00143375 vs R00151258); the SmartRecruiters list API has no text, so title + place decided |

## All 50

Correct merges: #1–#16, #18–#25 (cross-source: Arbeitnow/Jobicy/Himalayas copies of Greenhouse/Ashby/Lever/Recruitee/
SmartRecruiters postings; same title, compatible place; Himalayas pages answer 403, so those 8 badges were checked by the
title in their slug plus the merged row's location), #26 (Circadia, repost with refreshed text, J 0.70), #27 (Anduril,
same requisition 7616), #33 (Capco, near-identical text, J 0.87), #35/#39 (Meridial, same requisition, "India"/"World Wide
- Remote" vs a country), #36 (Crusoe, J 0.98), #38/#46 (ARCO, Affirm: identical text under two requisitions = rule 5),
#47 (AbbVie, same requisition R00151590), #48 (AppDirect, same requisition) and the 10 remote multi-city listings above.

## Fix: store-level merge vetoes (joblens/ingest/store.py `merge_veto`)

`is_duplicate` and its thresholds are unchanged. The store now refuses a fuzzy merge (not same id / canonical URL / ATS id)
when:
1. both sides have the same country but a different region;
2. the titles differ in non-Latin words (store and site names in CJK, Cyrillic, ...);
3. both postings are on the same board: they merge only as identical listings (text Jaccard ≥ `DESC_NEAR_DUP` = 0.9,
   the existing constant) or when their requisition ids match; without text (SmartRecruiters, Workday) different
   requisition ids keep them apart. Greenhouse requisition ids are now kept in the badge extras.

Re-run on this sample (the `store_veto` column of `prod_sample.jsonl`): all 6 false merges are vetoed and no
cross-source merge is touched. The cost is recall: #26 and #33 (true reposts with edited text, J 0.70 and 0.87) and the 10
remote multi-city listings (different regions) would be split again. On the 140 labelled pairs, the vetoes keep
precision at 1.000 and cut one true duplicate (holdout, Austin TX lab operator, J 0.88): recall 0.931 → 0.897.

Caveats: the vetoes apply to new merges. Jobs merged before this change stay merged until their badges are re-created
(see "After re-split (run 4)" below for the pass that fixes this). The 18% estimate comes from 25 jobs per stratum, so
its uncertainty is wide (roughly ±8 pp).

Since this change, `job_sources.raw_json` keeps a `_badge` snapshot (each source's own title, place, date and first 200
characters of text), so the next spot-check can run offline without re-fetching.

## After re-split (run 4)

`joblens resplit` (`joblens/ingest/resplit.py`) re-judges every public job that has two or more badges against the
current store rules (`is_duplicate`, then the vetoes above). It moves badges that would no longer merge into new jobs
rows, and the first-inserted badge keeps the job id. Most badges had no `_badge` snapshot: the ATS run that wrote them
started before snapshots existed, and Greenhouse, Workable and Recruitee badges had `raw_json` NULL. So each needed
board was re-fetched once and re-normalized through its connector into `.cache/resplit/`, giving every badge its own
title, place, requisition id and full text. A badge only moves on positive evidence. A "no" that missing text could
have turned into a "yes" leaves the merge as it is.

Live DB, 2026-10-29 (the workday ingest unit was running during the real run):

| Step | Command | Result |
|---|---|---|
| dry run, stored data only | `joblens resplit --dry-run` | 10,720 jobs checked; 701 would split, 1,122 badges into 1,096 new jobs. Only requisition ids were usable (views: 26,788 inherited, 1,952 snapshot): SmartRecruiters 898, Workday 222, The Muse 2 |
| re-fetch | `refetch_boards` (= `resplit --refetch`) | 1,893 boards (Greenhouse 1,117, Ashby 476, Workable 181, Lever 111, Recruitee 8), 23,864 postings, 0 errors, 0 blocks (429/999), 1,558 s at ≥ 1 s per host |
| dry run with re-fetched views | `joblens resplit --dry-run` | 10,720 checked; 4,550 would split; 8,631 badges into 8,002 new jobs (views: 23,864 re-fetched, 1,952 snapshot, 2,924 inherited) |
| **real run** (21:23 UTC) | `joblens resplit --audit logs/resplit-run.jsonl` | the same 4,550 jobs split, 8,631 badges moved, 8,002 new jobs, 0 skipped for concurrent changes, 100 s |
| re-run | `joblens resplit --dry-run` | 6,937 multi-badge jobs checked, 0 splits (idempotent) |

Jobs went from 299,263 to 307,265 and FTS rows (`jobs_fts_docsize`) to 307,265. No public job was left without a badge.

Why the 8,002 new jobs split off:

| Reason | New jobs | What it is |
|---|---|---|
| different region | 4,906 | Mostly one role posted once per state, city or region. Aogarciaagency (1,782) and Bluelightconsulting (587) post one remote role under many city names (the #28–#50 pattern). Allarahealth (216) and Talkiatry (136) post remote telehealth roles once per US state, and Veeva (162) posts Account Partner roles once per region |
| same board, text not identical | 1,554 | Same title and place, but a different team or requisition (text J < 0.9), as in #17 and #45 |
| different requisition id on one board | 1,107 | No text (SmartRecruiters, Workday) and different requisitions, as in #49 |
| different non-Latin title words | 323 | Store and site names, as in #30 |
| different location | 93 | Workable postings whose city no longer matches (92) |
| same title but text differs / different title | 17 / 2 | |

**Prod check after** (`.venv/bin/python evals/dedupe/prod_check.py`, same 50 job ids):

| | Before | After |
|---|---|---|
| False merges (rule in README.md) | 6 / 50 | **0 / 50** |
| False merges, strict reading of rule 2 (remote role under many city names counts as many openings) | 16 / 50 | 0 / 50 |
| True duplicates split apart (lenient reading) | 0 | 12: #26 and #33 (reposts with edited text, J 0.70 / 0.87) and the 10 remote multi-city listings |

- All six false merges are fixed: #30, #34, #43, #45 and #49 now hold one badge each. #17 went from 7 badges to 2: the
  five other Faculty units each became their own job (J 0.69–0.76). The job keeps its Arbeitnow copy plus one Ashby
  posting, judged the same title and place with no text to compare. Which unit the Arbeitnow copy came from can't be
  told from its snapshot.
- The 24 cross-source jobs other than #17 are unchanged (2 badges each). The rule-5 pairs #38 and #46 (identical text
  under two requisitions) stay merged, and so do #27, #35, #36, #39, #47 and #48.
- The cost is the recall loss the vetoes already accepted: #26 and #33, plus the remote multi-city listings, which are
  now one job per city.

Labelled pairs, unchanged (`.venv/bin/python evals/dedupe/eval.py` measures `is_duplicate` without the store vetoes):
pairs P=1.000 R=0.941, holdout P=1.000 R=0.917, combined P=1.000 R=0.931 (F1 0.964).

## Hard blockers for requisition ids and countries (scorecard S4, 2026-10-30)

`make scorecard ROWS=S4` (seed 20261030) found 3 false merges in a fresh 50-job sample (target <= 1):
job 15944 (Arbeitnow 'London, UK' folded into an on-site Ashby 'NYC, US or London, UK' listing: GB vs US),
job 266326 (two Greenhouse Squishable postings, New York vs Remote, near-identical text, requisitions 1499 vs 1500)
and job 98632 (two Charlie Health therapist postings, Missouri vs Illinois, requisitions 569 vs 21). The old
store vetoes only compared requisition ids on one board when there was no text, and `location_relation` treated
any multi-country list that named the other side's country as compatible.

New rules (store merge at ingest and `joblens resplit`):
- Different requisition ids (connector extras `requisition_id` / `req_id` / `ref_number`, any source, against every
  badge of the candidate job) block a merge, even with near-identical text. The one exception is labelling rule 5:
  the identical listing (same board, title, location string and full text) under another requisition stays one job.
  A badge without a requisition id behaves as before.
- Different countries block a merge unless one side is remote and the other side's multi-country list names its
  country (Jobicy/Himalayas "Germany, Ireland, Spain, Sweden, UK" vs "Sweden (Remote)"). An on-site multi-office
  listing is no longer compatible with a copy for one of its offices: the merged row would show one office only.

| Step | Command | Result |
|---|---|---|
| dry run | `joblens resplit --dry-run` | 24,588 multi-badge jobs checked; 1,634 would split, 2,550 badges into 2,203 new jobs (different requisition id 1,524, different region 332, different location 315, non-Latin words 30, other 2) |
| real run (18:02 UTC, no ingest unit active) | `joblens resplit --audit logs/resplit-s4-run.jsonl` | the same 1,634 jobs split, 2,550 badges moved, 2,203 new jobs, 0 skipped, 59 s |
| re-run | `joblens resplit --dry-run` | 23,253 checked, 0 splits |

Views came from the existing `.cache/resplit/` board cache (13,949 re-fetched), `_badge` snapshots (41,034) and
inherited rows (377); no new refetch was needed because requisition ids come from the connector extras and countries
from the snapshots. A hard requisition blocker without the rule-5 exception would have split 2,293 jobs (2,892
requisition splits instead of 1,524); 1,284 of the conflicting badge pairs it found were identical listings (same
title, location string and text) posted under several requisitions.

After: frozen 50-job sample (`prod_check.py --offline`) has 0 store vetoes and 0 positive "no" verdicts (5 "vague
location, no text" answers, offline only, unchanged); labelled pairs unchanged (combined P=1.000 R=0.931);
`make scorecard ROWS=S4` 1 false merge in 50 (PASS). The remaining one (job 55781) is a remote Himalayas listing
for twelve APAC countries and the Recruitee posting it syndicates (same title and text, 'Remote job' geocoded to
China): a duplicate under labelling rule 3, which the snapshot rule counts because the primary country differs.
