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

Caveats: the vetoes apply to new merges. Jobs merged before this change stay merged until their badges are re-created; a
re-split pass over existing multi-badge jobs is not built. The 18% estimate comes from 25 jobs per stratum, so its
uncertainty is wide (roughly ±8 pp).

Since this change, `job_sources.raw_json` keeps a `_badge` snapshot (each source's own title, place, date and first 200
characters of text), so the next spot-check can run offline without re-fetching.
