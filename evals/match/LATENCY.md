# Feed latency: P4 stages 1+2 on the live index

Generated 2026-10-29 21:51 UTC by `evals/match/latency.py` (10 fictional personas x 5 runs, read-only live DB, aarch64, 4 cores shared with ingest timers and the body-embedding backfill).

Index: 148,453 jobs with a title vector (96,915 unique titles), 26,323 with a body vector; 77807 jobs allowed for the warm-up persona.

| metric | ms |
|---|---:|
| **p50, all 50 runs** | **864** |
| **p95, all 50 runs** | **1084** |
| max | 1125 |
| p50 / p95, first run per persona (includes query embedding) | 906 / 1084 |
| cold first call in a fresh process (model + index + metadata snapshot load) | 3599 |

Target: p95 < 2000 ms. **PASS**. Peak RSS of the eval process: 477 MB.

Per stage (all runs): embed p50 0 / p95 149, filter p50 6 / p95 24, bm25 p50 171 / p95 277, dense p50 266 / p95 378, fetch p50 109 / p95 155, score p50 249 / p95 370, total p50 861 / p95 1082 (ms).

| persona | p50 ms | p95 ms | first run ms |
|---|---:|---:|---:|
| backend_engineer_us | 903 | 983 | 903 |
| registered_nurse_us | 754 | 916 | 754 |
| accountant_gb | 1068 | 1118 | 983 |
| ux_designer_de | 808 | 916 | 905 |
| sales_ae_remote | 970 | 1082 | 1089 |
| data_scientist_in | 760 | 856 | 858 |
| mechanical_engineer_ca | 887 | 1031 | 1056 |
| teacher_au | 503 | 683 | 726 |
| marketing_manager_us | 936 | 1069 | 1078 |
| logistics_supervisor_us | 869 | 901 | 906 |

## Sample top 10: backend_engineer_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 93.7 | Senior Backend Engineer @ Tryjeeves | United States | titl 1.00 skil 1.00 seni 1.00 loca 0.90 fres 0.90 sala 0.50 comp 0.50 |
| 2 | 85.5 | Senior Backend Engineer, Integrations @ Horizon3ai | US, Remote | titl 0.95 skil 0.88 seni 1.00 loca 0.90 fres 0.36 sala 0.50 comp 0.50 |
| 3 | 85.0 | Senior Backend Engineer @ Verkada | San Mateo, CA United States | titl 1.00 skil 0.88 seni 1.00 loca 0.50 fres 0.97 sala 0.50 comp 0.50 |
| 4 | 83.4 | Senior Backend Engineer @ Rain Technologies | NAMER - NYC | titl 1.00 skil 0.50 seni 1.00 loca 0.90 fres 0.93 sala 1.00 comp 0.50 |
| 5 | 82.9 | Software Engineer @ Xsolla | Remote USA | titl 1.00 skil 0.88 seni 0.56 loca 0.90 fres 0.73 sala 0.50 comp 0.50 |
| 6 | 81.8 | Senior Backend Engineer, External @ Horizon3ai | US, Remote | titl 0.95 skil 0.62 seni 1.00 loca 0.90 fres 0.71 sala 0.50 comp 0.50 |
| 7 | 80.8 | Senior Software Engineer, Backend Systems @ Distributed Spectrum | New York City | titl 0.90 skil 0.88 seni 1.00 loca 0.50 fres 0.46 sala 1.00 comp 0.50 |
| 8 | 80.2 | Senior Backend Engineer @ Scribe | United States (Remote) | titl 1.00 skil 0.62 seni 0.80 loca 0.90 fres 0.45 sala 1.00 comp 0.50 |
| 9 | 80.0 | Software Engineer, Backend @ Justworks | New York, New York | titl 1.00 skil 0.88 seni 0.76 loca 0.50 fres 0.74 sala 0.50 comp 0.50 |
| 10 | 79.6 | Software Engineer, Infrastructure @ Hex | Remote - US | titl 0.93 skil 0.75 seni 0.56 loca 0.90 fres 0.74 sala 1.00 comp 0.50 |

## Sample top 10: registered_nurse_us

| # | score | title @ company | location | components |
|---:|---:|---|---|---|
| 1 | 72.5 | Registered Nurse (RN) - Urgent Care @ ConvenientMD | Londonderry, New Hampshire, United State | titl 0.73 skil 0.71 seni 1.00 loca 0.50 fres 0.90 sala 0.50 comp 0.50 |
| 2 | 71.5 | Registered Nurse - Full Time @ Sollis Health | 170 E 77th St, New York, NY 10075 | titl 0.85 skil 0.57 seni 1.00 loca 0.50 fres 0.74 sala 0.50 comp 0.50 |
| 3 | 70.9 | Full Time Registered Nurse @ Eye Care Partners Career Opportunities | Grand Rapids, MI | titl 0.89 skil 0.57 seni 0.80 loca 0.50 fres 0.93 sala 0.50 comp 0.50 |
| 4 | 70.0 | Registered Nurse @ Compass Health Center | Falls Church | titl 1.00 skil 0.43 seni 1.00 loca 0.50 fres 0.40 sala 0.50 comp 0.50 |
| 5 | 69.2 | Registered Nurse @ Vynca | Los Angeles, CA | titl 1.00 skil 0.29 seni 1.00 loca 0.50 fres 0.74 sala 0.60 comp 0.50 |
| 6 | 68.8 | Registered Nurse (RN) @ Fira Health | Cypress | titl 1.00 skil 0.29 seni 1.00 loca 0.50 fres 0.73 sala 0.50 comp 0.50 |
| 7 | 68.6 | Registered Nurse - Emergency @ Sollis Health | 555 Middlefield Rd, Palo Alto, CA 94301 | titl 0.84 skil 0.57 seni 1.00 loca 0.50 fres 0.37 sala 0.50 comp 0.50 |
| 8 | 68.5 | Urgent Care - Registered Nurse (RN) @ ConvenientMD | Keene, New Hampshire, United States | titl 0.70 skil 0.57 seni 1.00 loca 0.50 fres 0.96 sala 0.50 comp 0.50 |
| 9 | 67.0 | Registered Nurse @ Sono Bello | VA - Norfolk | titl 1.00 skil 0.29 seni 0.80 loca 0.50 fres 0.91 sala 0.50 comp 0.50 |
| 10 | 66.4 | Registered Nurse @ Caring Hand Home Health Solutions, Inc. | Modesto, California, United States | titl 1.00 skil 0.14 seni 1.00 loca 0.50 fres 0.91 sala 0.50 comp 0.50 |
