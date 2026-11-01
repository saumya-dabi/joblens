# Plan A: accounts that persist (multi-device, linking, sliding sessions) + Supabase durable copy

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a signed-in user's data survives anything that happens to the app server and follows them to every device,
with an encrypted, continuously updated copy in Supabase that can restore it.

**Architecture:** SQLite stays the live store. Ownership of signed-in data moves from the session to the user. SQLite
triggers write every change to user-owned rows into a local `sync_outbox`; a separate worker (`joblens supa run`)
pushes the outbox to a Supabase Postgres schema `joblens` through a small `Remote` interface, encrypting sensitive
fields with a key derived from `JOBLENS_SECRET_KEY`. Restore pulls a user's bundle back by sign-in identity.

**Tech stack:** Python 3.12, FastAPI, sqlite3, `psycopg[binary]>=3.2` (new), `cryptography` (Fernet, HKDF), pytest.

**Spec:** `docs/superpowers/specs/2026-10-31-joblens-aws-supabase-redesign-design.md` (sections 2, 6, 7).

## Global constraints

- Work in `/home/opc/projects/joblens` (terminal `workdir=` that path; the default cwd may be broken). Run `unset
  JOBLENS_DB_PATH` before anything that could touch `data/joblens.db`; tests use tmp DBs only.
- Never print or log a secret value (`SUPABASE_*`, `JOBLENS_SECRET_KEY`, tokens). Logs carry key names only.
- `ruff format` + `ruff check --fix` only on files you own (other agents work in the repo in parallel).
- Every change ships with tests; `make check` must stay green (currently 1,092 passed). Never weaken an existing test.
- Do not restart `joblens-api` or touch systemd units; the operator deploys.
- Logging `extra` keys must not be `created`, `name`, `msg` (reserved LogRecord attributes).
- Guest data never leaves the server. Guests keep 24-hour retention and session ownership.
- Encrypted with the Supabase box: resume text, profile JSON, preferences, saved-job notes and job snapshots, private
  job snapshots, user-job external refs, every fit-report text field. Plaintext in Supabase: uids, emails, display
  names, providers, statuses, timestamps, hashes.
- Supabase objects live in schema `joblens` only; RLS enabled on every table with no policies; schema not exposed to
  the Data API; the app connects as role `joblens_sync`.

## Review focus

1. Supabase unreachable or paused for hours: the site is unaffected, the outbox grows, and on recovery every change
   lands once, in order (an update after a delete must not resurrect a row). Owned by Task A8 tests.
2. A user deletes their account while their rows are queued: the remote ends with zero rows for that user. Task A8.
3. Two devices of one user act at once (save on one, re-upload on the other): both see the same latest profile and
   saves; no 404s. Task A2.
4. `JOBLENS_SECRET_KEY` missing or short: the worker refuses to start and nothing is pushed in plaintext; the API
   still serves. Task A7.
5. Restore when Supabase is down at sign-in: sign-in still succeeds locally; the conflict is logged, not crashed on.
   Task A10.

---

### Task A1: Local schema for continuity (migration 0013)

**Files:**
- Create: `joblens/migrations/0013_user_continuity.sql`
- Test: `tests/test_migration_0013.py`

**Interfaces:**
- Produces: `users.uid TEXT UNIQUE NOT NULL` (32 lowercase hex chars), `users.last_seen_at TEXT`, `users.prev_seen_at
  TEXT`; `uid TEXT UNIQUE` on `profiles`, `saved_jobs`, `user_jobs`, `fit_reports` gets `user_id INTEGER REFERENCES
  users(id) ON DELETE CASCADE` and `session_id` becomes nullable (`ON DELETE SET NULL`), with
  `CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)`; index `fit_reports(user_id, job_id)`. New rows get uids
  from column defaults `lower(hex(randomblob(16)))` where SQLite allows it, otherwise from INSERT triggers that set a
  uid when NEW.uid IS NULL.

- [ ] **Step 1: Write failing tests** `test_fresh_db_has_continuity_columns`,
  `test_existing_rows_get_unique_uids` (build a DB at version 12 with 3 users, 2 profiles, 2 saved jobs, 1 user job,
  2 fit reports, then migrate: every uid is non-null, 32 hex chars, unique per table),
  `test_fit_reports_rebuilt_without_losing_rows_or_trigger` (rows equal before/after; deleting a report still drops
  its llm_cache keys via `fit_reports_drop_llm_cache`), `test_new_rows_get_uids` (plain INSERTs without uid get one),
  `test_fit_report_needs_session_or_user` (both NULL -> IntegrityError).
- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_migration_0013.py -q` -> FAIL.
- [ ] **Step 3: Write the migration.** `fit_reports` needs a table rebuild (new table, copy, drop, rename, recreate
  the trigger and indexes from 0012). `ALTER TABLE ... ADD COLUMN` cannot take a non-constant default, so add `uid`
  nullable, backfill with `UPDATE ... SET uid = lower(hex(randomblob(16)))`, add `CREATE UNIQUE INDEX`, and add
  AFTER INSERT triggers `<table>_uid` that fill a missing uid.
- [ ] **Step 4:** run the new tests and `make check` -> PASS.
- [ ] **Step 5: Commit** `git commit -m "accounts: migration 0013 (uids, last seen, fit reports owned by user)"`

### Task A2: Signed-in ownership by user, not session (two devices at once)

**Files:**
- Modify: `joblens/profile/store.py` (`get_profile_row`, `update_preferences`, `update_profile_fields`,
  `insert_profile`), `joblens/web/router.py` (`_latest_profile_id` -> delegate), `joblens/web/fit.py` (`_profile_row`,
  `_owns`), `joblens/match/jdfit/report.py` (`create`, `latest_for_job`, `purge_old`), `joblens/auth/store.py`
  (`_move_guest_data`, `sign_in`, `sign_out`, `delete_user_data`), `docs/accounts.md` (remove the "known v1 limit")
- Test: `tests/test_multi_device.py`

**Interfaces:**
- Produces in `joblens/profile/store.py`:
  - `owned_where(session_id: str, alias: str = "") -> tuple[str, tuple[str, str]]`: SQL predicate "row's
    session_id = sid OR (row's user_id IS NOT NULL AND user_id = the session's user)".
  - `latest_profile_id(conn, session_id: str) -> int | None`.
  - `insert_profile(...)` unchanged signature; for a signed-in session it replaces ALL of the user's profiles.
- Produces in `joblens/match/jdfit/report.py`: `create(conn, *, session_id, user_id: int | None = None, ...)`,
  `owns(conn, rep: dict, session_id: str | None) -> bool`, `latest_for_job(conn, session_id, job_id)` (session or
  its user), `purge_old` deletes only guest reports (`user_id IS NULL`).
- `fit.py` passes the session's user id to `report.create` and uses `report.owns`.

- [ ] **Step 1: Write failing tests** in `tests/test_multi_device.py` using TestClient + fake Google provider (pattern
  from `tests/test_auth.py`): `test_two_devices_both_get_the_feed` (device A uploads, signs in; device B signs in as
  the same user; both `GET /api/feed/{pid}` -> 200 and `/p/{pid}/feed` -> 200),
  `test_sign_out_on_one_device_keeps_the_other`, `test_reupload_on_one_device_replaces_for_both` (B uploads ->
  A's `latest_profile_id` is B's new id; old id -> 404 on both), `test_other_user_and_guests_get_404`,
  `test_signed_in_fit_report_survives_sign_out_and_shows_on_other_device`,
  `test_guest_fit_report_moves_to_user_on_sign_in`, `test_purge_keeps_signed_in_reports`,
  `test_delete_user_removes_fit_reports` (count reported as `fit_reports`).
- [ ] **Step 2:** run -> FAIL.
- [ ] **Step 3: Implement.** Use `owned_where` everywhere a profile is looked up by session (the grep
  `session_id = ?` in profile/store.py, router.py, fit.py lists the sites). `sign_in` no longer needs to move
  profiles' `session_id` (keep the move harmless). `_move_guest_data` moves fit reports (`user_id = uid, session_id =
  new_sid`). `sign_out` sets `session_id = NULL` on the user's fit reports for that session.
- [ ] **Step 4:** run the new tests + `make check` -> PASS.
- [ ] **Step 5: Commit** `git commit -m "accounts: signed-in data owned by the user on every device (DR-020)"`

### Task A3: Sliding sessions and last-seen

**Files:**
- Modify: `joblens/auth/store.py`, `joblens/main.py` (one middleware), `joblens/auth/api.py` (`_set_session_cookie`
  reuse)
- Test: `tests/test_session_touch.py`

**Interfaces:**
- Produces `touch(conn, session_id: str, now: datetime | None = None) -> Touch` in `joblens/auth/store.py`, where
  `Touch` is a dataclass `(user_id: int | None, renewed: bool, new_visit: bool)`. Rules: guests -> no write.
  Signed-in: if `expires_at - now < 15 days` set `expires_at = now + 30 days` (renewed). `users.last_seen_at`
  written at most once per hour per user; when the previous `last_seen_at` is more than 6 hours old, first copy it to
  `prev_seen_at` (new_visit). An in-process throttle (dict keyed by session id, 60 s) avoids a DB read per request.
- Middleware: on a response for a signed-in session with `renewed`, re-set `jl_sid` with Max-Age 30 days.
- Produces `prev_seen(conn, uid: int) -> str | None` for Plan C ("new since your last visit").

- [ ] **Step 1: Failing tests:** `test_session_renewed_when_under_15_days`, `test_session_not_renewed_when_fresh`,
  `test_guest_session_never_written`, `test_cookie_reset_on_renewal` (TestClient: Set-Cookie with Max-Age=2592000),
  `test_last_seen_throttled_to_hourly`, `test_prev_seen_moves_after_6h_gap`, `test_touch_tolerates_locked_db`
  (a write lock held by another connection -> request still 200, touch skipped).
- [ ] **Step 2:** FAIL. **Step 3:** implement (writes use a short busy timeout and swallow `sqlite3.OperationalError`
  with a debug log). **Step 4:** PASS + `make check`. **Step 5:** commit `accounts: sliding 30-day sessions, last seen`.

### Task A4: Link and unlink sign-in methods

**Files:**
- Modify: `joblens/auth/store.py`, `joblens/auth/api.py`
- Test: `tests/test_link_identity.py`

**Interfaces:**
- `link_identity(conn, uid: int, ident: Identity) -> str` returns `"linked"` or `"already"`; raises
  `IdentityTaken` when the identity belongs to another user. Fills `users.email` from a verified Google/LinkedIn
  email when the user has none and no other user has it.
- `unlink_identity(conn, uid: int, provider: str) -> bool`; raises `LastIdentity` when it is the user's only
  identity; unlinking Google also deletes the Gmail grant (`tokens` revoke best-effort as `gmail_disconnect` does).
- `GET /auth/login/{provider}?link=1`: requires a signed-in session (guest -> 303 to `/connect` with the normal
  sign-in buttons); the signed state cookie carries `"l": uid`. Callback in link mode verifies the session's user
  still equals `l`, calls `link_identity`, keeps the current session, 303 to `next` (default `/account`), error pages:
  "That {Provider} account is already linked to another JobLens account." / "You can't remove your only sign-in
  method." `POST /auth/unlink/{provider}` (CSRF origin check already global) -> 303 `/account` or JSON.

- [ ] **Step 1: Failing tests:** `test_link_github_to_google_user`, `test_link_refuses_identity_of_other_user`,
  `test_link_same_identity_is_noop`, `test_link_requires_signed_in_session`, `test_link_state_uid_mismatch_rejected`
  (sign out and sign in as someone else between login and callback), `test_unlink_refuses_last_method`,
  `test_unlink_google_drops_gmail_grant`, `test_linked_identity_signs_into_same_user` (later plain sign-in with the
  linked GitHub lands on the same uid).
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + `make check`. **Step 5:** commit
  `accounts: link and unlink sign-in methods (DR-021)`.

### Task A5: Supabase config, crypto box and the Remote interface

**Files:**
- Create: `joblens/supa/__init__.py`, `joblens/supa/config.py`, `joblens/supa/crypto.py`, `joblens/supa/remote.py`
- Modify: `requirements.txt` (`psycopg[binary]>=3.2`), `joblens/config.py` (settings fields, all optional)
- Test: `tests/test_supa_config.py`, `tests/test_supa_crypto.py`

**Interfaces:**
- `config.admin_dsn(env: Mapping[str, str]) -> str | None` from `SUPABASE_DB_URL` (contains the literal
  `[YOUR-PASSWORD]`) + `SUPABASE_DB_PASSWORD` (inserted with `urllib.parse.quote(pw, safe="")`; do NOT parse the raw
  URL with `urlsplit`, the brackets read as IPv6). `config.sync_dsn(env) -> str | None` = same host/port/db with user
  `joblens_sync.<project_ref>` (project ref = the part after `postgres.` in the admin user) and
  `SUPABASE_SYNC_PASSWORD`. Settings: `supabase_db_url`, `supabase_db_password`, `supabase_sync_password` (SecretStr).
- `crypto.box(settings) -> Fernet | None` (HKDF-SHA256 over `JOBLENS_SECRET_KEY`, info `b"joblens-supabase-v1"`,
  None when the secret is missing or < 32 chars); `seal(box, value: Any) -> str` (JSON then Fernet);
  `unseal(box, token: str) -> Any`.
- `remote.Remote` Protocol: `upsert(table: str, row: dict) -> None`, `delete(table: str, key: dict) -> None`,
  `delete_user(user_uid: str) -> None`, `user_bundle_by_identity(provider: str, subject: str) -> dict | None`,
  `all_user_uids() -> list[str]`, `user_bundle(user_uid: str) -> dict | None`, `heartbeat() -> None`,
  `transaction() -> ContextManager`. `remote.FakeRemote` (dict-backed, honours the same cascade rules) for unit tests.

- [ ] **Step 1: Failing tests:** DSN building with special characters in the password (`@`, `/`, `#`, `%`), missing
  pieces -> None, sync user derivation; crypto round trip, wrong key fails, missing/short secret -> None, sealed text
  never contains the plaintext.
- [ ] **Step 2:** FAIL. **Step 3:** implement; `pip install -r requirements.txt` into `.venv`. **Step 4:** PASS +
  `make check` (pip-audit stays clean). **Step 5:** commit `supa: config, crypto box, Remote interface`.

### Task A6: Supabase schema, role and Postgres Remote

**Files:**
- Create: `joblens/supa/schema/0001_init.sql`, `joblens/supa/migrate.py`, `joblens/supa/pg.py` (`PgRemote`)
- Modify: `joblens/cli.py` (`joblens supa migrate`)
- Test: `tests/test_supa_pg.py` (marked `supabase`; skipped unless `SUPABASE_DB_URL` and `SUPABASE_DB_PASSWORD` are
  set; runs every statement inside a throwaway schema `joblens_test_<8 hex>` that it drops afterwards)

**Interfaces:**
- Remote tables (schema `joblens`): `users(uid text pk, email text, display_name text, created_at timestamptz,
  last_seen_at timestamptz, updated_at timestamptz default now())`; `identities(provider text, subject text,
  user_uid text references users on delete cascade, primary key(provider, subject))`; `profiles(uid text pk, user_uid
  fk cascade, resume_sha256 text, parser text, llm_status text, created_at, updated_at, enc text not null)`;
  `saved_jobs(uid pk, user_uid fk cascade, status text, updated_at, enc text not null)`; `user_jobs(uid pk, user_uid fk
  cascade, via text, platform text, added_at, enc text not null)`; `fit_reports(id text pk, user_uid fk cascade, status
  text, created_at, finished_at, enc text not null)`; `heartbeat(id int pk check (id = 1), at timestamptz)`;
  `schema_version(version int pk, applied_at timestamptz)`. RLS enabled on all; `revoke all ... from anon,
  authenticated`; role `joblens_sync` (LOGIN, password from the CLI) with USAGE on schema and
  SELECT/INSERT/UPDATE/DELETE on its tables only.
- `migrate.apply(admin_conn, schema: str = "joblens") -> list[int]`; `joblens supa migrate` generates the
  `joblens_sync` password on first run (`secrets.token_urlsafe(32)`), sets it, and appends `SUPABASE_SYNC_PASSWORD`
  to `~/.hermes/.env` (0600, names-only output). Re-running is a no-op.
- `pg.PgRemote(dsn: str, schema: str = "joblens")` implements `Remote` with psycopg 3 (autocommit off, statement
  timeout 15 s, `prepare_threshold=None` for the pooler). `user_bundle_by_identity` returns everything for one user
  in ONE round trip (JSON aggregation), because the database is 132 ms away.

- [ ] **Step 1: Failing tests** (integration): `test_schema_applies_and_is_idempotent`,
  `test_rls_on_every_table`, `test_sync_role_cannot_touch_public_or_auth`, `test_round_trip_user_bundle`,
  `test_delete_user_cascades`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** `pytest -m supabase -q` PASS, `make check` PASS (marker
  registered in pyproject so the default run skips them). **Step 5:** commit `supa: schema, sync role, PgRemote`.
- [ ] **Step 6 (operator):** run `joblens supa migrate` against the real project; confirm `SUPABASE_SYNC_PASSWORD`
  was added (name only).

### Task A7: Outbox triggers and the push

**Files:**
- Create: `joblens/migrations/0015_sync_outbox.sql (0014 = identity_unlinks, A4 fix, ruling RA4-I1; also sync the identity_unlinks table)`, `joblens/supa/serialize.py`, `joblens/supa/push.py`
- Test: `tests/test_sync_outbox.py`, `tests/test_supa_push.py`

**Interfaces:**
- Local `sync_outbox(id INTEGER PRIMARY KEY, tbl TEXT NOT NULL, key TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN
  ('upsert','delete')), queued_at TEXT NOT NULL)`, `sync_state(k TEXT PRIMARY KEY, v TEXT)`. Triggers on INSERT,
  UPDATE, DELETE of `users` (key uid), `identities` (key `provider|subject`, upsert also carries the user), `profiles`,
  `saved_jobs`, `user_jobs` (key uid; only when `user_id IS NOT NULL`, including rows that just became signed-in),
  `jobs` (only `owner_user_id > 0`; enqueues an upsert of every `user_jobs` row linked to that job), `fit_reports`
  (key id; only `user_id IS NOT NULL`). A row that moves from a user to NULL (sign-out detaches session only, never
  user) needs no case. Guest rows and public jobs enqueue nothing.
- `serialize.snapshot(conn, tbl: str, key: str, box: Fernet) -> dict | None` builds the remote row (None = the row is
  gone -> delete). Saved-job snapshot includes `{title, company, location, apply_url, source_keys: [[source_id,
  external_id], ...], job_closed}`.
- `push.push_once(local, remote: Remote, box: Fernet, batch: int = 200) -> dict` (`{"pushed", "deleted",
  "pending"}`): read up to `batch` outbox rows ordered by id, coalesce by (tbl, key) keeping the LAST op, re-read the
  current local row for upserts, apply all in one remote transaction (users before children; deletes of users via
  `delete_user`), then delete exactly the processed outbox ids. Any remote error -> raise; nothing deleted.

- [ ] **Step 1: Failing tests:** one test per table for insert/update/delete enqueueing; `test_guest_rows_enqueue_
  nothing`; `test_public_job_updates_enqueue_nothing` (1,000 updates of public jobs -> 0 outbox rows);
  `test_sign_in_upgrade_enqueues_moved_rows`; push tests with `FakeRemote`: create/update/delete,
  `test_coalesces_repeated_updates`, `test_delete_after_update_does_not_resurrect`,
  `test_user_delete_removes_everything_remote`, `test_remote_error_keeps_outbox`,
  `test_rows_added_during_push_stay_queued`, `test_sealed_fields_not_plaintext`, `test_large_unicode_text_round_trips`
  (20,000-char JD with Devanagari and emoji).
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + `make check`. **Step 5:** commit
  `supa: outbox triggers and push`.

### Task A8: The sync worker, health and backfill/verify

**Files:**
- Create: `joblens/supa/worker.py`, `joblens/supa/verify.py`
- Modify: `joblens/cli.py` (`joblens supa run|push-once|backfill|verify`), `joblens/health.py` (add `supa` block)
- Test: `tests/test_supa_worker.py`, `tests/test_supa_verify.py`

**Interfaces:**
- `worker.run(settings, stop: threading.Event, remote_factory: Callable[[], Remote] | None = None) -> None`: refuses
  to start (exit 2, clear log line) when `crypto.box` is None or the sync DSN is missing; loop: `push_once` every 3 s
  while pending, else every 15 s; on error exponential backoff 5 s -> 5 min; heartbeat every 6 h; writes
  `sync_state`: `last_ok_at`, `last_error_at`, `last_error` (class name only), `consecutive_errors`.
- `/healthz` adds `"supa": {"enabled": bool, "pending": int, "oldest_age_s": int | null, "last_ok_at": str | null}`
  (no other data). The uptime check must not fail on a stale supa block.
- `joblens supa backfill` enqueues every user-owned row; `joblens supa verify` prints per-table local/remote counts
  and mismatched keys (content hash of the decrypted snapshot vs the local snapshot); exit 1 on mismatch.

- [ ] **Step 1: Failing tests:** worker refuses without secret; backoff sequence; heartbeat cadence (fake clock);
  health block shape; backfill enqueues all signed-in rows and no guest rows; verify detects a changed remote row.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + `make check`. **Step 5:** commit
  `supa: worker, health, backfill and verify`.

### Task A9: Restore

**Files:**
- Create: `joblens/supa/restore.py`
- Modify: `joblens/auth/api.py` (callback, before `store.sign_in`), `joblens/cli.py` (`joblens supa restore
  --all | --uid UID`)
- Test: `tests/test_supa_restore.py`

**Interfaces:**
- `restore.import_bundle(local, bundle: dict, box: Fernet) -> int` inserts the user (same uid), identities,
  profiles (session_id NULL), saved jobs (re-linked to a local job by `source_keys` via `job_sources`; when none
  matches, a private closed placeholder job `owner_user_id = uid`, `closed_at = now`, fingerprint
  `restored:<uid>:<saved uid>`), user jobs and private jobs, fit reports. Idempotent (rows whose uid exists are
  skipped). Runs with the outbox triggers' writes allowed (re-pushing identical rows is harmless).
- `restore.maybe_restore_on_sign_in(local, remote_factory, box, provider, subject, timeout_s: float = 6.0) -> int |
  None`: only when no local identity matches; Supabase errors or timeout -> log `restore_skipped` and return None
  (sign-in continues and creates a new local user; the push of a conflicting identity later logs
  `identity_conflict` and skips that row instead of failing the batch).
- `restore_all(local, remote, box) -> dict` for a rebuilt server (run before opening traffic).

- [ ] **Step 1: Failing tests:** sign-in of a user known only remotely restores profile, saves (one re-linked, one
  placeholder), private job, fit report, and lands in their feed; restore idempotent; Supabase down -> sign-in OK,
  new user; push of the conflicting identity logs and continues; `restore_all` on an empty DB rebuilds N users.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + `make check`. **Step 5:** commit
  `supa: restore on sign-in and restore-all`.

### Task A10: Docs and decisions

**Files:**
- Modify: `docs/accounts.md` (multi-device, linking, sliding sessions), `docs/DECISIONS.md` (DR-019 Supabase durable
  copy, DR-020 user ownership, DR-021 linking), `README.md` (architecture line)
- Create: `docs/supabase.md` (what is copied and encrypted, the worker, backfill/verify/restore runbook, key-loss
  warning, free-plan pausing heartbeat)

- [ ] **Step 1:** write the docs from the code as built (commands copied from `--help`).
- [ ] **Step 2:** `make check` PASS. **Step 3:** commit `docs: accounts, Supabase copy, DR-019..021`.

## Execution notes

- Order: A1 -> A2 -> A3 -> A4 can run while A5 -> A6 -> A7 -> A8 -> A9 run (separate files except
  `joblens/auth/api.py`, touched by A4 then A9: run A9 after A4). A10 last.
- The live DB migrates when the API restarts (lifespan). The operator restarts after A1 and after A7 lands, then runs
  `joblens supa migrate`, `joblens supa backfill`, starts `joblens supa run` as a service (`deploy/systemd/
  joblens-supa.service`, written by the operator in Plan B) and runs `joblens supa verify`.
