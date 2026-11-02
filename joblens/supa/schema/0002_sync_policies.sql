-- 0002: row-level security policies for the sync role (audit SA-4).
--
-- 0001 enabled RLS on every table with no policy. joblens_sync is neither the owner nor BYPASSRLS, so PostgreSQL
-- applied default-deny to it: SELECT saw 0 rows and every INSERT/UPDATE failed. One permissive policy per table for
-- joblens_sync only; anon and authenticated (PostgREST) keep no policy and no grants (0001 revoked them).
-- Table privileges still gate access first: ensure_sync_role grants DML on the data tables + heartbeat only, so the
-- schema_version policy gives joblens_sync nothing (audit SA-18).
--
-- Idempotent: DROP POLICY IF EXISTS before each CREATE POLICY. CREATE POLICY ... TO needs the role to exist, and
-- `joblens supa migrate` applies migrations before ensure_sync_role, so the role is created here (NOLOGIN, no
-- password) when missing; ensure_sync_role then sets LOGIN and the password.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'joblens_sync') THEN
        CREATE ROLE joblens_sync NOLOGIN;
    END IF;
END $$;

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.users;
CREATE POLICY joblens_sync_all ON {schema}.users FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.identities;
CREATE POLICY joblens_sync_all ON {schema}.identities FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.identity_unlinks;
CREATE POLICY joblens_sync_all ON {schema}.identity_unlinks FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.profiles;
CREATE POLICY joblens_sync_all ON {schema}.profiles FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.saved_jobs;
CREATE POLICY joblens_sync_all ON {schema}.saved_jobs FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.user_jobs;
CREATE POLICY joblens_sync_all ON {schema}.user_jobs FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.fit_reports;
CREATE POLICY joblens_sync_all ON {schema}.fit_reports FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.heartbeat;
CREATE POLICY joblens_sync_all ON {schema}.heartbeat FOR ALL TO joblens_sync USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS joblens_sync_all ON {schema}.schema_version;
CREATE POLICY joblens_sync_all ON {schema}.schema_version FOR ALL TO joblens_sync USING (true) WITH CHECK (true);
