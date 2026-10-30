# Dedupe eval

Measures how well `joblens.ingest.dedupe.is_duplicate` decides that two postings are the same job opening, against
hand-labelled pairs sampled from the live index. P2 acceptance: precision >= 0.95 on a labelled set of 100 pairs.

Files:
- `build_pairs.py`: samples candidate pairs from `data/joblens.db` (read-only) plus `data/dev-*.db` when present,
  writes `pairs.jsonl`. The set is frozen: re-running keeps existing pairs and only tops up categories (`--fresh`
  resamples). `--fetch` pulls the individual postings of fingerprint-merged Greenhouse pairs from the public board
  API (the index keeps one description per merged job), cached in `.cache/dedupe/`.
- `labels.jsonl`: the human labels (`pair_id`, `is_dup`, one-line `rationale`), merged into the pairs files.
- `pairs.jsonl`: the 100 labelled pairs (rules were developed against it). `holdout.jsonl`: 40 more pairs drawn with
  another seed (`--seed 7 --scale 0.4 --exclude pairs.jsonl`), labelled before `is_duplicate` was run on them.
- `eval.py`: re-normalizes each record with the current code (location parser, workplace heuristic), compares
  descriptions through the stored MinHash signatures (offline), and writes `RESULTS.md` for `is_duplicate` and for
  the store's current fingerprint rule.

Each record keeps: source, external id, title, company, raw location, workplace, URL, canonical URL, the first 300
characters of the description, its length, and a 128-slot one-permutation MinHash signature of the full description
(5-word shingles).

## What counts as a duplicate (labelling rule)

A pair is a duplicate when a job seeker would be looking at the same opening twice:

1. Same company and the same role. Titles may differ in word order, gender tags (`(m/w/d)`), req ids, workplace
   words, a trailing location, or abbreviations (`Sr.`). Seniority or level must match: `Senior X` vs `X` and
   `Engineer I` vs `Engineer II` are different jobs.
2. Same place. Different cities are different openings even when the text is identical (per-city reqs, e.g. the same
   role in Munich and Berlin, or a gym chain hiring per club). Different countries are different openings, including
   remote roles posted per country ("Remote - Ireland" vs "Remote - UK"). Different sites in one city on the same
   board are different openings ("Mesa, AZ: Alma School" vs "Mesa, AZ: N Lindsay Rd", "Dallas, TX" vs
   "Dallas, TX (NE)").
3. Compatible vaguer locations match: one side gives only the country, says just "Remote", lists several countries
   that include the other's, or has no location at all (aggregators such as Arbeitnow often drop it). A location-less
   copy with near-identical text is a duplicate of the same-titled posting even if the company runs that role in
   several cities; we can't tell which city's req it was syndicated from, and merging it loses nothing.
4. The text must not contradict: the same title and place with materially different descriptions (other product,
   other team, other pay band, a different community) is two openings. A repost of the same opening with refreshed
   boilerplate (pay section added, stats updated) is a duplicate.
5. Two listings of the identical posting (same title, location string and text, different ids on one board) are
   duplicates; we dedupe listings, not headcount.

## How pairs are sampled (per 100)

| Kind | Count | What |
|---|---|---|
| `A_cross_source` | 24 | same company (normalized) in Greenhouse and in Arbeitnow/Jobicy/RemoteOK/Himalayas/Ashby/Lever, title token Jaccard >= 0.6, at most 2 per company, exact titles first |
| `A_fingerprint_merged` | 10 | two Greenhouse postings the store already merged by fingerprint (same company/title/city, or both remote) |
| `A_similar_title` | 6 | same company, title Jaccard in [0.6, 1) |
| `B_same_title_other_location` | 30 | same company and title, different raw location |
| `C_near_duplicate_text` | 30 | MinHash-LSH candidates with estimated description Jaccard >= 0.8, one per company |

## How `is_duplicate` decides

In order: same source id; same canonical URL; same numeric ATS job id on two boards of one source; then company
(normalized) must match, seniority markers must match, the location relation must not be `different` (country,
city, multi-country lists only for remote listings, same-board site qualifier), locations named in both titles must agree; then same title
(token set) with text Jaccard >= 0.5 or containment >= 0.8 when the place is the same, Jaccard >= 0.9 when it is only
compatible; or title similarity >= 0.8 with text Jaccard >= 0.9.

Known limits: a repost whose boilerplate changed a lot falls under the 0.5 text threshold (1 FN); a truncated
location-less copy right at J ~ 0.9 is missed (1 FN). Thresholds were not tuned on the holdout.
