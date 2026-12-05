-- Slim served catalog (DR-032), Supabase Postgres (catalog project). Idempotent.
-- Raw columns mirror SQLite `jobs` (same names, same text timestamps) so stage 2 sees identical job dicts;
-- derived columns exist only for filtering and search.
CREATE TABLE IF NOT EXISTS cjobs (
    id bigint PRIMARY KEY,
    title text NOT NULL,
    company_name text NOT NULL,
    location_raw text,
    city text,
    region text,
    country_code text,
    workplace text,
    employment_type text,
    seniority text,
    salary_min real,
    salary_max real,
    salary_currency text,
    salary_period text,
    apply_url text,
    canonical_url text,
    posted_at text,
    first_seen_at text NOT NULL,
    applicant_count integer,
    -- derived
    fresh_at timestamptz NOT NULL,          -- COALESCE(posted_at, first_seen_at)
    sal_top double precision,               -- annualised top of the range (retrieve.annual_top), NULL = unknown
    sal_cur text NOT NULL DEFAULT '',       -- upper(salary_currency)[:3]
    remote_regions text[],                  -- REGION words (retrieve.REGIONS keys) limiting a country-less remote job
    city_norm text NOT NULL DEFAULT '',     -- score.norm_city, for the local channel
    sources jsonb NOT NULL DEFAULT '[]',    -- live source badges [{id, url}], first seen first; url omitted = canonical_url
    title_bits bit(384),                    -- sign bits of the bge-small title vector
    content_hash bigint NOT NULL,           -- first 8 bytes of a sha1 over everything synced (change detection only)
    synced_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cjobs_title_fts ON cjobs USING gin (to_tsvector('simple', title));
CREATE INDEX IF NOT EXISTS cjobs_fresh ON cjobs (fresh_at);
CREATE INDEX IF NOT EXISTS cjobs_country ON cjobs (country_code);
CREATE INDEX IF NOT EXISTS cjobs_sources ON cjobs USING gin (sources jsonb_path_ops);
-- Covering index for the feed's hard filter over a pool of candidate ids (backend._pool_filter_sql, DR-036): the
-- filter columns sit in the index, so the lookup never reads the table. Keyed on (id + 0) because the planner
-- picks the primary key for a plain id lookup.
CREATE INDEX IF NOT EXISTS cjobs_filter_x ON cjobs ((id + 0))
  INCLUDE (id, fresh_at, country_code, workplace, employment_type, seniority, remote_regions);
CREATE TABLE IF NOT EXISTS catalog_meta (key text PRIMARY KEY, value text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
