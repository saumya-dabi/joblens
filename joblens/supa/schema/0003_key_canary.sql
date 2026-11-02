-- 0003: the key canary (Plan A fix batch AF3, audit SA-3).
--
-- One row: a fixed value sealed with the Supabase crypto box (HKDF over JOBLENS_SECRET_KEY). Worker start, push-once,
-- restore (sign-in and CLI), restore --all and verify open it first and refuse when it does not open, so a wrong or
-- rotated key never writes placeholders over the real ciphertext. `joblens supa migrate` / the first worker start
-- write it when absent. joblens_sync gets SELECT and INSERT only (ensure_sync_role): it can never overwrite or delete
-- the canary. RLS on, one policy for joblens_sync (as 0002); anon/authenticated get nothing.

CREATE TABLE IF NOT EXISTS {schema}.key_canary (
    id int PRIMARY KEY CHECK (id = 1),
    enc text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE {schema}.key_canary ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON {schema}.key_canary FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON {schema}.key_canary FROM authenticated;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'joblens_sync') THEN
        CREATE ROLE joblens_sync NOLOGIN;
    END IF;
END $$;

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.key_canary;
CREATE POLICY joblens_sync_all ON {schema}.key_canary FOR ALL TO joblens_sync USING (true) WITH CHECK (true);
