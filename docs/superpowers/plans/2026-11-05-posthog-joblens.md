# JobLens PostHog Analytics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** JobLens sends privacy-safe, server-side product analytics to PostHog project 712125, with no PostHog script on its pages.

**Architecture:** A new package `joblens/analytics/` wraps the PostHog Python SDK, which queues events without blocking; the client is created only in the web app's lifespan. Handlers emit request-time events. Background workers bind the owner's id through a contextvar. A middleware sends `$pageview` for full HTML pages, and a same-origin beacon (`POST /api/ux`) carries the four actions only the browser sees. Ids are opaque: `v_` for a visitor (in-memory daily key), `g_` for a guest session (HMAC of the session id), `u_` for an account (`users.uid`).

**Tech Stack:** Python 3.12 on EC2 and 3.14 on the VM, FastAPI 0.162 / Starlette 1.10, `posthog>=7.83,<8`, SQLite, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-05-posthog-analytics-design.md` (sections 5, 5.1, 6.1, 7, 8, 10).

## Global Constraints

- Work only in `/home/opc/projects/joblens-wt/posthog` (branch `posthog`). Never edit `/home/opc/projects/joblens` and never `pip install -e` from the worktree.
- Tests: `unset JOBLENS_DB_PATH JOBLENS_ORIGIN_KEY JOBLENS_READ_ONLY; PYTHONPATH=$PWD /home/opc/projects/joblens/.venv/bin/python -m pytest <files> -q`.
- Run `ruff format` and `ruff check --fix` only on files you touched. No shell heredocs, and commit WIP every 15 minutes.
- Event names and properties are exactly as in spec §6.1. Every event carries `app: "joblens"`, `release`, `signed_in`, `is_demo` and `internal`.
- Never send:
  - an email or name, resume text, JD text, note text, or a pasted or apply URL;
  - OAuth data, a `/fit/{rid}` token or a raw query string.
- Never send `$identify`, `$create_alias` or `$merge_dangerously`.
- `distinct_id` is `v_<16 hex>`, `g_<20 hex>` or `u_<users.uid>`. Events for `v_` and `g_` set `$process_person_profile: false`.
- Request events set `$ip` (from `joblens.main.client_ip`) and `$raw_user_agent`. Background events set `$geoip_disable: true`.
- Analytics never raises into a handler, never blocks a request, and the shutdown flush takes at most 3 s. The client exists only between the lifespan's start and end.
- The CSP and the no-inline-script rule stay unchanged: `tests/test_security_http.py` passes without being edited.
- Settings (env):
  - `JOBLENS_POSTHOG_TOKEN`, `JOBLENS_POSTHOG_HOST` (default `https://us.i.posthog.com`), `JOBLENS_ANALYTICS` (default true);
  - `JOBLENS_POSTHOG_DELETE_KEY`, `JOBLENS_POSTHOG_PROJECT_ID` (default 712125);
  - `JOBLENS_INTERNAL_IPS` (default `80.225.247.159`), `JOBLENS_INTERNAL_EMAILS` (default empty).
- Commits: the author is Saumya Dabi (repo config), and subjects start `posthog Bn:`.

## Review Focus

1. **User content in free text.** A resume line, JD text or email must not slip out through an exception message, a referrer, a 404 path or a log path. B2 and B5 pin this with sentinel strings.
2. **PostHog down or slow** (DNS failure, 5xx, a capture that blocks). Requests must still answer normally and on time. B1 pins this.
3. **Bot and headless QA traffic** (HeadlessChrome, Lighthouse, Playwright, link previews) must not count as visitors. B2 pins this.
4. **Account deletion while PostHog is down for a day.** The delete must still happen later and never be lost. B4 pins this.
5. **Midnight UTC during a guest visit.** The `g_` id stays the same; the `v_` id changes, as documented. B1 pins this.

---

### Task B1: Analytics core (settings, client, identity, test recorder)

**Files:**
- Create: `joblens/analytics/__init__.py`, `joblens/analytics/client.py`, `joblens/analytics/identity.py`, `joblens/analytics/testing.py`
- Modify: `joblens/config.py` (7 fields), `joblens/main.py` (lifespan init/shutdown), `requirements.txt` + `pyproject.toml` (`posthog>=7.83,<8`), `joblens/ops/envsync.py` (`COPY` += `JOBLENS_POSTHOG_TOKEN`, `JOBLENS_POSTHOG_DELETE_KEY`, `JOBLENS_INTERNAL_EMAILS`), `tests/conftest.py` (`ISOLATED_ENV` += all 7 names; fixture `ph_events`), `tests/test_envpush.py` (pinned allow-list += those 3)
- Test: `tests/test_analytics_core.py`

**Interfaces (produced, used by every later task):**
- `analytics.init(settings: Settings) -> None`. Creates `posthog.Posthog(token, host=…, disable_geoip=False, before_send=client.scrub, max_queue_size=10000)` only when a token is set and `JOBLENS_ANALYTICS` is on; otherwise `track` does nothing.
- `analytics.shutdown(timeout_s: float = 3.0) -> None`.
- `analytics.enabled() -> bool`.
- `analytics.use(client) -> None`, for tests only.
- `analytics.track(event: str, *, request: Request | None = None, distinct_id: str | None = None, props: Mapping | None = None, set_props: Mapping | None = None, set_once: Mapping | None = None) -> None`. Never raises.
  - Fills in the common properties.
  - With `request`: `$ip`, `$raw_user_agent`, `$session_id`, and the distinct id from `identity.for_request`.
  - Without one: the bound contextvar id, else `"joblens-server"` (personless, `$geoip_disable: true`).
- `analytics.bind(distinct_id: str | None) -> ContextManager[None]`, a contextvar for background threads.
- `analytics.forget(distinct_id: str) -> None`. Adds the id to an in-memory deny set; later events for it are dropped.
- `identity.visitor_id(ip: str | None, ua: str, *, now=None) -> str`: `"v_" + hmac(day_key(now), ip+"|"+ua)[:16]`. `day_key` is 32 random bytes per UTC day, held only in memory; at most today's and yesterday's keys are kept.
- `identity.guest_id(sid: str) -> str`: `"g_" + hmac(K, b"g|"+sid)[:20]`, where `K = hmac(JOBLENS_SECRET_KEY, b"joblens-analytics-v1")`. Without a secret key, K is a process-random fallback.
- `identity.user_id(uid_hex: str) -> str`: `"u_" + uid_hex`.
- `identity.for_session(conn, sid: str | None) -> str | None`. One query: `SELECT s.user_id, u.uid FROM sessions s LEFT JOIN users u ON u.id = s.user_id WHERE s.id = ?`.
- `identity.for_profile(conn, profile_id: int) -> str | None`. Same idea, starting from `profiles.session_id` / `profiles.user_id`.
- `identity.for_request(request) -> str`. Uses `request.state.analytics_id` when a handler set it, else the session cookie, else `visitor_id`.
- `identity.session_id(request) -> str`. A UUIDv7 kept per `visitor_id` fingerprint and rotated after 30 idle minutes. Python 3.12 has no `uuid.uuid7`, so write a tiny one. Bounded at 50,000 entries.
- `testing.Recorder`: `.events: list[dict]` (keys `event`, `distinct_id`, `properties`) plus `.by(name) -> list[dict]`. It runs `client.scrub` exactly as the real client would.
- `client.scrub(msg: dict) -> dict | None`:
  - drops property keys in `DENY_KEYS = {email, name, display_name, resume, resume_text, text, jd, jd_text, note, notes, url, source_url, apply_url, token, rid, report, prompt, output}`;
  - drops any non-`$` string value that contains `@` or `/fit/`, or is longer than 120 characters;
  - returns `None` for ids in the deny set.

- [ ] **Step 1: Write failing tests** in `tests/test_analytics_core.py`:
  - `test_track_is_silent_without_a_token`: `analytics.track("x")` returns None and nothing is recorded.
  - `test_track_never_raises_when_the_client_raises`: a client whose `capture` raises; `track` returns None.
  - `test_common_properties`: properties include `app == "joblens"`, `release`, `signed_in is False`, `is_demo is False`, and `internal is True` only for ip `80.225.247.159`.
  - `test_scrub_drops_denied_keys_and_content_values`: email / `/fit/` / 121-character values are dropped; `$raw_user_agent` (250 characters) is kept.
  - `test_guest_id_is_stable_and_never_the_raw_sid`: same sid gives the same id, a different sid gives a different id, the raw sid never appears, and the id matches `^g_[0-9a-f]{20}$`.
  - `test_visitor_id_changes_with_the_utc_day_and_only_two_keys_are_kept`.
  - `test_session_id_reused_within_30_minutes_then_rotated` (fake clock).
  - `test_forget_drops_later_events`.
  - `test_cli_import_never_creates_a_client`: run `joblens.cli.main(["stats"])` on a temp DB, then `analytics.enabled() is False`.
- [ ] **Step 2: Run them**: `… -m pytest tests/test_analytics_core.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.**
  - Settings fields go in `joblens/config.py` with the env names above.
  - `analytics.init` is called after `migrate` in the lifespan, and `analytics.shutdown()` before `conn.close()`.
  - The `ph_events` fixture yields a `Recorder` installed with `analytics.use`, then uninstalls it.
- [ ] **Step 4: Run** `tests/test_analytics_core.py tests/test_envpush.py tests/test_ops.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B1: analytics core (settings, client, opaque ids, recorder)`.

### Task B2: Pageviews

**Files:**
- Create: `joblens/analytics/web.py`
- Modify: `joblens/main.py` (call `install_pageviews(app)` next to `request_context`), `joblens/web/router.py::render` (when `analytics.enabled()`: `request.state.analytics_id = identity.for_session(conn, sid)`)
- Test: `tests/test_analytics_pageviews.py`

**Interfaces:** `web.install_pageviews(app) -> None` and `web.route_template(request) -> str`. The latter turns `scope["route"].path`'s `{x}` into `:x`, and gives `"(not found)"` when there is no route. That `scope["route"]` survives `call_next` was checked on Starlette 1.10.

Rules:
- Send only for a GET whose `content-type` starts with `text/html`, with status 200 or 404, and no `HX-Request` header.
- Skip paths under `/static/`, `/api/` and `/auth/`, and `/healthz`, `/favicon.ico`, `/robots.txt`, `/sitemap.xml`, `/manifest.webmanifest` and `/apple-touch-icon*`.
- Skip bots: `notes.is_crawler`, or a UA matching `headless|lighthouse|playwright|puppeteer|prerender|python-|curl/|wget|httpx`.
- Properties:
  - `$current_url = public_base_url + template`, plus `$pathname` and `$host`;
  - `$referrer` / `$referring_domain` only when the referrer host is not the site's own, and with the query removed;
  - `utm_source`, `utm_medium`, `utm_campaign`, `utm_content` and `utm_term`, each at most 80 characters;
  - `status`.

- [ ] **Step 1: Failing tests** (client fixture + `ph_events`):
  - `test_landing_sends_one_pageview_as_a_visitor`: one `$pageview` with `$pathname == "/"` and a distinct id matching `^v_`.
  - `test_fit_report_path_is_a_template_and_no_token_leaks`: create a report, then GET `/fit/{rid}`. `$pathname == "/fit/:rid"`, and `rid` appears nowhere in `json.dumps(event)`.
  - `test_htmx_partials_static_and_bots_send_nothing`: covers the HX-Request header, `/static/app.css`, Googlebot and HeadlessChrome.
  - `test_404_page_is_counted_as_not_found`: `$pathname == "(not found)"` and `status == 404`. The requested path must not appear even when it contains `alice@example.com`.
  - `test_utm_kept_and_external_referrer_has_no_query`.
  - `test_feed_pageview_uses_the_guest_id`: after `/demo`, `/p/{id}/feed` gives a distinct id matching `^g_`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `install_pageviews` as an `@app.middleware("http")` that calls `analytics.track("$pageview", request=…)` after `call_next`.
- [ ] **Step 4:** Run `tests/test_analytics_pageviews.py tests/test_security_http.py tests/test_web_pages.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B2: server-side pageviews (route templates, bot filter, no query leaks)`.

### Task B3: Activation and intent events

**Files (modify):**
- `joblens/web/router.py`: `_start_demo`, `profile_save`, `feed_page`, `job_page`, `job_pane`, `save_toggle`, `_tracker_update`
- `joblens/profile/api.py`: `upload_profile`, `run_llm_merge`
- `joblens/match/api.py`: `start_rerank`
- `joblens/match/rerank_jobs.py`: `_run`
- `joblens/match/jdfit/report.py`: `_run`
- `joblens/web/fit.py`: `check_submit`'s `fail()` gains a `reason`; `_create` gains a `new_session: bool = False` keyword
- `joblens/tracker/api.py`: `post_saved`, `patch_saved`, `delete_saved`
- `joblens/auth/security.py`: the 429 branch emits `limit_reached`

**Test:** `tests/test_analytics_events.py`

**Consumes:** `analytics.track`, `analytics.bind`, `identity.for_profile`, `identity.visitor_id`.

Events and properties are exactly as in spec §6.1 ("Activation", "Intent", and `limit_reached`). Values pinned here:
- `ai_step` / `ai`: `on`, `off_by_user`, `guest_limit`, `daily_budget`, `models_cooling` or `llm_disabled`. Map the existing reason strings: `guest limit reached`, `daily budget reached`, `all models in cooldown`, `llm disabled`, `llm opted out`.
- Upload failure `reason`:
  - from the exception class: `FileTooLarge` → `too_large`, `UnsupportedType` → `unsupported_type`, `UnsupportedScan` → `scanned`, `EmptyDocument` → `no_text`, any other `ExtractionError` → `unreadable`;
  - from `_read_upload`: 413 → `too_large`, 415 → `not_multipart`, 400 → `malformed`.
- `via`: `no_js` when `request.url.path == "/start"`, otherwise `js`.
- `jd_chars`: bucket `<1k`, `1-3k`, `3-6k` or `6k+`.
- `fit_state`: `checked` when there is a fit whose source is not `fallback`; `estimate` when there is a score; otherwise `none`.
- Background workers: `_run` opens with `with analytics.bind(identity.for_profile(conn, profile_id) …):` (for a report: from its `session_id`/`user_id`), and the completion events report `seconds`.

- [ ] **Step 1: Failing tests.** Use the existing fixtures and LLM stubs from `tests/test_jdfit_report.py` and `tests/test_match_api.py`.
  - `test_demo_started_carries_the_visitor_id`
  - `test_upload_events`: the `use_llm=0` text resume gives `resume_uploaded{file_kind:"txt", ai_step:"off_by_user", via:"js"}`. A bad file gives `resume_upload_failed{reason:"unsupported_type", status:415}`.
  - `test_feed_and_deep_check_events`: `deep_check_requested{outcome:"started"}`, then `deep_check_completed{status}` after `rerank_jobs.wait_idle()`.
  - `test_fit_check_events`: started with `input:"text"`. A failed check gives `fit_check_failed{reason:"too_short"}`, and `fit_report_completed` follows `wait_idle`.
  - `test_save_unsave_and_stage_change`: `tracker_stage_changed{from_stage:"saved", to_stage:"applied"}`.
  - `test_guest_limit_emits_limit_reached`.
  - `test_no_user_content_in_any_event`: put `alice@example.com` and the line `ZEBRA-QUOKKA-7731 led the revamp` in the resume, and `QUOKKA-PIVOT-555` in the JD. Run upload, feed, deep check, check, save and note. None of those strings may appear in `json.dumps(recorder.events)`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Add the `analytics.track(...)` calls at the sites above. Each call is one line plus a small property dict; derive no data that isn't already in scope.
- [ ] **Step 4:** Run `tests/test_analytics_events.py`, then the touched modules' existing tests: `tests/test_profile_api.py tests/test_match_api.py tests/test_jdfit_report.py tests/test_tracker.py tests/test_ai_trial.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B3: activation, intent and limit events`.

### Task B4: Accounts, data, connect events and the deletion queue

**Files:**
- Create: `joblens/migrations/0020_analytics_deletions.sql`, `joblens/analytics/deletions.py`
- Modify:
  - `joblens/auth/api.py`: `login`, `callback` (its `fail`, `signed in`, `UnlinkedIdentity` and link paths), `logout`, `delete_signed_in_user`
  - `joblens/profile/api.py`: `delete_me` (guest scope)
  - `joblens/auth/gmail.py`: `_run`
  - `joblens/alerts/api.py`: `import_alert`
  - `joblens/paste/api.py`: `paste`
  - `joblens/pairing/api.py`: `ext_pair`, `ext_jobs`
  - `joblens/cli.py`: `cmd_purge` also calls `deletions.process` and prints `{"purged":…, "analytics_deletions":…}`
- Test: `tests/test_analytics_accounts.py`, `tests/test_analytics_deletions.py`

**Interfaces:**
- Migration: `CREATE TABLE analytics_deletions(distinct_id TEXT PRIMARY KEY, requested_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, found_at TEXT, last_status INTEGER)`.
- `deletions.queue(conn, distinct_id: str, now=None) -> None`, which also calls `analytics.forget(distinct_id)`.
- `deletions.process(conn, settings, *, now=None, transport: httpx.BaseTransport | None = None) -> dict[str, int]` with keys `sent`, `confirmed`, `done`, `dropped` and `failed`. Rules:
  - Skip rows younger than 15 minutes.
  - POST `https://us.posthog.com/api/projects/{project_id}/persons/bulk_delete/` with `{"distinct_ids":[id], "delete_events":true}` and the `JOBLENS_POSTHOG_DELETE_KEY` bearer.
  - A 202 with `persons_found >= 1` sets `found_at`. The next run, at least 1 h after `found_at`, sends again and then deletes the row.
  - A 202 with `persons_found == 0` keeps retrying until 24 h after `requested_at`, then deletes the row (`dropped`).
  - Any other status or an exception increments `attempts`, records the status and keeps the row.
  - With no key: send nothing, return zeros.
- `signed_in`:
  - `distinct_id = u_<uid>`, carrying `prev_guest = identity.guest_id(old_sid)` when the old session was a guest;
  - `set_once {signup_provider, signup_date}` when `new_user`;
  - `set_props {last_provider, gmail_connected, providers_linked}`, plus `$internal_or_test_user: true` when the user's email is in `JOBLENS_INTERNAL_EMAILS`. The email itself is never sent.
- `data_deleted`:
  - always sent under a fresh random `"d_" + uuid4().hex[:16]` id, personless, never the user's id;
  - for an account, also `deletions.queue(conn, identity.user_id(uid))` before the user row is deleted.

- [ ] **Step 1: Failing tests.** Fake providers via `joblens.auth.http.set_transport(httpx.MockTransport(...))`, as the existing auth tests do.
  - `test_sign_in_sends_signed_in_with_prev_guest_and_never_identify`: no event named `$identify`, `$create_alias` or `$merge_dangerously`.
  - `test_internal_email_sets_the_internal_person_flag_without_the_email`
  - `test_signin_failed_reasons`: `cancelled` and `state_expired`.
  - `test_account_delete_queues_posthog_deletion_and_forgets_the_id`: `data_deleted.distinct_id` starts with `d_`; the row exists; a later `track(distinct_id=u_…)` is dropped.
  - `test_gmail_alerts_paste_and_extension_events`
  - In `tests/test_analytics_deletions.py`:
    - `test_waits_15_minutes`
    - `test_found_then_second_pass_then_done`
    - `test_not_found_for_24h_is_dropped`
    - `test_5xx_and_timeouts_retry`
    - `test_no_key_sends_nothing`
    - `test_cmd_purge_runs_deletions` (MockTransport)
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. `0020` is the next migration number (main has 0019 and the sweep added none).
- [ ] **Step 4:** Run the new tests, then `tests/test_auth*.py tests/test_db.py tests/test_pairing_api.py tests/test_paste.py tests/test_alerts*.py tests/test_delete*.py` (whichever exist). Expected: PASS.
- [ ] **Step 5: Commit** `posthog B4: account events, no identify, PostHog deletion queue`.

### Task B5: AI generations and exceptions

**Files:**
- Modify: `joblens/llm.py` (`_call` returns `(text, usage: dict)`; `complete_json` emits `$ai_generation` for every attempt)
- Create: `joblens/analytics/errors.py`
- Modify: `joblens/analytics/__init__.py` (`init` attaches the handler to the root logger; `shutdown` detaches it)
- Test: `tests/test_analytics_ai_errors.py`

**Interfaces:**
- `$ai_generation` properties:
  - `$ai_trace_id`: one uuid4 per `complete_json` call;
  - `$ai_model`, `$ai_provider` (`gemini`, `gemini2`, `openrouter` or `omniroute`), `$ai_latency` in seconds, `$ai_http_status`;
  - `$ai_input_tokens` / `$ai_output_tokens` from Gemini `usageMetadata.promptTokenCount` / `candidatesTokenCount` when present;
  - `outcome` (`ok`, `429`, `5xx`, `timeout`, `bad_json`, `cooling`), `kind`, and `cached: false`.
  - Never `$ai_input`, `$ai_output_choices` or any prompt or answer text. Cache hits send nothing.
- `errors.ExceptionHandler(logging.Handler)`:
  - Level ERROR; acts only on records that carry `exc_info`.
  - Skips loggers starting with `posthog`, `urllib3` or `joblens.analytics`.
  - Builds `$exception_list` with `posthog.exception_utils.exceptions_from_error_tuple`, then removes `pre_context`, `context_line`, `post_context` and `vars` from every frame.
  - The `value` (message) is set to `""` for `pydantic.ValidationError`, `json.JSONDecodeError`, `UnicodeDecodeError` and `httpx.HTTPError` subclasses. For any other type it is redacted: emails, URLs, quoted strings and digit runs of 4 or more are removed, then the result is cut to 160 characters.
  - Event properties: `$exception_list`, `$exception_level: "error"`, `logger`, and `path` normalised the same way as `route_template`. The 500 handler logs `extra={"path": …}`; replace `/fit/<token>` with `/fit/:rid` and digits with `:id`.
  - Rate-limited to 30 events per minute.

- [ ] **Step 1: Failing tests.**
  - `test_gemini_call_emits_ai_generation_without_text`: a MockTransport returns 200 with `usageMetadata`. Tokens are present, and the prompt sentinel `QUOKKA-PROMPT-9` is not in the event.
  - `test_429_rotation_emits_two_generations_with_outcomes`
  - `test_cache_hit_emits_nothing`
  - `test_logged_exception_becomes_a_scrubbed_exception_event`: a `ValueError("alice@example.com wrote 'ZEBRA line' at https://x.y/fit/abc123 4242")` raised inside a function and logged with `log.exception`. The event JSON contains none of those substrings, and no frame has `context_line` or `vars`.
  - `test_500_handler_path_is_normalised`
  - `test_exception_rate_limit`
  - `test_posthog_logger_records_are_ignored`
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/test_analytics_ai_errors.py tests/test_llm.py tests/test_jdfit*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B5: AI generation events and scrubbed exceptions`.

### Task B6: Beacon endpoint and browser hooks

**Files:**
- Create: `joblens/analytics/beacon.py`: router `POST /api/ux`, included in `create_app` (B2 owns `web.py`; B2-B6
  are built in parallel worktrees, so B6 never creates or edits `web.py`)
- Modify:
  - `joblens/auth/security.py`: `LIMITS` gains `Limit("ux", {"POST"}, ^/api/ux$, 120, 3600)`
  - `joblens/web/static/app.js`: a new block `/* ===== analytics beacon ===== */` placed just before `function init(root)`
- Templates (add the attributes below):
  - Apply links in `job.html:36`, `partials/job_pane.html:32` and `fit_report.html:51`: `data-ux="apply_clicked" data-ux-job-id data-ux-from data-ux-fit-state data-ux-score`;
  - `partials/fit_report_body.html:167`: `data-ux="bullets_copied" data-ux-count`;
  - `connect.html:52`: `data-ux="extension_downloaded"`.
- Test: `tests/test_analytics_beacon.py`

**Interfaces:**
- Body: JSON `{"e": str, "p": dict}`. The server always answers 204.
- Allow-list:
  - `apply_clicked`: `{job_id:int, from:job_page|pane|fit_report, fit_state:estimate|checked|none, score:int 0-100}`
  - `bullets_copied`: `{count:int 0-50}`
  - `signin_prompt_opened`: `{reason:save|limit|keep|none, page:<one of the page names in render()>}`
  - `extension_downloaded`: `{}`
- Unknown events, unknown keys and wrongly typed values are dropped. The distinct id comes from the cookie only.
- `app.js`:
  - A `ux(e, p)` helper using `navigator.sendBeacon("/api/ux", new Blob([json], {type:"application/json"}))`, with a fallback to `fetch(..., {keepalive:true})`.
  - One capture-phase click listener on `[data-ux]`, turning `data-ux-*` attributes into snake_case props.
  - One capture-phase click listener on `[data-signin], a[href^="/signin"]`, active only when `#signin-dialog` exists and `showModal` is supported. It sends `signin_prompt_opened` with the `data-signin-reason` and the page taken from `body.className` `page-*`.

- [ ] **Step 1: Failing tests.**
  - `test_allowed_beacon_is_recorded_with_the_session_id`
  - `test_unknown_event_or_keys_are_dropped_with_204`
  - `test_cross_site_beacon_is_refused_403`
  - `test_beacon_rate_limit_429_after_120`
  - `test_apply_links_carry_ux_attributes` (job page, pane, report)
  - `test_app_js_has_beacon_and_templates_stay_inline_script_free`
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/test_analytics_beacon.py tests/test_security_http.py tests/test_redesign_v2_shell.py tests/test_v3_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B6: same-origin UX beacon (apply, bullets, sign-in prompt, extension)`.

### Task B7: Privacy copy and decisions

**Files (modify):** `joblens/web/templates/landing.html:178`, `joblens/web/templates/privacy.html`, `docs/DECISIONS.md` (append DR-026), `PRODUCT.md:36-39,95-97`, `tests/test_redesign_shell.py::test_landing_privacy_line_says_only_what_the_privacy_page_says`.

Copy (exact):
- **Landing promise:** `<strong>No ads, no resale</strong> <span>No ad pixels, and your data is never sold or shared.</span>`
- **/privacy "What we never do":** `<li>Use ad pixels.</li>` replaces the third-party analytics line. Set "Last updated" to 5 November 2026.
- **/privacy**, new `<h2 id="analytics">Product analytics</h2>` placed before "What we never do":
  > To improve JobLens we record which pages and features are used (for example: a resume was uploaded, a deep check ran, a job was saved) and send these usage events to PostHog, in the United States. They never include your resume text, job descriptions, notes, email or name. Your IP address is used once to look up your country and city, then discarded. As a guest you are counted under a random code tied to your session, which can't be traced back to you once your 24 hours end. If you sign in, Delete my data also removes your account's usage events from PostHog; PostHog processes that within about a week.
- **DR-026** "Product analytics with PostHog (FIXED, 2026-11-05, owner decision)". It summarises spec sections 2, 5.1 and 6 and states that it supersedes DR-008's "no third-party tracking" line.

- [ ] **Step 1:** Update the pinned test to the new strings (red).
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Edit the copy and the docs.
- [ ] **Step 4:** Run `tests/test_redesign_shell.py tests/test_web_pages.py`. Expected: PASS.
- [ ] **Step 5: Commit** `posthog B7: privacy copy names PostHog (DR-026)`.

### Task B8: Integrate, deploy, verify live

- [ ] **Step 1:** `git fetch`, then rebase onto `main`, then run `make check`. Expected: EXIT 0.
- [ ] **Step 2:** Get one whole-branch review. Use a fresh read-only reviewer with the spec, this plan and `git diff main...posthog`, and a call budget of 20. Fix every finding, then re-run `make check`.
- [ ] **Step 3:** Write to `~/.hermes/.env` (print names only):
  - `JOBLENS_POSTHOG_TOKEN`, the project's public `phc_` token, read through the API with the setup key;
  - `JOBLENS_INTERNAL_EMAILS=saumyadabi7@gmail.com`.
  `JOBLENS_POSTHOG_DELETE_KEY` is already there.
- [ ] **Step 4:** Ship:
  1. Fast-forward `main` in `/home/opc/projects/joblens` and push with the GITHUB_TOKEN helper.
  2. Warm the cache: `ssh joblens-prod 'cat /srv/joblens/shared/data/joblens.db >/dev/null'`.
  3. Run `make deploy REF=<sha>`, then `.venv/bin/python -m joblens.ops.envpush`.
  Expected: the deploy reports healthy and envpush reports `try-restart joblens-api ok`.
- [ ] **Step 5: Live checks.**
  - The `Content-Security-Policy` header on `https://joblens.club/` equals `joblens.auth.security.CSP`.
  - `/privacy` contains "Product analytics".
  - Run a Playwright pass from the VM: the VM's IP marks it internal. It visits landing, then demo, then deep check, then Check a JD with sample text, then save, then a stage change, then an Apply click.
  - After 5 minutes, a HogQL query over the last 30 minutes, filtered to `properties.app = 'joblens'`, returns each event named in that flow. `$geoip_country_code` is set on the `$pageview`. No event contains the sentinel strings.
- [ ] **Step 6:** Add a ledger line in `.superpowers/posthog/progress.md`: `B8 LIVE <sha>`.

### Task B9: Dashboards (both apps)

- [ ] **Step 1:** Create insights and three dashboards through the PostHog API with the setup key:
  - **"JobLens · activation"**:
    - WAS shown as two series: unique `u_` ids, and unique `g_` ids, each with `deep_check_completed` or `fit_report_completed` with status done or partial, weekly. Plus their sum, labelled "accounts + guest sessions".
    - A funnel aggregated by unique sessions: `$pageview`, then `resume_uploaded`/`demo_started`/`fit_check_started`, then `feed_viewed`, then `deep_check_completed`, then `job_saved` or `apply_clicked`.
    - `limit_reached` broken down by `limit`.
    - `signin_started` against `signed_in`.
  - **"JobLens · health"**: `$exception` by `path`, `resume_upload_failed` by `reason`, `$ai_generation` by `outcome` and `$ai_model` with p50/p95 `$ai_latency`, and the deep-check fallback share.
  - **"Portfolio · recruiter signals"**: visitors by `$geoip_country_name` and `$referring_domain`, `resume_downloaded` by `variant` and `source`, `contact_clicked` and `demo_clicked`, `post_finished` by `slug`, and `subscribe_clicked`.
  - Test-account filters are on by default.
- [ ] **Step 2:** Verify: every insight's `/query` returns 200 with results, and each dashboard lists its tiles. Record the dashboard URLs in the ledger.
