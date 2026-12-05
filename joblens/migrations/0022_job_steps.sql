-- 0022: step-per-poll background work (DR-034). On serverless hosting no thread outlives its request, so a fit
-- report or a deep check is advanced one bounded step per browser "tick" request. A step holds a short lease
-- (lease_until, UTC) so two ticks never run the same row at once; attempts counts the leases taken.
-- fit_reports.partial_json: the Stage 3 fit kept between the fit step and the tailoring step (cleared at the end).
-- rerank_jobs.params_json: the feed filters the check was started with (the rank step rebuilds its ranking from
-- them) and the fallback reason decided at the start.
-- profiles.llm_lease_until / llm_attempts: the same lease for the AI resume read (llm_status = 'pending'). Neither
-- column is in the sync triggers' change lists (0017), so a lease enqueues nothing.
ALTER TABLE fit_reports ADD COLUMN lease_until TEXT;
ALTER TABLE fit_reports ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE fit_reports ADD COLUMN partial_json TEXT;
ALTER TABLE rerank_jobs ADD COLUMN lease_until TEXT;
ALTER TABLE rerank_jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rerank_jobs ADD COLUMN params_json TEXT;
ALTER TABLE profiles ADD COLUMN llm_lease_until TEXT;
ALTER TABLE profiles ADD COLUMN llm_attempts INTEGER NOT NULL DEFAULT 0;
