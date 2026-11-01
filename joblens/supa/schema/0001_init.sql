CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.users (
    uid text PRIMARY KEY,
    email text,
    display_name text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.identities (
    provider text NOT NULL,
    subject text NOT NULL,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    PRIMARY KEY (provider, subject)
);

CREATE TABLE IF NOT EXISTS {schema}.identity_unlinks (
    provider text NOT NULL,
    subject text NOT NULL,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    unlinked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, subject)
);

CREATE TABLE IF NOT EXISTS {schema}.profiles (
    uid text PRIMARY KEY,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    resume_sha256 text,
    parser text,
    llm_status text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    enc text NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.saved_jobs (
    uid text PRIMARY KEY,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    status text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    enc text NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.user_jobs (
    uid text PRIMARY KEY,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    via text,
    platform text,
    added_at timestamptz NOT NULL DEFAULT now(),
    enc text NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.fit_reports (
    id text PRIMARY KEY,
    user_uid text NOT NULL REFERENCES {schema}.users(uid) ON DELETE CASCADE,
    status text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    enc text NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.heartbeat (
    id int PRIMARY KEY CHECK (id = 1),
    at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.schema_version (
    version int PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- RLS: enable on every table with zero policies (no public / API access)
ALTER TABLE {schema}.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.identities ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.identity_unlinks ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.saved_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.user_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.fit_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.heartbeat ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.schema_version ENABLE ROW LEVEL SECURITY;

-- Revoke all access from PostgREST anon and authenticated roles
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM anon;
        REVOKE ALL ON SCHEMA {schema} FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM authenticated;
        REVOKE ALL ON SCHEMA {schema} FROM authenticated;
    END IF;
END $$;
