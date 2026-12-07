-- 0024: interview prep progress (DR-035 addendum, 2026-12-07). The user's own marks on a pack: which questions
-- they have practised and a short note per question. One JSON object keyed by prep.store.qkey(question):
-- {"<key>": {"done": true, "note": "..."}}. It lives on the pack row, so it is deleted with the pack, the job and
-- the account. It is never sent to the AI.
ALTER TABLE interview_preps ADD COLUMN progress_json TEXT;
