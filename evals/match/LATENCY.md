# Feed latency: P4 stages 1+2 on the live index

Generated 2026-10-29 21:11 UTC by `evals/match/latency.py` (10 fictional personas x 5 runs, read-only live DB, aarch64, 4 cores shared with ingest timers and the body-embedding backfill).

Index: 143,944 jobs with a title vector (96,542 unique titles), 1,800 with a body vector; 75471 jobs allowed for the warm-up persona.

| metric | ms |
|---|---:|
| **p50, all 50 runs** | **448** |
| **p95, all 50 runs** | **647** |
| max | 667 |
| p50 / p95, first run per persona (includes query embedding) | 535 / 666 |
| cold first call in a fresh process (model + index + metadata snapshot load) | 2268 |

Target: p95 < 2000 ms. **PASS**. Peak RSS of the eval process: 416 MB.

Per stage (all runs): embed p50 0 / p95 63, filter p50 5 / p95 22, bm25 p50 158 / p95 251, dense p50 34 / p95 76, fetch p50 61 / p95 78, score p50 153 / p95 279, total p50 447 / p95 645 (ms).

| persona | p50 ms | p95 ms | first run ms |
|---|---:|---:|---:|
| backend_engineer_us | 567 | 646 | 665 |
| registered_nurse_us | 256 | 316 | 318 |
| accountant_gb | 630 | 666 | 667 |
| ux_designer_de | 440 | 538 | 556 |
| sales_ae_remote | 482 | 553 | 566 |
| data_scientist_in | 367 | 405 | 413 |
| mechanical_engineer_ca | 449 | 502 | 515 |
| teacher_au | 249 | 273 | 279 |
| marketing_manager_us | 500 | 547 | 557 |
| logistics_supervisor_us | 337 | 393 | 406 |

## Sample top 10: backend_engineer_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 92.4 | Senior Backend Engineer @ Tryjeeves | United States | titl 1.00 skil 1.00 seni 1.00 loca 0.90 fres 0.85 sala 0.50 comp 0.50 |
| 2 | 88.3 | Senior Backend Engineer @ Verkada | San Mateo, CA United States | titl 1.00 skil 0.88 seni 1.00 loca 0.70 fres 0.95 sala 0.50 comp 0.50 |
| 3 | 82.9 | Senior Backend Engineer @ Rain Technologies | NAMER - NYC | titl 1.00 skil 0.50 seni 1.00 loca 0.90 fres 0.90 sala 1.00 comp 0.50 |
| 4 | 82.6 | Software Engineer - Platform @ Assembledhq | New York City, NY | titl 0.94 skil 0.75 seni 0.76 loca 0.70 fres 0.98 sala 1.00 comp 0.50 |
| 5 | 81.7 | Software Engineer, Backend @ Justworks | New York, New York | titl 1.00 skil 0.88 seni 0.76 loca 0.70 fres 0.64 sala 0.50 comp 0.50 |
| 6 | 81.7 | Senior Software Engineer, Backend Systems @ Distributed Spectrum | New York City | titl 0.90 skil 0.88 seni 1.00 loca 0.70 fres 0.32 sala 1.00 comp 0.50 |
| 7 | 81.6 | Senior Backend Engineer, Integrations @ Horizon3ai | US, Remote | titl 0.95 skil 0.88 seni 1.00 loca 0.90 fres 0.22 sala 0.50 comp 0.50 |
| 8 | 80.6 | Software Engineer @ Xsolla | Remote USA | titl 1.00 skil 0.88 seni 0.56 loca 0.90 fres 0.63 sala 0.50 comp 0.50 |
| 9 | 79.3 | Senior Backend Engineer, External @ Horizon3ai | US, Remote | titl 0.95 skil 0.62 seni 1.00 loca 0.90 fres 0.60 sala 0.50 comp 0.50 |
| 10 | 79.2 | Staff Backend Engineer @ Fanatics Collectibles | New York, NY, United States | titl 1.00 skil 0.88 seni 0.56 loca 0.70 fres 0.70 sala 0.50 comp 0.50 |

## Sample top 10: registered_nurse_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 75.3 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Londonderry, New Hampshire, United State | titl 0.73 skil 0.71 seni 1.00 loca 0.70 fres 0.86 sala 0.50 comp 0.50 |
| 2 | 73.9 | Full Time Registered Nurse @ Eye Care Partners Career Opportunities | Grand Rapids, MI | titl 0.89 skil 0.57 seni 0.80 loca 0.70 fres 0.91 sala 0.50 comp 0.50 |
| 3 | 73.1 | Registered Nurse - Full Time @ Sollis Health | 170 E 77th St, New York, NY 10075 | titl 0.85 skil 0.57 seni 1.00 loca 0.70 fres 0.63 sala 0.50 comp 0.50 |
| 4 | 72.6 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Framingham, Massachusetts, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.95 sala 0.50 comp 0.50 |
| 5 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Exeter, New Hampshire, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.94 sala 0.50 comp 0.50 |
| 6 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Merrimack, New Hampshire, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.94 sala 0.50 comp 0.50 |
| 7 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Littleton, New Hampshire, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.94 sala 0.50 comp 0.50 |
| 8 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | West Lebanon, New Hampshire, United Stat | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.94 sala 0.50 comp 0.50 |
| 9 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Hadley, Massachusetts, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.94 sala 0.50 comp 0.50 |
| 10 | 72.1 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Dover, New Hampshire, United States | titl 0.73 skil 0.57 seni 1.00 loca 0.70 fres 0.90 sala 0.50 comp 0.50 |
