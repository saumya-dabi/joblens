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
- Stack: decided in DR-007 (see DECISIONS.md).
- Checks: `make check` must pass before every commit.
- Secrets come from the environment. Never commit them.
- Every absolute URL is built from PUBLIC_BASE_URL.
- Test data is synthetic and clearly labelled fictional. Never commit real people's resumes.
