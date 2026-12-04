# Slim catalog: retrieval drift (2026-12-03)

Question: if stage 1 runs on what the slim Supabase catalog can do, how far do the feed's top 10 move?

Slim stage 1, simulated in `evals/match/compare_slim.py` on a local SQLite sample:
- dense candidates chosen by sign-bit (Hamming-equivalent) title vectors only, with no description tilt or
  description channel in the scan;
- keyword search on the title column only (the skills clause no longer matches descriptions).

Stage 2 is unchanged: candidates keep their exact title and description cosines (the slim design fetches their
float vectors by id from a point-lookup store).

Sample: fresh ingest of the keyless feeds plus 8 minutes of ATS boards on 2026-12-03 (88,918 open jobs,
51,544 visible, 10 sources, 161 countries), embedded with bge-small-en-v1.5. Queries: the 70 synthetic, fictional
eval resumes in `known_items.jsonl` with their stated preferences. LLM off.

| Measure | Result |
|---|---|
| Top-10 overlap with the full feed, mean | 0.933 |
| Top-10 overlap, median | 1.0 |
| Top-10 overlap, 10th percentile | 0.8 |
| Full top 1 kept in slim top 10 | 1.0 (70/70) |
| Full top 3 kept in slim top 10 | 0.981 |
| Worst queries | p041 0.5, p042 0.7, p070 0.7 |

Caveats:
- Relative drift, not recall: the October known-item targets are not in a fresh catalog. Absolute Recall@10 and MRR
  need new known items (`build_known_items.py select` + `resumes`, which needs a free LLM key).
- The sample is about a tenth of production. Binary candidate selection gets harder as the index grows, so re-run
  at production scale before cutover.
- Postgres `ts_rank` is not FTS5 `bm25()`; the keyword channel's ranking change is not simulated.

## Measured on the real catalog path (2026-12-03)

`evals/match/compare_catalog.py` ran the production catalog code (Supabase Postgres in Tokyo plus Turso), not this
simulation, on the same kind of sample: 54,430 visible jobs and the 70 fictional eval profiles.

| Metric | Simulated (above) | Real catalog |
|---|---|---|
| overlap@10, mean | 0.933 | 0.923 |
| overlap@10, median | - | 1.0 |
| SQLite top 1 in catalog top 10 | - | 98.6% |
| SQLite top 3 in catalog top 10 | - | 96.7% |

Latency from the office PC (India) to Tokyo, warm: SQLite path p50 275 ms, catalog path p50 1,257 ms and p95 1,669 ms.
On Vercel (hnd1) the Postgres stages take about 100 ms, and most of the remaining time is Turso in Mumbai (see DR-032).
