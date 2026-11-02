# Supabase durable copy: runbook, worker, encryption, and CLI

Code: `joblens/supa/` (`config.py`, `crypto.py`, `migrate.py`, `pg.py`, `push.py`, `remote.py`, `restore.py`, `serialize.py`, `verify.py`, `worker.py`, `schema/0001_init.sql`).
CLI: `joblens supa {migrate,run,push-once,backfill,verify,restore}` in `joblens/cli.py`.
Tests: `tests/test_supa_config.py`, `tests/test_supa_crypto.py`, `tests/test_supa_remote.py`, `tests/test_supa_push.py`, `tests/test_supa_worker.py`, `tests/test_supa_restore.py`.

---

## 1. Overview & Architecture

JobLens uses a **local SQLite primary** in WAL mode for all live requests (DR-007, DR-019), giving 0 ms in-process query latency and zero coupling to external network availability.

**Supabase** (Postgres 15+, hosted in `eu-west-1` Ireland) provides an off-box durable mirror of signed-in user data. In the event of VM termination, disk corruption, or server migration, user accounts, profiles, saved jobs, and fit reports can be fully restored.

### What is copied vs. what stays local

Only **signed-in user data** is mirrored to Supabase. Guest data and public job data are never copied:

| Table | Local Source | Remote Supabase (`joblens.*`) | Plaintext Fields | Encrypted (`enc`) Fields |
|---|---|---|---|---|
| `users` | `users` | `joblens.users` (PK: `uid`) | `uid`, `email`, `display_name`, `created_at`, `last_seen_at` | — |
| `identities` | `identities` | `joblens.identities` | `provider`, `subject`, `user_uid` | — |
| `identity_unlinks` | `identity_unlinks` | `joblens.identity_unlinks` | `provider`, `subject`, `user_uid`, `unlinked_at` | — |
| `profiles` | `profiles` | `joblens.profiles` (PK: `uid`) | `uid`, `user_uid`, `resume_sha256`, `parser`, `llm_status`, timestamps | `resume_text`, `profile_json`, `preferences_json` |
| `saved_jobs` | `saved_jobs` | `joblens.saved_jobs` (PK: `uid`) | `uid`, `user_uid`, `status`, `updated_at` | `note`, `title`, `company`, `location`, `apply_url`, `source_keys`, `job_closed` |
| `user_jobs` | `user_jobs` + `jobs` (private) | `joblens.user_jobs` (PK: `uid`) | `uid`, `user_uid`, `via`, `platform`, `added_at` | `title`, `company`, `location`, `apply_url`, `description_text`, `external_ref` |
| `fit_reports` | `fit_reports` | `joblens.fit_reports` (PK: `id`) | `id`, `user_uid`, `status`, `created_at`, `finished_at` | `title`, `company`, `source_url`, `jd_text`, `stage2_json`, `result_json` |

**Not copied by design**:
- **Guest data**: 24-hour guest sessions, trial usage counters, and guest fit reports remain local-only (DR-008).
- **Public job index (~716k jobs, vectors)**: Stored strictly in local SQLite and `.npy` files. Supabase free tiers cap database storage at 500 MB; the public index is reproducible at any time from public scrapers and feeds.
- **Volatile credentials & caches**: Browser session tokens (`sessions`), extension pairing tokens, and ephemeral LLM/match caches are not copied. Users simply authenticate again on a restored system.
- **OAuth grants (Gmail tokens)**: Offline access tokens are kept only in the local database. On complete server loss, users reconnect Gmail.

---

## 2. Field-Level Encryption & Key-Loss Warning

All user-generated content, resumes, job descriptions, notes, and AI match results are encrypted on the server before transmission using Fernet (AES-128-CBC + HMAC-SHA256 authenticated envelope).

- **Key derivation**: A 32-byte key is derived from `JOBLENS_SECRET_KEY` using HKDF-SHA256 (`salt=None`, `info=b"joblens-supabase-v1"`).
- **Separation**: This derivation is isolated from the OAuth state cookie key and the Gmail token key. Neither key can decrypt the other's ciphertexts.
- **Payload format**: Values are compact JSON serialized (`ensure_ascii=False, separators=(',', ':')`), UTF-8 encoded, and sealed into an ASCII Fernet token. Non-ASCII tokens or invalid keys raise `cryptography.fernet.InvalidToken` immediately without leaking token contents to logs.

```
+-------------------------------------------------------------------------------+
|                             CRITICAL WARNING                                  |
|                                                                               |
| All sealed columns (`enc`) in Supabase are keyed by `JOBLENS_SECRET_KEY`.    |
| If `JOBLENS_SECRET_KEY` is lost, rotated, or corrupted, all encrypted data   |
| in Supabase becomes PERMANENTLY UNRECOVERABLE.                                |
|                                                                               |
| Operators must safely preserve `JOBLENS_SECRET_KEY` in secure off-box backup. |
+-------------------------------------------------------------------------------+
```

---

## 3. Database Security & Access Control

Supabase project security is hardened against accidental exposure:

1. **Dedicated schema**: Tables live in the `joblens` schema, keeping them isolated from the default `public` schema.
2. **Hidden from PostgREST API**: Supabase's automatic Data API (PostgREST) exposes the `public` schema by default. The `joblens` schema is not exposed to API clients.
3. **Row Level Security (RLS)**: RLS is enabled on all tables in schema `joblens` with **zero policies defined**. Any query through the Supabase public API or client SDKs returns empty sets or 403.
4. **Role revocation**: Privileges on schema `joblens` are explicitly revoked from `anon` and `authenticated` roles.
5. **Least-privilege sync role**: The migration creates a restricted role `joblens_sync` granted only `SELECT, INSERT, UPDATE, DELETE` on schema `joblens`. It cannot create tables, drop schemas, or access other databases.
6. **Connection pooler**: The app connects via Supabase's IPv4 transaction/session pooler (`aws-0-<region>.pooler.supabase.com:5432`). The configuration module builds runtime DSNs without passing raw IPv6 bracketed hostnames to standard parsers.

---

## 4. Capture Mechanism (SQLite Triggers & Outbox)

Database changes are captured atomically using SQLite triggers (migration `0015_sync_outbox.sql`):

- **Table `sync_outbox`**: Records pending operations `(id, tbl, key, op, queued_at)`.
- **Trigger coverage**:
  - `users`: AFTER INSERT, UPDATE, DELETE (when `uid IS NOT NULL`).
  - `identities`: AFTER INSERT, UPDATE, DELETE (key: `provider|subject`).
  - `identity_unlinks`: AFTER INSERT, UPDATE, DELETE (key: `provider|subject`).
  - `profiles`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`).
  - `saved_jobs`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`).
  - `user_jobs`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`).
  - `jobs` (private): AFTER UPDATE on private jobs (`owner_user_id > 0`), triggers an upsert on associated `user_jobs`.
  - `fit_reports`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL`).
- **Zero guest overhead**: `WHEN` clauses on all triggers prevent guest rows (`user_id IS NULL`) and public jobs from inserting into `sync_outbox`.

---

## 5. Sync Worker Loop (`joblens supa run`)

The sync worker runs as a continuous daemon process (`joblens.supa.worker`):

```bash
# Run the sync worker with default batch size (200)
joblens supa run

# Run with custom batch limit
joblens supa run --batch 500
```

### Worker behavior:
1. **Startup validation**: Verifies `JOBLENS_SECRET_KEY` (must be 32+ characters) and the existence of a valid Supabase sync DSN. If missing, refuses to start (logs error and exits with code 2).
2. **Batch execution**:
   - Fetches up to `batch` rows ordered by `id ASC`.
   - Coalesces operations on the same `(table, key)` within the batch, keeping the latest operation.
   - Executes deletions and upserts inside a single PostgreSQL transaction (`remote.transaction()`).
   - Upserts are applied in strict dependency order: `users` first, then child tables (`identities`, `identity_unlinks`, `profiles`, `saved_jobs`, `user_jobs`, `fit_reports`).
   - User deletions cascade cleanly to child tables in Supabase.
   - Deletes processed rows from `sync_outbox` only after the remote transaction commits.
3. **Adaptive sleep cadence**:
   - If pending outbox rows remain (`res["pending"] > 0`): sleeps 3 seconds before next batch.
   - If the outbox is fully drained: sleeps 15 seconds.
4. **Exponential backoff on failure**:
   - When a connection or Postgres error occurs, the worker backs off exponentially:
     `5s -> 10s -> 20s -> 40s -> 80s -> 160s -> 300s (max 5 minutes)`.
   - State is updated in SQLite table `sync_state`:
     - `last_ok_at`: ISO timestamp of the last successful push.
     - `last_error_at`: ISO timestamp of the last failure.
     - `last_error`: Exception class name only (e.g. `OperationalError`), ensuring secrets, passwords, or DSNs are never logged.
     - `consecutive_errors`: Integer count of failed consecutive attempts.
5. **Health monitoring**: The `/healthz` endpoint inspects `sync_state` and reports sync lag and pending outbox count.

### Free-plan pausing prevention heartbeat:
Supabase pauses free-tier projects that receive no query traffic for several days. To keep the project permanently active:
- The worker invokes `remote.heartbeat()` every 6 hours (`HEARTBEAT_INTERVAL_S = 21600.0`).
- Upserts a single row into table `joblens.heartbeat` (`id = 1, at = now()`).

---

## 6. Operator CLI Commands

All commands are accessed via the `joblens supa` subcommand interface:

```
usage: joblens supa [-h] {migrate,run,push-once,backfill,verify,restore} ...
```

### `joblens supa migrate`
Applies database migrations from `joblens/supa/schema/*.sql` to Supabase and provisions the application role.
- **Prerequisites**: Requires `SUPABASE_DB_URL` and `SUPABASE_DB_PASSWORD` (admin user `postgres.<ref>`).
- **Actions**:
  - Connects using `admin_dsn`.
  - Creates schema `joblens` and migration tracking table `joblens.schema_version`.
  - Executes pending SQL migrations in version order.
  - Generates or updates the `joblens_sync` application role with `SUPABASE_SYNC_PASSWORD`.
  - Grants necessary schema USAGE and table DML privileges.
- **Example**:
  ```bash
  joblens supa migrate
  # Output: supa migrate: applied 1 migrations; joblens_sync role configured
  ```

### `joblens supa run [--batch BATCH]`
Starts the long-running background sync worker.
- **Prerequisites**: `SUPABASE_DB_URL`, `SUPABASE_SYNC_PASSWORD`, and `JOBLENS_SECRET_KEY`.
- **Options**: `--batch <int>` (default 200).

### `joblens supa push-once [--batch BATCH]`
Processes a single batch of pending outbox rows and exits.
- Useful for scheduled cron jobs, verification scripts, or debugging outbox queue processing.
- **Example**:
  ```bash
  joblens supa push-once --batch 100
  # Output: supa push-once: pushed 4, deleted 0, pending 0
  ```

### `joblens supa backfill`
Scans local SQLite and enqueues all signed-in user records into `sync_outbox`.
- Useful during initial Supabase onboarding or after database repairs.
- Inspects `users`, `identities`, `identity_unlinks`, `profiles`, `saved_jobs`, `user_jobs`, and `fit_reports`.
- Skips guest rows and sentinel user 0.
- **Example**:
  ```bash
  joblens supa backfill
  # Output: supa backfill: enqueued 18 rows across 7 tables
  ```

### `joblens supa verify`
Audits consistency between the local SQLite database and remote Supabase.
- Verifies row counts for each table.
- Pulls remote rows, decrypts the `enc` column, and compares normalized SHA-256 hashes against local snapshots.
- Normalizes ISO timestamps across both databases to avoid false positives from timezone formatting.
- **Example**:
  ```bash
  joblens supa verify
  # Output: supa verify: all 7 tables match (users: 2, identities: 2, profiles: 2, saved_jobs: 5, user_jobs: 3, fit_reports: 4)
  ```

### `joblens supa restore (--all | --uid UID)`
Restores user accounts and data from Supabase into local SQLite.
- `--all`: Restores all users found in Supabase (disaster recovery / fresh machine).
- `--uid <UID>`: Restores a specific user by their 32-character hexadecimal UID.
- **Restore logic (`joblens.supa.restore`)**:
  - **Idempotent**: Rows whose UID or primary key already exists locally are skipped.
  - **Identities & Unlinks**: Restored with local user foreign key mapping.
  - **Profiles**: Restored with `session_id = NULL` (user owns them; activates on next login).
  - **Saved Jobs**: Re-links to local indexed jobs using `source_keys` (source_id + external_id matching). If the original public job is no longer in the local index, a private closed placeholder job is created so tracker history remains intact.
  - **User Jobs & Private Jobs**: Restored with original metadata and description text.
  - **Fit Reports**: Re-created with full evaluation results, citations, and stage-2 evidence.
- **Example**:
  ```bash
  # Restore all users onto a new instance
  joblens supa restore --all

  # Restore a single user
  joblens supa restore --uid 4a1f3c8e9b2d4f1082a3c7e5d1b9f024
  ```

---

## 7. Automatic Restore on Sign-in

Only with `JOBLENS_SUPA_RESTORE` on (section 8; default off). When a returning user signs in via OAuth
(`/auth/callback/{provider}`):
1. The app looks up the incoming `(provider, subject)` in local SQLite `identities`.
2. **If missing locally**: It invokes `maybe_restore_on_sign_in(conn, remote_factory, box, provider, subject)` with a 6.0-second timeout, on a short-lived SQLite connection of its own (never the shared app connection). The timeout is enforced even if Supabase hangs (the stuck lookup is abandoned), and the sign-in remote uses `connect_timeout=3` s and a 5 s statement timeout. The import runs in one transaction: it lands completely or not at all.
3. If Supabase holds a matching identity, the user's entire account bundle is imported into SQLite before `store.sign_in` completes. The user lands directly on their personalized feed with all profiles and saved jobs intact.
4. **Resiliency**: If Supabase is unreachable or times out, the restore is logged as `restore_skipped` and bypassed. The user is created locally as a new account without crashing sign-in. Any subsequent outbox conflict logs `identity_conflict` and skips without breaking batch processing.

---

## 8. Environment Configuration

Place these variables in `.env` (or pass via systemd service units):

```bash
# 1. Supabase pooler connection string (from Supabase Project Settings -> Database -> Connection Pooling)
# Note: Keep the literal [YOUR-PASSWORD] placeholder; the app handles encoding and substitution.
SUPABASE_DB_URL="postgresql://postgres.abcdefghijklmno:[YOUR-PASSWORD]@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"

# 2. Database passwords
SUPABASE_DB_PASSWORD="AdminPasswordForMigrations"
SUPABASE_SYNC_PASSWORD="SyncRolePasswordForWorker"

# 3. Encryption key (minimum 32 characters)
JOBLENS_SECRET_KEY="replace-with-at-least-32-random-characters-secret-key"

# 4. Restore-on-sign-in switch (default off; unset or blank = off)
JOBLENS_SUPA_RESTORE=0
```

`JOBLENS_SUPA_RESTORE` (default **off**) is the only thing that turns restore-on-sign-in (section 7) on. The
`SUPABASE_*` variables and `JOBLENS_SECRET_KEY` alone do not: on EC2 the API and the `joblens-supa` worker read the
same env file, so the worker's credentials are present in the API too. With the flag off the OAuth callback builds no
Supabase remote and opens no connection. It accepts the usual boolean forms (`1`/`true`/`yes`/`on`). Set it only after
the go/no-go sequence in section 6 of the 2 Nov audit
(`.superpowers/sdd/2026-10-31-plan-a-accounts-supabase/audit-1102.md`) has passed. Until then leave it unset.

`/healthz` reports the Supabase state in its `supa` block: `configured` (key + sync DSN present), `restore` (this
flag), `enabled` (configured **and** the worker reported success in the last 30 minutes, i.e. sync is actually
running), plus `pending`, `oldest_age_s` and `last_ok_at` for the outbox. No secret or DSN appears there.
