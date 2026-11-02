# Supabase durable copy: runbook, worker, encryption, and CLI

Code: `joblens/supa/` (`config.py`, `crypto.py`, `migrate.py`, `pg.py`, `push.py`, `remote.py`, `restore.py`, `serialize.py`, `verify.py`, `worker.py`, `schema/0001_init.sql`, `schema/0002_sync_policies.sql`).
Local SQLite: migrations `0015_sync_outbox.sql`, `0016_sync_dead.sql`, `0017_sync_triggers_changed_only.sql`.
CLI: `joblens supa {migrate,run,push-once,backfill,requeue-dead,verify,restore}` in `joblens/cli.py`.
Tests: `tests/test_supa_config.py`, `tests/test_supa_crypto.py`, `tests/test_supa_remote.py`, `tests/test_supa_push.py`, `tests/test_supa_worker.py`, `tests/test_supa_restore.py`, `tests/test_supa_cli.py`, `tests/test_supa_schema_policies.py`, `tests/test_supa_upsert_many.py`, `tests/test_sync_outbox.py`; against real Supabase (`pytest -m supabase`, deselected by default): `tests/test_supa_pg.py`, `tests/test_supa_sync_role.py`.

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
3. **Row Level Security (RLS)**: RLS is enabled on all tables in schema `joblens`. The only policies are `joblens_sync_all ... FOR ALL TO joblens_sync USING (true) WITH CHECK (true)`, one per table (schema migration `0002_sync_policies.sql`, audit SA-4). Without them RLS default-denies the sync role (it is neither owner nor `BYPASSRLS`): every read returned 0 rows and every write failed. `anon` and `authenticated` have no policy, so the Supabase public API and client SDKs still get empty sets or 403.
4. **Role revocation**: Privileges on schema `joblens` are explicitly revoked from `anon` and `authenticated` roles.
5. **Least-privilege sync role**: `joblens_sync` (created `NOLOGIN` by schema migration 0002 if missing, then given `LOGIN` and its password by `ensure_sync_role`) gets `USAGE` on schema `joblens` and `SELECT, INSERT, UPDATE, DELETE` on the 7 data tables and `heartbeat` only (audit SA-18). It has no rights on `joblens.schema_version` (revoked if an older migrate granted it) and no default privileges on future tables. It cannot create tables, drop schemas, or access other databases. `joblens supa migrate` reports any connection or SQL failure by exception class name only (`error: supa migrate: connect failed: OperationalError`), never the DSN or a libpq message.
6. **Connection pooler**: The app connects via Supabase's IPv4 transaction/session pooler (`aws-0-<region>.pooler.supabase.com:5432`). The configuration module builds runtime DSNs without passing raw IPv6 bracketed hostnames to standard parsers.

---

## 4. Capture Mechanism (SQLite Triggers & Outbox)

Database changes are captured atomically using SQLite triggers (migration `0015_sync_outbox.sql`):

- **Table `sync_outbox`**: Records pending operations `(id, tbl, key, op, queued_at)`.
- **Trigger coverage**:
  - `users`: AFTER INSERT, UPDATE, DELETE (when `uid IS NOT NULL` and `id > 0`: the sentinel user 0 is never synced, audit SA-20). UPDATE only when a synced column changes (`uid`, `email`, `display_name`, `created_at`, `last_seen_at`; migration 0017, audit SA-15).
  - `identities`: AFTER INSERT, UPDATE, DELETE (key: `provider|subject`).
  - `identity_unlinks`: AFTER INSERT, UPDATE, DELETE (key: `provider|subject`).
  - `profiles`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`). UPDATE only when a synced column changes (`uid`, `user_id`, `resume_sha256`, `parser`, `llm_status`, `created_at`, `updated_at`, `resume_text`, `profile_json`, `preferences_json`), so a returning user's sign-in (a no-op `display_name` COALESCE and the `session_id` rebind) enqueues nothing.
  - `saved_jobs`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`).
  - `user_jobs`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL AND uid IS NOT NULL`).
  - `jobs` (private): AFTER UPDATE on private jobs (`owner_user_id > 0`), triggers an upsert on associated `user_jobs`.
  - `fit_reports`: AFTER INSERT, UPDATE, DELETE (when `user_id IS NOT NULL`).
- **Zero guest overhead**: `WHEN` clauses on all triggers prevent guest rows (`user_id IS NULL`) and public jobs from inserting into `sync_outbox`.
- **While sync is off** the triggers still fire and nothing drains the outbox. At first enable, empty it with `joblens supa backfill --reset` (section 6) instead of pushing that backlog.
- **Table `sync_attempts`** (migration 0016): failed attempts per outbox row; **table `sync_dead`**: outbox rows that failed 5 times while Supabase was reachable (section 5).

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
2. **Batch execution** (`joblens.supa.push.push_once`):
   - Fetches up to `batch` rows ordered by `id ASC` and coalesces operations on the same `(table, key)`, keeping the latest.
   - Applies them in one PostgreSQL transaction: user deletes (they cascade), then child deletes, then upserts in dependency order (`users`, `identities`, `identity_unlinks`, `profiles`, `saved_jobs`, `user_jobs`, `fit_reports`). Upserts are grouped per table: one `executemany` per table per batch (audit SA-21).
   - **Orphan children** (audit SA-6): a child row whose user is not upserted earlier in the same transaction first upserts its parent `users` row from the local snapshot. A child op queued ahead of its user's op (or with no user op at all) therefore lands on the first attempt.
   - Deletes processed rows from `sync_outbox` only after the remote transaction commits.
3. **One bad row never blocks the outbox** (audit SA-6): when the batch transaction fails, a heartbeat first probes Supabase. If the probe fails it is an outage: nothing is counted, the error is raised and the worker backs off (one probe, not one connect timeout per op). Otherwise each coalesced op is retried in a transaction of its own. Ops that commit leave the outbox. An op that fails with a row error gets one attempt counted in `sync_attempts`. The first connection-type failure (connect failed, `OperationalError`, `InterfaceError`, ...) stops the retries: the ops already committed leave the outbox, no attempt is counted for the rest, and the error is raised (outage). At **5** attempts (fixed) an op's outbox rows move to `sync_dead` (`id, tbl, key, op, queued_at, attempts, last_error` = exception class name, `dead_at`), and `/healthz` counts them as `supa.dead`. Because the worker backs off after every pass with a failed op (item 5), those 5 attempts take at least 5 + 10 + 20 + 40 s, so a systemic error (schema drift, lost grant) shows up in `/healthz` before it has drained the outbox into `sync_dead`. An attempt count follows the key: a new outbox row for the same `(table, key)` coalesced with a failing one inherits its count.
   - **Recovery** once the cause is fixed: `joblens supa requeue-dead` moves every `sync_dead` row back to the outbox, **deletes included**. Do not rely on `joblens supa backfill` for this: it only enqueues rows that still exist locally, so a dead-lettered delete (a deleted account, an unlinked identity) would never reach Supabase and the remote would keep that data.
4. **Adaptive sleep cadence**:
   - If pending outbox rows remain (`res["pending"] > 0`): sleeps 3 seconds before next batch.
   - If the outbox is fully drained: sleeps 15 seconds.
5. **Exponential backoff** `5s -> 10s -> 20s -> 40s -> 80s -> 160s -> 300s (max 5 minutes)` after a push that raised (Supabase unreachable) **and** after a pass in which any op failed while Supabase was reachable (`last_error = SyncOpFailed`). It resets after a pass with no failure. So at most one attempt per row is counted per backoff step.
6. **State in SQLite table `sync_state`** (exception class names only; secrets, passwords and DSNs are never logged):
   - `last_ok_at`: the last **real remote round trip that succeeded**: a push that committed rows, or a successful heartbeat (audit SA-14). An idle loop with an empty outbox makes no remote call and does not touch it.
   - `last_error_at`, `last_error`, `consecutive_errors`: push failures (`last_error = SyncOpFailed` when rows failed while Supabase was reachable).
   - `last_heartbeat_at`, `last_heartbeat_error_at`, `last_heartbeat_error`: the heartbeat on its own.
   - `worker_seen_at`: written on every loop (liveness). `backfill --reset` refuses while it is fresh.
7. **Health monitoring**: `/healthz` `supa` block: `enabled` (worker configured **and** `last_ok_at` within 30 minutes, so "sync reached Supabase recently"), `configured`, `restore`, `pending`, `oldest_age_s`, `last_ok_at`, `dead`.

### Free-plan pausing prevention heartbeat:
Supabase pauses free-tier projects that receive no query traffic for several days. To keep the project permanently active:
- The worker invokes `remote.heartbeat()` every 6 hours (`HEARTBEAT_INTERVAL_S = 21600.0`): one upsert of `joblens.heartbeat` (`id = 1, at = now()`).
- The heartbeat has its own try/except and its own schedule (audit SA-10). A failed heartbeat is retried after 5 minutes (`HEARTBEAT_RETRY_S`), and the push runs on every loop whatever the heartbeat did.

---

## 6. Operator CLI Commands

All commands are accessed via the `joblens supa` subcommand interface:

```
usage: joblens supa [-h] {migrate,run,push-once,backfill,requeue-dead,verify,restore} ...
```

The outputs below are real: they were produced by the CLI against an in-memory `FakeRemote` (no Supabase) with
2 signed-in users, 2 identities, 2 profiles, 4 saved jobs, 4 user jobs and 2 fit reports, plus one stale backlog op.
Only the uids differ from run to run.

### `joblens supa migrate`
Applies database migrations from `joblens/supa/schema/*.sql` to Supabase and provisions the application role.
- **Prerequisites**: Requires `SUPABASE_DB_URL` and `SUPABASE_DB_PASSWORD` (admin user `postgres.<ref>`). Run it on the Oracle VM: the admin password never goes to EC2.
- **Actions**:
  - Connects using `admin_dsn`.
  - Creates schema `joblens` and migration tracking table `joblens.schema_version`.
  - Executes pending SQL migrations in version order (`0001_init.sql`, `0002_sync_policies.sql`).
  - Gives the `joblens_sync` role `LOGIN` and the `SUPABASE_SYNC_PASSWORD` password.
  - Grants schema `USAGE` and DML on the data tables + `heartbeat` only (section 3).
- **Output** (plain text, not JSON; exit 0; on failure `error: supa migrate: <what> failed: <ExceptionClass>` on stderr, exit 1):
  ```
  $ joblens supa migrate
  supa migrate: applied 2 migrations; joblens_sync role configured
  ```
  A second run prints `applied 0 migrations`.

### `joblens supa run [--batch BATCH]`
Starts the long-running background sync worker.
- **Prerequisites**: `SUPABASE_DB_URL`, `SUPABASE_SYNC_PASSWORD`, and `JOBLENS_SECRET_KEY`.
- **Options**: `--batch <int>` (default 200).

### `joblens supa push-once [--batch BATCH]`
Processes a single batch of pending outbox rows and exits.
- Useful for verification scripts or debugging outbox queue processing. Don't run it while the worker runs.
- **Output** keys: `pushed` (rows upserted), `deleted` (remote deletes), `pending` (outbox rows left), `committed` (outbox rows removed after a remote commit), `failed` (ops that failed this call), `dead` (outbox rows moved to `sync_dead` this call). Exit 1 with a traceback naming only the exception class when Supabase is unreachable.
  ```
  $ joblens supa push-once --batch 10
  {"pushed": 10, "deleted": 0, "pending": 6, "committed": 10, "failed": 0, "dead": 0}
  $ joblens supa push-once
  {"pushed": 6, "deleted": 0, "pending": 0, "committed": 6, "failed": 0, "dead": 0}
  ```

### `joblens supa backfill [--reset]`
Scans local SQLite and enqueues an upsert for every signed-in user record into `sync_outbox`.
- Inspects `users`, `identities`, `identity_unlinks`, `profiles`, `saved_jobs`, `user_jobs`, and `fit_reports`. Skips guest rows and sentinel user 0. Runs in one transaction.
- `--reset` first empties `sync_outbox` (and nothing else: `sync_dead`, `sync_state` and the data stay) in the **same** transaction, then backfills. Use it at first enable, when Supabase holds nothing yet and the backlog queued while sync was off is obsolete. It refuses (exit 2, nothing changed) while the `joblens-supa` worker reported in the last 2 minutes (`sync_state` `worker_seen_at`, `last_ok_at`, `last_heartbeat_at` or `last_error_at`), so it cannot race a running worker.
  ```
  $ joblens supa backfill --reset
  {"reset": 17, "enqueued": 16}
  $ joblens supa backfill
  {"enqueued": 16}
  $ joblens supa backfill --reset      # worker running: exit 2
  error: the joblens-supa worker reported worker_seen_at less than 120 s ago; stop it first (systemctl stop joblens-supa) and retry
  ```

### `joblens supa requeue-dead`
Moves every row of `sync_dead` back to `sync_outbox` in one transaction, deletes included, and prints how many. Rows get new outbox ids (so they start with a fresh attempt budget) and keep their original `queued_at` (so `/healthz` `oldest_age_s` shows how long they have really waited). It only inserts outbox rows, like the sync triggers, so it is safe while the worker runs. Run it after fixing whatever `/healthz` `dead > 0` pointed at (`journalctl -u joblens-supa` shows the failing table and exception class).
  ```
  $ joblens supa requeue-dead
  {"requeued": 2}
  $ joblens supa requeue-dead
  {"requeued": 0}
  ```

### `joblens supa verify`
Audits consistency between the local SQLite database and remote Supabase.
- Prints per-table `{"local": n, "remote": m}` counts every time, ok or not (audit SA-13).
- Pulls remote rows, decrypts the `enc` column, and compares normalized SHA-256 hashes against local snapshots.
- Normalizes ISO timestamps across both databases to avoid false positives from timezone formatting.
- Exit 0 on `"status": "ok"`, exit 1 on `"status": "mismatch"` (with `discrepancies` per table).
  ```
  $ joblens supa verify
  {"status": "ok", "tables_verified": 7, "tables": {"users": {"local": 2, "remote": 2}, "identities": {"local": 2, "remote": 2}, "identity_unlinks": {"local": 0, "remote": 0}, "profiles": {"local": 2, "remote": 2}, "saved_jobs": {"local": 4, "remote": 4}, "user_jobs": {"local": 4, "remote": 4}, "fit_reports": {"local": 2, "remote": 2}}}
  $ joblens supa verify      # one saved job missing remotely: exit 1
  {"status": "mismatch", "tables_verified": 7, "tables": {"users": {"local": 2, "remote": 2}, "identities": {"local": 2, "remote": 2}, "identity_unlinks": {"local": 0, "remote": 0}, "profiles": {"local": 2, "remote": 2}, "saved_jobs": {"local": 4, "remote": 3}, "user_jobs": {"local": 4, "remote": 4}, "fit_reports": {"local": 2, "remote": 2}}, "discrepancies": {"saved_jobs": {"local_count": 4, "remote_count": 3, "missing_remote": ["9a1fc76bfa3b5214cbdf40c659f300e1"], "missing_local": [], "hash_mismatches": []}}}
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

### Enabling sync (runbook; audit 2 Nov section 6 C)

Only after the audit's code preconditions (section 6 A) and config preconditions (6 B: identical `JOBLENS_SECRET_KEY`
on every box, EC2 holds only `SUPABASE_DB_URL` + `SUPABASE_SYNC_PASSWORD`, `JOBLENS_REQUIRE_SECRET=1` for the worker,
one writer only). Run on EC2 after the DB copy, with `joblens-supa` stopped and `JOBLENS_SUPA_RESTORE` unset.

1. On the Oracle VM: `joblens supa migrate`. It must print
   `supa migrate: applied N migrations; joblens_sync role configured` (N >= 1 on a project that still lacks
   `0002_sync_policies.sql`; 0 if already applied). Then `pytest -m supabase`, which includes
   `tests/test_supa_sync_role.py` (upsert/select/delete/heartbeat **as `joblens_sync`**). It must pass.
2. Start from an empty outbox: `joblens supa backfill --reset`. It must print `{"reset": <backlog>, "enqueued": N}`,
   where N = users(id>0) + identities + identity_unlinks + profiles(user_id>0) + saved_jobs(user_id>0) +
   user_jobs(user_id>0) + fit_reports(user_id>0). Exit 2 means the worker is still running: stop it.
3. `joblens supa push-once` must exit 0 and print
   `{"pushed": >0, "deleted": 0, "pending": <N - batch, or 0>, "committed": >0, "failed": 0, "dead": 0}`.
   Then `systemctl enable --now joblens-supa`.
4. Wait until `/healthz` shows `"supa": {"enabled": true, ..., "pending": 0, "oldest_age_s": null,
   "last_ok_at": "<within the last minute>", "dead": 0}`. `journalctl -u joblens-supa` must show no
   `sync push failed` / `sync op failed`, and `sync_state` must have `consecutive_errors = 0`.
5. `joblens supa verify` must exit 0 with `"status": "ok"`, and every `tables.<t>.local` and `.remote` must equal
   step 2's figures. Any `mismatch` (or `dead > 0`) means stop and switch the worker off.
6. Restore drill on a scratch DB, never the live one: `JOBLENS_DB_PATH=/tmp/jl-drill.db joblens supa restore --all`
   must print `{"users": U, "restored_records": R}` with U = local users with id>0, then
   `JOBLENS_DB_PATH=/tmp/jl-drill.db joblens supa verify` must print `"status": "ok"`. No worker may run against it.
7. Only after steps 1-6 pass and the restore fixes (audit A.5-A.9) are deployed, set `JOBLENS_SUPA_RESTORE=1` for
   `joblens-api`.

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
running), plus `pending`, `oldest_age_s` and `last_ok_at` for the outbox, and `dead` (rows in `sync_dead`). No
secret or DSN appears there. `last_ok_at` only moves on a real successful round trip to Supabase (section 5), so
`enabled: true` means "sync reached Supabase in the last 30 minutes".
