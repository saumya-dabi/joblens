-- 0004: P3 profile lifecycle. The rules profile is stored at upload; the background LLM merge updates it.
-- No resume text is stored anywhere (DR-008): only the file's sha256 and the parsed profile JSON.

-- llm_status: pending | done | failed | disabled
ALTER TABLE profiles ADD COLUMN llm_status TEXT NOT NULL DEFAULT 'disabled';
-- llm_meta_json: model, cached, cache_key, prompt_version; never resume text
ALTER TABLE profiles ADD COLUMN llm_meta_json TEXT NOT NULL DEFAULT '{}';
-- preferences_user_set: 1 once the user saved preferences (the LLM merge then leaves them alone)
ALTER TABLE profiles ADD COLUMN preferences_user_set INTEGER NOT NULL DEFAULT 0;

-- llm_cache rows of kind 'profile' hold parsed personal data and are purged with guest data after 24 h.
ALTER TABLE llm_cache ADD COLUMN kind TEXT NOT NULL DEFAULT 'misc';

CREATE INDEX idx_profiles_session ON profiles(session_id);
CREATE INDEX idx_profiles_user ON profiles(user_id);
CREATE INDEX idx_saved_jobs_session ON saved_jobs(session_id);
CREATE INDEX idx_llm_cache_kind_created ON llm_cache(kind, created_at);
