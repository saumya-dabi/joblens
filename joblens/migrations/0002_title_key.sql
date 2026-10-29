-- 0002: dedupe candidates are looked up by (company, normalized title) and confirmed with is_duplicate().
ALTER TABLE jobs ADD COLUMN title_key TEXT;
CREATE INDEX idx_jobs_company_title ON jobs(company_id, title_key);
CREATE INDEX idx_job_sources_source_gone ON job_sources(source_id, gone_at);
