# First feed from upload (P5 acceptance)

Run 2026-10-29 22:52 UTC by `evals/web/first_feed.py` against a local server (http://127.0.0.1:8721) on the live database; LLM profile merge on (it runs in the background and the feed doesn't wait for it). The clock runs from sending the upload until GET /api/feed returns a non-empty page. Uploads run one after another, so the first one includes the server's cold start.

| # | resume (fictional) | upload s | first feed s | polls | feed total | server rank ms | LLM merge (from upload, 1 s polls) |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | 001_software_engineering.txt | 0.23 | 4.24 | 1 | 631 | 4009.1 | done (done by 5.2 s) |
| 2 | 036_healthcare_nursing.txt | 0.04 | 1.15 | 1 | 300 | 1101.2 | done (done by 2.2 s) |
| 3 | 032_finance_accounting.txt | 0.03 | 1.14 | 1 | 462 | 1107.0 | done (done by 2.1 s) |
| 4 | 026_sales.txt | 0.03 | 1.17 | 1 | 283 | 1118.5 | done (done by 2.2 s) |
| 5 | 060_hospitality_retail.txt | 0.03 | 1.13 | 1 | 238 | 1097.8 | done (done by 2.1 s) |

**Max first feed: 4.24 s** (budget 60 s) -> **PASS**.

Top results per resume (sanity check):

- 001_software_engineering.txt: Software Engineer, Conversational Products & Agent Workflows @ Klaviyo (78.13); Software Engineer @ Daymark Health (76.02); Software Development Engineer II @ CarGurus (75.46)
- 036_healthcare_nursing.txt: Nurse Practitioner @ Greenlife Healthcare Staffing (65.77); Wound Care Certified Nurse Practitioner (NP) @ Clover Health (64.02); Nurse Practitioner @ Circadiahealth (63.46)
- 032_finance_accounting.txt: Senior Accountant @ Iverify (78.36); Senior Associate Accountant @ Jobgether (78.3); Senior Accountant @ Temporal (77.5)
- 026_sales.txt: Employee Benefits Account Manager @ Patriot Growth Insurance Services, LLC (83.54); Employee Benefits Account Manager @ Foundation Risk Partners (79.64); Senior Employee Benefits Account Manager @ Foundation Risk Partners (77.83)
- 060_hospitality_retail.txt: Sales Associate, New York @ Talos Trading (75.28); Sales Associate @ Access (72.78); Sales Associate, Enterprise @ Zocdoc (72.68)

Cleanup: every guest session was deleted with DELETE /api/me:

- 001_software_engineering.txt: {"profiles": 1, "saved_jobs": 0, "sessions": 1, "llm_cache": 1, "rerank_cache": 0}
- 036_healthcare_nursing.txt: {"profiles": 1, "saved_jobs": 0, "sessions": 1, "llm_cache": 1, "rerank_cache": 0}
- 032_finance_accounting.txt: {"profiles": 1, "saved_jobs": 0, "sessions": 1, "llm_cache": 1, "rerank_cache": 0}
- 026_sales.txt: {"profiles": 1, "saved_jobs": 0, "sessions": 1, "llm_cache": 1, "rerank_cache": 0}
- 060_hospitality_retail.txt: {"profiles": 1, "saved_jobs": 0, "sessions": 1, "llm_cache": 1, "rerank_cache": 0}

## Notes

- Conditions: the server was started fresh just before the run (`joblens serve --port 8721`, live
  `data/joblens.db`, 319,041 open jobs at /healthz), and the `joblens-embed` body backfill (oneshot, nice 10) was
  running on the same VM during the whole run, so these are loaded-machine numbers.
- Resume 1 pays the cold start (vector index mmap, job metadata snapshot, query-model load): 4.24 s. Warm uploads
  give a first feed in about 1.1-1.2 s, nearly all of it Stage 1+2 ranking (`server rank ms`); the upload itself
  (rules parse, profile insert) takes 30-230 ms. Every feed was non-empty on the first poll.
- The LLM profile merge finished within about 2-5 s of upload here; the feed never waits for it.
- Each guest's profile, cached LLM parse and session were removed with DELETE /api/me (counts above).
- Re-run: start a server on a free port, then
  `.venv/bin/python evals/web/first_feed.py --base http://127.0.0.1:PORT --md evals/web/FIRST_FEED.md`
  (this overwrites the file; re-add these notes).
