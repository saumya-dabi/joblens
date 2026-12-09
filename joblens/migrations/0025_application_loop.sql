-- 0025: the applications loop (DR-046, 2026-12-09). Nullable columns only; no row is rewritten.
--   * stage_changed_at: when the stage last changed. NULL on rows older than this migration: the app reads
--     COALESCE(stage_changed_at, updated_at), the best date those rows have.
--   * next_step_on: the person's own next-step date (YYYY-MM-DD), optional.
--   * next_step: a short next-step line (at most 140 characters), optional.
ALTER TABLE saved_jobs ADD COLUMN stage_changed_at TEXT;
ALTER TABLE saved_jobs ADD COLUMN next_step_on TEXT;
ALTER TABLE saved_jobs ADD COLUMN next_step TEXT;
CREATE INDEX IF NOT EXISTS idx_saved_jobs_next_step ON saved_jobs(next_step_on) WHERE next_step_on IS NOT NULL;
