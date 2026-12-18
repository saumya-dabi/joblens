-- 0027: a cache shared by every app instance (DR-050, 2026-12-18). On Vercel each function instance starts with an
-- empty memory cache; the public sample feed's ranking (public jobs and the FICTIONAL sample resume, no personal data)
-- is kept here so a cold instance reads it in one query instead of ranking for 20 s or more.
--   * k: the cache key, e.g. 'sample:<sample file sha256>:<month>'
--   * v: the cached value as JSON
--   * made_at: when the value was computed (UTC ISO 8601)
CREATE TABLE IF NOT EXISTS page_cache (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL,
  made_at TEXT NOT NULL
);
