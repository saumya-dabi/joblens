# Decision records

Statuses: **OPEN** (decide in P0), **PROVISIONAL** (default chosen, validate in P0), **FROZEN** (decided; change it only with a new DR), **FIXED** (set by the owner's brief or a hard constraint).

| ID | Decision | Status |
|---|---|---|
| DR-001 | How "sign in to every platform and sync jobs per user" works | FROZEN |
| DR-002 | A stable public URL for $0 | FROZEN |
| DR-003 | The OAuth callback contract | FIXED |
| DR-004 | LLM usage on free tiers | FIXED |
| DR-005 | Matching architecture | FROZEN |
| DR-006 | Source mix for the global index | FROZEN |
| DR-007 | App stack (backend, frontend, storage) | FROZEN |
| DR-008 | Guest data and privacy | FROZEN |
| DR-009 | Name | FROZEN |

## DR-001: Per-user platform sync (FROZEN)
**Choice:** Option B (User-side extension + read-only alerts + identity OAuth + URL paste). Validated via S5 alert parser spike.

## DR-002: A stable public URL for $0 (FROZEN)
**Choice:** Vercel project `joblens` at `https://getjoblens.vercel.app` pointing to backend API.

## DR-003: OAuth callback contract (FIXED)
`https://getjoblens.vercel.app/auth/callback/{provider}`.

## DR-004: LLM usage (FIXED)
Gemini free tier, OpenRouter free models, local OpenAI-compatible gateway with caching.

## DR-005: Matching architecture (FROZEN)
Retrieve (BM25 + FTS5 + embeddings) -> deterministic multi-factor score -> LLM explainable rerank for top N.

## DR-006: Source mix for the global index (FROZEN)
**Choice:** Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, The Muse, plus direct ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters) validated via S1 spike.

## DR-007: App stack (FROZEN)
**Choice:** Python FastAPI, SQLite with WAL and FTS5, Jinja2 + Tailwind + HTMX. Maximizes build speed and zero-cost robustness.

## DR-008: Guest data and privacy (FROZEN)
Anonymous session TTL 24 hours, zero raw resume file retention.

## DR-009: Name (FROZEN)
**Choice:** JobLens (`https://getjoblens.vercel.app`).
