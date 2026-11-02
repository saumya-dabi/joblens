-- 0017: users / profiles sync triggers fire only when a synced column changes (audit SA-15) and never for the
-- sentinel user 0 (audit SA-20). Triggers only: DROP TRIGGER IF EXISTS + CREATE TRIGGER, no table is touched.
--
-- Synced columns are the ones joblens/supa/serialize.py sends:
--   users:    uid, email, display_name, created_at, last_seen_at
--   profiles: uid, user_id (-> user_uid), resume_sha256, parser, llm_status, created_at, updated_at,
--             resume_text, profile_json, preferences_json
-- `OLD.x IS NOT NEW.x` also catches NULL <-> value. So a returning user's sign-in (display_name COALESCE no-op,
-- profiles rebound to the new session_id) enqueues nothing, and neither do prev_seen_at, llm_meta_json, use_llm, ...
-- The guest exclusions of 0015 stay (profiles need user_id and uid). User 0 (0008's sentinel owning guest private
-- jobs; 0013 gave it a uid) is not a person and is never synced (backfill and verify already skip id 0).

DROP TRIGGER IF EXISTS sync_users_insert;
CREATE TRIGGER sync_users_insert AFTER INSERT ON users WHEN NEW.uid IS NOT NULL AND NEW.id > 0
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', NEW.uid, 'upsert');
END;

DROP TRIGGER IF EXISTS sync_users_update;
CREATE TRIGGER sync_users_update AFTER UPDATE ON users
WHEN NEW.uid IS NOT NULL AND NEW.id > 0 AND (
    OLD.uid IS NOT NEW.uid
    OR OLD.email IS NOT NEW.email
    OR OLD.display_name IS NOT NEW.display_name
    OR OLD.created_at IS NOT NEW.created_at
    OR OLD.last_seen_at IS NOT NEW.last_seen_at
)
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', NEW.uid, 'upsert');
END;

DROP TRIGGER IF EXISTS sync_users_delete;
CREATE TRIGGER sync_users_delete AFTER DELETE ON users WHEN OLD.uid IS NOT NULL AND OLD.id > 0
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', OLD.uid, 'delete');
END;

DROP TRIGGER IF EXISTS sync_profiles_update;
CREATE TRIGGER sync_profiles_update AFTER UPDATE ON profiles
WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL AND (
    OLD.uid IS NOT NEW.uid
    OR OLD.user_id IS NOT NEW.user_id
    OR OLD.resume_sha256 IS NOT NEW.resume_sha256
    OR OLD.parser IS NOT NEW.parser
    OR OLD.llm_status IS NOT NEW.llm_status
    OR OLD.created_at IS NOT NEW.created_at
    OR OLD.updated_at IS NOT NEW.updated_at
    OR OLD.resume_text IS NOT NEW.resume_text
    OR OLD.profile_json IS NOT NEW.profile_json
    OR OLD.preferences_json IS NOT NEW.preferences_json
)
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('profiles', NEW.uid, 'upsert');
END;
