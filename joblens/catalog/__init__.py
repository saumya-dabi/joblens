"""Slim served catalog (DR-032): the feed's stage 1 without the EC2 disk.

Two free stores hold what the feed needs, split by access pattern:

- Supabase Postgres (the second, catalog project; `CATALOG_DB_URL` + `CATALOG_DB_PASSWORD`): one row per visible public
  job in `cjobs` with the columns the hard filters and the job card need, a title-only full-text index, and the title
  vector as `bit(384)` (sign bits) for Hamming candidate search. About 310-450 bytes per job, so ~640k jobs fit the
  500 MB free plan.
- Turso (`TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN`): the exact float16 title and description vectors (`jvec`) and the
  description text (`jdesc`), read by primary key for the few hundred candidates of one feed. Point lookups are cheap
  on Turso's rows-read allowance; scans are not, so Turso never searches.

`sync` mirrors the SQLite catalog (which ingest keeps writing) into both stores; `backend.CatalogBackend` gives
`feed.rank_all` the same four things the SQLite path gives it (retrieve, fetch_jobs, per-candidate similarities,
source badges). Stage 2 scoring is unchanged. Drift against the full SQLite stage 1 is measured by
evals/match/compare_catalog.py.
"""
