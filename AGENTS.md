# AGENTS.md: JobLens

JobLens is a public job platform. It syncs listings from job boards, company career pages and each user's own
job-alert feeds, and ranks them against an uploaded resume with explainable, evidence-backed fit scores.

## Where things are
- docs/BRIEF.md: what the owner asked for. docs/PLAN.md: phases and acceptance criteria.
  docs/DECISIONS.md: decision records. docs/BUILD_LOG.md: what each build run did, with evidence.
  docs/INBOX.md: steering notes from the owner.
- Operator runbook (local only, not committed): .builder/RUNBOOK.md and .builder/STATE.json. Autonomous build
  runs must read them first.

## Conventions (the builder keeps this section current as the stack is decided)
- Stack (DR-007): Python 3.12 in `.venv` (`make venv`), FastAPI, SQLite in WAL mode with FTS5, server-rendered
  Jinja/HTMX. Package `joblens/`; migrations are ordered SQL files in `joblens/migrations/` applied by
  `joblens migrate` (also on API startup). CLI: `joblens migrate | serve | sources`.
- API: port 8710, health at `/healthz`. `redirect_slashes=False`, `Cache-Control: no-store` on dynamic responses,
  client IP from `X-Vercel-Forwarded-For` (DR-002 requirements from spike S4).
- Long work runs in the background and the browser polls; no request may take longer than 120 s; no SSE.
- Logging: JSON lines on stdout (`joblens/logging.py`).
- Checks: `make check` (ruff check, ruff format --check, pytest) must pass before every commit.
- Secrets come from the environment. Never commit them.
- Every absolute URL is built from PUBLIC_BASE_URL.
- Test data is synthetic and clearly labelled fictional. Never commit real people's resumes.
