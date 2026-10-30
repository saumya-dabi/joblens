# Feed latency: P4 stages 1+2 on the live index

Generated 2026-10-30 19:48 UTC by `evals/match/latency.py` (10 fictional personas x 5 runs, read-only live DB, aarch64, 4 cores shared with ingest timers and the body-embedding backfill).

Index: 712,877 jobs with a title vector (449,012 unique titles), 167,751 with a body vector; 359086 jobs allowed for the warm-up persona.

| metric | ms |
|---|---:|
| **p50, all 50 runs** | **1165** |
| **p95, all 50 runs** | **1474** |
| max | 1772 |
| p50 / p95, first run per persona (includes query embedding) | 1296 / 1639 |
| cold first call in a fresh process (model + index + metadata snapshot load) | 8230 |

Target: p95 < 2000 ms. **PASS**. Peak RSS of the eval process: 1657 MB.

Per stage (all runs): embed p50 0 / p95 49, filter p50 28 / p95 110, bm25_strict p50 681 / p95 905, bm25 p50 697 / p95 921, dense p50 547 / p95 907, dense_wait p50 86 / p95 196, fetch p50 177 / p95 185, score p50 188 / p95 345, total p50 1161 / p95 1470, bm25_relaxed_wait p50 0 / p95 0 (ms).

| persona | p50 ms | p95 ms | first run ms |
|---|---:|---:|---:|
| backend_engineer_us | 1260 | 1332 | 1335 |
| registered_nurse_us | 699 | 738 | 744 |
| accountant_gb | 1256 | 1378 | 1385 |
| ux_designer_de | 1286 | 1394 | 1390 |
| sales_ae_remote | 1359 | 1477 | 1476 |
| data_scientist_in | 972 | 1053 | 935 |
| mechanical_engineer_ca | 1208 | 1251 | 1257 |
| teacher_au | 565 | 635 | 647 |
| marketing_manager_us | 1436 | 1712 | 1772 |
| logistics_supervisor_us | 859 | 968 | 874 |

## Sample top 10: backend_engineer_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 90.7 | Senior Backend Engineer @ Jeeves | United States | titl 1.00 skil 0.91 seni 1.00 loca 0.90 fres 0.87 sala 0.50 comp 0.50 |
| 2 | 90.7 | Senior Backend Engineer, Licensing @ Horizon3 | US, Remote | titl 1.00 skil 0.88 seni 1.00 loca 0.90 fres 1.00 sala 0.50 comp 0.50 |
| 3 | 88.2 | Senior Software Engineer - REMOTE @ TENEX.AI | Remote, USA | titl 1.00 skil 0.86 seni 1.00 loca 0.90 fres 0.70 sala 0.50 comp 0.50 |
| 4 | 87.6 | Senior Software Engineer, Platform & Developer Experience @ Worth AI | Orlando, Florida, United States | titl 1.00 skil 0.91 seni 1.00 loca 0.90 fres 0.43 sala 0.50 comp 0.50 |
| 5 | 87.3 | Senior Backend Engineer @ Rain Technologies Inc. | NAMER - NYC | titl 1.00 skil 0.70 seni 1.00 loca 0.90 fres 0.91 sala 1.00 comp 0.50 |
| 6 | 87.3 | Senior Backend Engineer, Onboarding and Provisioning @ Horizon3 | US, Remote | titl 1.00 skil 0.75 seni 1.00 loca 0.90 fres 1.00 sala 0.50 comp 0.50 |
| 7 | 86.7 | Senior Software Engineer - Integrations @ Worth AI | Orlando, Florida, United States | titl 1.00 skil 0.87 seni 1.00 loca 0.90 fres 0.43 sala 0.50 comp 0.50 |
| 8 | 86.5 | Senior Software Engineer (Secret Clearance Eligible) @ Striveworks | Remote or Austin, Texas, United States | titl 1.00 skil 0.78 seni 1.00 loca 0.90 fres 0.77 sala 0.50 comp 0.50 |
| 9 | 86.4 | Senior Software Engineer - Orchestration @ Fivetran | USA - Austin (dbt) | titl 1.00 skil 0.78 seni 1.00 loca 1.00 fres 0.48 sala 0.50 comp 0.50 |
| 10 | 86.1 | Senior Backend Engineer @ Verkada | San Mateo, CA United States | titl 1.00 skil 1.00 seni 1.00 loca 0.50 fres 0.94 sala 0.50 comp 0.50 |

## Sample top 10: registered_nurse_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 76.6 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Londonderry, New Hampshire, United State | titl 1.00 skil 0.66 seni 1.00 loca 0.50 fres 0.88 sala 0.50 comp 0.50 |
| 2 | 75.0 | Full Time Registered Nurse @ Eye Care Partners Career Opportunities | Grand Rapids, MI | titl 1.00 skil 0.73 seni 0.80 loca 0.50 fres 0.91 sala 0.50 comp 0.50 |
| 3 | 74.7 | Registered Nurse, Pre-Op/Post-Op/PACU - PRN Schedule, No Weekends! @ Eye Care Partners Career Opportunities | Sun City West, AZ | titl 1.00 skil 0.63 seni 0.80 loca 0.75 fres 0.55 sala 0.50 comp 0.50 |
| 4 | 72.0 | Registered Nurse - Full Time @ Sollis Health | 170 E 77th St, New York, NY 10075 | titl 1.00 skil 0.54 seni 1.00 loca 0.50 fres 0.71 sala 0.50 comp 0.50 |
| 5 | 70.6 | Registered Nurse - Emergency @ Sollis Health | 555 Middlefield Rd, Palo Alto, CA 94301 | titl 1.00 skil 0.58 seni 1.00 loca 0.50 fres 0.36 sala 0.50 comp 0.50 |
| 6 | 69.1 | Urgent Care - Registered Nurse (RN) @ ConvenientMD | Keene, New Hampshire, United States | titl 0.70 skil 0.62 seni 1.00 loca 0.50 fres 0.93 sala 0.50 comp 0.50 |
| 7 | 68.6 | Registered Nurse @ Sono Bello | VA - Norfolk | titl 1.00 skil 0.49 seni 0.80 loca 0.50 fres 0.88 sala 0.50 comp 0.50 |
| 8 | 67.3 | Registered Nurse RN Cardiovascular ICU @ Banner Health Corporate | BUMC Phoenix (1111 E McDowell Rd) | titl 0.93 skil 0.14 seni 0.80 loca 1.00 fres 0.91 sala 0.50 comp 0.50 |
| 9 | 66.9 | Registered Nurse @ Caring Hand Home Health Solutions, Inc. | Modesto, California, United States | titl 1.00 skil 0.30 seni 1.00 loca 0.50 fres 0.88 sala 0.50 comp 0.50 |
| 10 | 65.9 | Registered Nurse @ Vynca | Los Angeles, CA | titl 1.00 skil 0.29 seni 1.00 loca 0.50 fres 0.72 sala 0.60 comp 0.50 |

## S5 pass: startup warm-up and concurrent retrieval channels (2026-10-30, after 45a84f9)

The tables above come from the code after this pass. HEAD numbers are from a `git archive 45a84f9` copy with `data/` and
`models/` symlinked, run back to back on the same live index. Every run used `nice -n 10`, and the box was shared
with ingest and other agents' tests (load average 2-3.5), so only compare numbers from the same hour.

### Feed latency (`evals/match/latency.py`, 10 personas x 5 runs)

| run (UTC) | HEAD p50 / p95 ms | new p50 / p95 ms | cold first call HEAD / new ms |
|---|---:|---:|---:|
| 19:16 / 19:17 | 1137 / 1305 | 1008 / 1304 | 9444 / 9513 (before the snapshot memo) |
| 19:47 / 19:48 | 1269 / 1580 | 1165 / 1474 | 9780 / 8230 |

Per stage, the `dense` row now reports the dense thread's own time, which grows under contention while it runs beside
BM25. `dense_wait` is what dense adds to the wall clock after BM25 finishes (p50 86 ms; it was the whole dense time
before). Interleaved in one process (`lat_ab`, 19:23, same personas x 3 plus the 35 DEV resumes x 1, query vectors
cached first): sequential p50/p95 1195/1528 (personas) and 1478/2791 (DEV). Dense in parallel only: 1072/1402 and
1374/2692. Dense plus relaxed BM25 in parallel: 1075/1470 and 1372/2345.

### BM25 relaxed-fill cost, without changing what BM25 returns

- **Speculative relaxed query (`BM25_RELAX_PARALLEL`).** The relaxed query runs on its own read-only connection in
  a thread, at the same time as the strict one (SQLite releases the GIL while it steps). If the strict query fills
  300 by itself, the relaxed one is stopped with `sqlite3_interrupt`. Otherwise its hits fill the list exactly as
  before. A failed or interrupted run falls back to the sequential query. Inside a transaction it is never used,
  because another connection would not see uncommitted rows. Over the DEV resumes plus the latency personas (45
  cases, 19:52), the BM25 channel went from p50 764 / p95 1690 ms (old sequential fill) to 596 / 1306. Cases whose
  list stays under 300 after the fill: 798 / 1887 -> 594 / 1206. Cases the strict query fills: 662 / 1989 -> 614 /
  1311, so the interrupted speculation costs those nothing measurable.
- **Widening skip (`bm25_search(exclude=, need_new=)`).** The sequential relaxed search no longer runs its second
  scan (LIMIT 100000) once the first `k` allowed hits already hold enough new ids. The wider scan returns the same
  prefix, so the fill can't change. This never triggers on DEV; it caps the rare low-allowed-fraction case.
- **Dense in parallel with BM25 (`DENSE_PARALLEL`).** `dense_search` runs in a worker thread and receives the BM25
  ids it scores through a lazy iterable that it consumes last.
- **Rejected: a cheaper FTS5 expression.** The pair query `title : ("a" AND "b") OR ...` scores a job as
  (m - 1) x sum of its matched words' BM25 terms, where m is the number of query words in its title. Each word
  counts once per matching pair, and FTS5 zeroes the phrases of non-matching AND branches. `title : ("a" OR "b"
  ...)` scores the sum alone, and the factored forms weight words unevenly, so every cheaper expression reorders
  the hits.
- **Rejected: capping the LIMIT.** FTS5 computes bm25() for every match before `ORDER BY ... LIMIT`, so a smaller
  LIMIT barely changes the cost, and a too-small first pass forces the expensive second scan.

Identity checks, all read-only on the live DB:

| check | result |
|---|---|
| BM25 list, old sequential fill vs new (parallel and sequential), 35 DEV + 10 personas | 45/45 identical |
| `retrieve()` candidates (ids, all channel ranks, RRF, sims), parallel on vs off | 45/45 identical |
| `rank()` top 50 (ids and scores, fixed `now`), parallel on vs off, same process | 45/45 identical |
| DEV eval, HEAD vs new (19:42 / 19:43) | R@10 0.9429 / 0.9429, MRR 0.7617 / 0.7617; every pair's rank and top 5 identical |
| HELD eval, HEAD vs new (19:46 / 19:44), run once each; misses not inspected | R@10 0.9143 / 0.9143, MRR 0.7629 / 0.7629 |
| `JobMeta.load`, HEAD vs memoized, one read snapshot | every array, text list and region map identical; 8.4 s -> 7.1-7.5 s |

Separate `rank_dump` runs of HEAD and new a minute apart differed in 4 of 45 top-50 lists. The same 4 cases were
identical with the parallel paths on and off in one process, so ingest changed the live DB between the runs.

### First feed after an API restart (scratch uvicorn on a free port, live DB, read-only routes)

`/_scratch/feed` is a scratch-only route outside the repo. It ranks the fictional demo sample, or a fictional
latency persona whose query vectors are not cached, through `match.api.ranked_pool` exactly as the feed page does,
with the ranking cache cleared. It writes no session or profile row. Every value is a fresh process,
killed by PID.

| case | first feed ms (one value per fresh process) |
|---|---|
| HEAD, demo feed right after /healthz is up | 12720, 12627, 12878, 12320, 12729, 12566 |
| HEAD, persona feed right after /healthz | 10363, 10474, 10214 |
| new, warm-up off (`JOBLENS_WARMUP=0`), demo | 11148, 11202, 11541 |
| new, demo feed right after /healthz (warm-up still running; its own ranking is skipped) | 9860, 9941, 9853 |
| **new, demo feed after the warm-up (~11 s after start)** | **1558, 1552, 1486** |
| **new, persona feed after the warm-up** | **1632, 1184, 1368** |

Warm-up (`joblens/match/warmup.py`, started from the API lifespan in a daemon thread): index 0.2 s, job snapshot
7.2-7.5 s, embedder 0.35 s, demo-sample ranking 3.1-3.3 s (including the ~1 s sample parse); 11.0-11.2 s total.
`/healthz` is up 0.85 s after process start, the same as HEAD. While the warm-up runs, /healthz answers at p50 ~12
ms, worst 105-221 ms (GIL sharing with the snapshot load). Peak RSS after the feeds is 1.51 GB vs 1.61 GB for a
cold HEAD process (`MALLOC_ARENA_MAX=2` as in the unit; MemoryHigh 2560M). The warm-up opens only a `mode=ro`
connection. It stops early when the cgroup is above 85% of MemoryHigh, and it is off under pytest, for `:memory:`
and with `JOBLENS_WARMUP=0`. A request during the warm-up waits on the same locks (snapshot, index, embedder) and
never loads anything twice.

What is left: a feed requested in the first ~8 s after a restart still waits for the snapshot (7-8 s). Of that,
iterating the visible rows in SQL takes about 1.5 s; the rest is per-row Python that builds the arrays. A snapshot
persisted across restarts, or a vectorised build, would remove most of it. Neither is in this pass.
