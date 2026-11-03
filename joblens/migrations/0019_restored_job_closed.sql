-- 0019: restore placeholders keep the remote's job_closed flag (go/no-go 2026-11-03, runbook step 6 drill).
--
-- A restored save whose public job is not local is linked to a private placeholder job that is always closed
-- (closed_at set, so it never looks like a live posting). Its saved_jobs snapshot used to derive job_closed from that
-- closed_at, i.e. always true: `supa verify` on a restored DB reported a hash mismatch for every open saved job, and
-- the next push of such a save overwrote the remote flag. The remote value is kept here instead; NULL = unknown
-- (placeholders restored before 0019), then the placeholder's closed_at applies as before.

ALTER TABLE restored_job_keys ADD COLUMN job_closed INTEGER;
