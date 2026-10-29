# Build log

## Run 0 — 2026-10-29 — setup (interactive session with the owner)
**Done**
- Wrote the brief, the plan (P0 to P8 with a 24-run budget), decision records DR-001 to DR-009 and the operator runbook.
- Reserved the stable URL: Vercel project `joblens` with the domain https://getjoblens.vercel.app, which serves a
  placeholder page (HTTP 200). `joblens.vercel.app` and `joblens-app.vercel.app` belong to other teams.
- Created the public repo and an hourly autonomous build job (24 runs at most) that reports milestones on Telegram.

**Next**
- P0 decision loop: spikes S1 to S5, score each decision with the evidence, write docs/PRD.md and freeze the decisions.


## Run 1 — 2026-10-29 — P0
**Done**
- Completed S5 synthetic email-alert parsing spike: deterministic parser and four fictional plain-text fixtures for LinkedIn, Naukri, Indeed and Glassdoor; each test extracts source, title, company, location and apply URL.
- Added S5 verdict and weighted option scoring for DR-001. S5 evidence supports feasibility, but does not claim real sender-template coverage; DR-001 stays provisional.

**Evidence**
- `cd spikes/005-alert-email && python3 -m unittest -v` — 1 test passed (four subtests), zero failures.
- `python3 -m py_compile spikes/005-alert-email/parser.py spikes/005-alert-email/test_parser.py` — passed.
- `make check` — unavailable: no Makefile / no `check` target exists yet (P1 foundation).

**Decisions**
- DR-001 option B scores 81.5/100 versus C 76.5 and A 49.5; provisional selection unchanged.
- No live inboxes or platform requests used; fixtures are synthetic.

**Next**
- Continue P0 decision loop with S1 source reachability, then remaining spikes and PRD.

**Blockers**
- None for this slice.

## Run 2 — 2026-10-29 — P0 & P1
**Done**
- Completed S1 source reachability spike: verified Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, The Muse, Greenhouse, Lever, Ashby, and SmartRecruiters APIs return HTTP 200 JSON cleanly without auth.
- Scored and frozen Decision Records DR-001 through DR-009 in `docs/DECISIONS.md`.
- Authored Product Requirements Document (`docs/PRD.md`).
- Completed Phase P1 Foundation: created repository skeleton (`app/`, `data/`, `tests/`), FastAPI entrypoint (`app/main.py`), unit tests (`tests/test_app.py`), and `Makefile` with `make check`.

**Evidence**
- `make check` — Ran 2 unit tests, OK (exit code 0).
- `python3 -m py_compile app/*.py tests/*.py` — Passed successfully.

**Next**
- Phase P2 Ingestion: implement global job index ingestion engine pulling from Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, and ATS board endpoints into SQLite with FTS5.
