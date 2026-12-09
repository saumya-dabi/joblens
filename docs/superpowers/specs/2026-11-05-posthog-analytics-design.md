# PostHog analytics for JobLens and the portfolio (design, 2026-11-05)

Owner: Saumya Dabi. Status: DRAFT for owner approval. Covers two codebases:
JobLens (`/home/opc/projects/joblens`, this repo; work happens in worktree `joblens-wt/posthog`, branch `posthog`) and
the portfolio (`/home/opc/portfolio`, static site, live at https://saumya.dabi.live).

## 1. Intent

Saumya wants product analytics on both sites so he can improve them from evidence, not guesses.

- JobLens: the growth plan (`joblens-wt/sweep/.superpowers/sweep/GROWTH-PLAN.md`) found that 176 launch-day visitors
  produced 1 resume upload, and that the funnel had to be rebuilt from server logs by IP. The north-star metric there
  is **Weekly Activated Seekers (WAS)**: distinct people who got at least one cited deep check in a week. Today
  nothing measures it. Analytics must make activation, its blockers (upload failures, guest limits, AI budget) and
  intent (saves, Apply clicks) measurable.
- Portfolio: recruiter-facing. The useful signals are who arrives (country, referrer), what they read (case studies,
  posts), and whether they act (résumé download by variant, contact, demo clicks).

## 2. Decisions already made by the owner (2026-11-05)

1. JobLens sends events **server-side** from the FastAPI app, plus a **same-origin beacon** for the few things only
   the browser sees (Apply clicks and a handful of UI actions). **No PostHog script on JobLens pages; the
   Content-Security-Policy stays unchanged** (`script-src 'self'`, `connect-src 'self'`).
2. The privacy promise "no third-party analytics" is removed (analytics serves product improvement). Every other
   promise stays as it is.
3. JobLens is instrumented **by hand**: its private code is never sent to the PostHog wizard's AI.
4. The portfolio is instrumented **with the PostHog wizard** (`npx -y @posthog/wizard@latest`).
5. Existing PostHog account: US cloud, organization "JobLens", project "Default project" (id 712125, free plan =
   one project). Personal API key in `~/.hermes/.env` as `POSTHOG_PERSONAL_API_KEY` (never printed).
6. The portfolio tracks résumé downloads anonymously: which variant, and where the chooser was opened.

## 3. Goals, non-goals, anti-goals

Goals
- One PostHog project for both sites; every event carries `app` = `joblens` or `portfolio`.
- JobLens: the activation funnel, the WAS north star, capacity limits (guest limits, the 600 AI calls/day budget,
  model cooldowns), errors and AI-call health, all queryable in PostHog with dashboards built.
- Portfolio: recruiter signals dashboard; résumé downloads by variant and source.
- Internal traffic (Saumya, the VM's QA runs) is tagged and excluded from dashboards by default.

Non-goals
- Session replay (off on both; the portfolio can turn it on later with one config line).
- Feature flags, experiments, surveys (later, once there is traffic).
- Client-side PostHog on JobLens.

Anti-goals (failure even if it "works")
- Any personal or user content in PostHog: email, name, resume text, JD text, notes, pasted links' content, OAuth
  data, report links (`/fit/{rid}` is a capability URL), raw IPs stored at rest.
- A slower or less reliable JobLens: analytics must never block a request, never raise into a handler, and never
  delay a deploy or shutdown by more than ~3 s.
- Bot/crawler traffic counted as visitors (launch day had heavy bot traffic).
- Tests or local dev sending events to the real project.
- Breaking the other active JobLens session's work (sweep branch) or deploying over it.

## 4. Approaches considered

JobLens (owner picked A):
- **A. Server-side events + same-origin beacon** (picked): no third-party script, CSP unchanged, immune to ad
  blockers, full control of what leaves. Costs: hand-written instrumentation; PostHog Web Analytics needs us to send
  `$pageview` with a session id ourselves; no heatmaps/replay.
- B. posthog-js through a first-party proxy: autocapture, heatmaps, replay for free; but a third-party script, CSP
  changes, cookies, and the private code would go through the wizard.
- C. Both: double-counting risk and the downsides of B.

Portfolio (owner picked the wizard):
- **Wizard on a staging copy** (picked, my call on the "how"): the wizard needs only five files. It runs on a scratch
  copy holding just `site/index.html`, `site/privacy.html`, `blog/build.py`, `site/assets/die.js`,
  `site/blog/blog.js` (same relative paths, own git repo), so the blog drafts and `blog/EXPERIENCE.md` (private notes)
  never leave the VM. Its diff is reviewed and applied to a portfolio branch. If the wizard cannot run on this
  headless VM, the same integration is written by hand following the wizard's own skill, and the owner is told.
- Wizard directly on `~/portfolio`: rejected (sends private notes; may edit generated HTML that `build.py`
  overwrites; may add npm packages to a no-build static site).

## 5. Identity model (JobLens)

Three kinds of `distinct_id`, all opaque, none stored on the visitor's device by analytics:

| Who | distinct_id | How it is made | Person profile |
|---|---|---|---|
| Visitor with no JobLens session yet (landing, /jobs/sample, /check form) | `v_<16 hex>` | HMAC-SHA256(daily key, client IP + user agent): changes daily, unrecoverable once the day's key is gone (5.1) | none (`$process_person_profile: false`) |
| Guest session (after upload, demo or a first fit check) | `g_<20 hex>` | HMAC-SHA256(key derived from JOBLENS_SECRET_KEY, sessions.id): unlinkable once the session row is purged (5.1) | none |
| Signed-in user | `u_<users.uid>` | users.uid (random 32-hex, already exists) | yes |

- The first event of a new guest session (`resume_uploaded`, `demo_started`, `fit_check_started`) carries
  `visitor_id` = the request's `v_` id, so the visit → activation step can be joined in a SQL insight without merging
  anonymous people.
- **One `$session_id` per browser visit, whatever the distinct_id** (builder-check Q2, my call): the session map is
  keyed by the visitor fingerprint (the `v_` value: date + IP + user agent), not by distinct_id. A UUIDv7 is minted on
  the first request and reused while that browser keeps requesting less than 30 minutes apart, so the landing
  `$pageview` (`v_…`), the upload (`g_…`) and a later sign-in (`u_…`) in the same visit share one `$session_id`.
  Cross-phase funnels (visit → activation) are therefore built **aggregated by unique sessions**, which PostHog
  supports natively; per-person funnels (upload → feed → deep check → save) stay aggregated by unique users.
  Background events reuse the last `$session_id` recorded for their distinct_id (in-process, best effort).
- **WAS is reported in two parts** (my call): activated *accounts* (stable `u_` ids) and activated *guest sessions*
  (a guest returning on a later day gets a new `g_` id, by design, because no tracking cookie is set). The dashboard
  shows both lines and their sum, labelled "accounts + guest sessions", so the guest part is never read as people.
- At sign-in no `$identify` is sent (see 5.1): `signed_in` carries `prev_guest` (the `g_` id) instead. A `g_` id is
  never merged into a person.
- Background work (deep checks, fit reports, AI resume parse, Gmail sync) has no request: its distinct_id is derived
  from the DB row it works on (profile/report → session_id or user_id → `g_`/`u_`). No in-memory registry.
- Person properties for accounts only (`$set`): `signup_provider`, `signup_date`, `providers_linked`,
  `gmail_connected`, and `$internal_or_test_user: true` for emails listed in `JOBLENS_INTERNAL_EMAILS` (the email
  itself is never sent). The project's existing "Internal / Test users" cohort already filters on that property.

### 5.1 Deletion and retention (owner decision 2026-11-05, builder-check Q1)

Saumya: "Delete my data" also erases that person's PostHog events, and guest events must not be traceable after
24 hours. So:

- **Guests are never linked to anything that outlives them.**
  - `v_` (a visitor before any JobLens session) = HMAC of client IP + user agent under a **daily random key held only
    in the web process's memory**: 32 random bytes per UTC day, today's and yesterday's kept, older ones dropped (a
    restart drops them too). It is never derived from a stored secret, so once the key is gone nobody, including
    us, can recompute a `v_` id from an IP, even a guessed one.
  - `g_` (a guest session) = HMAC(key derived from `JOBLENS_SECRET_KEY`, `sessions.id`), stable for the whole
    session across restarts and midnight. `sessions.id` is a hash of the random cookie token and exists only in
    the sessions row, so once that row is deleted (Delete my data, or the 24 h purge) nothing ties a `g_` id to a
    cookie, an IP or a person. The only copies left are the server's 7-day disk snapshots and S3 backups, the same
    as all guest data, as /privacy already says.
  - Guest events carry no IP at rest (Discard client IP data), no person profile and no content, so what remains
    after 24 h is unlinkable usage counts. This is how the 24-hour promise holds for analytics.
  - (Revised 2026-11-05 at planning: an earlier draft stored daily keys in a DB table; that table would sit in the
    same backups as the sessions rows, so it added nothing over this design and broke `g_` stability on restart.)
- **`$identify` at sign-in is dropped** (it would tie a guest's events to an account forever). The sign-in event
  carries `prev_guest` = the `g_` id instead, so a SQL insight can follow a guest session into the account it became,
  without merging anyone in PostHog.
- **Signed-in users** are the only ones with a stable id (`u_<users.uid>`) and the only ones with a PostHog person, so
  only they can be deleted in PostHog. On "Delete my data" (signed-in), JobLens queues
  `POST /api/projects/712125/persons/bulk_delete/ {"distinct_ids": ["u_<uid>"], "delete_events": true}` (scope
  `person:write`) in a small table (`analytics_deletions`, migration 0020). The hourly `joblens purge` timer sends it
  (the first attempt waits for that run, so events still in flight have landed): a 202 with `persons_found >= 1`
  marks the row confirmed and one more pass an hour later catches stragglers, then the row is deleted; a 202 with
  `persons_found == 0` is retried hourly for 24 h, then dropped (nothing reached PostHog). The web process also keeps
  the id in an in-memory deny set, so no new event is sent for it.
- **Guests cannot be deleted in PostHog and need not be** (verified 2026-11-05: `bulk_delete` on a personless id
  answers 202 with `persons_found: 0` and deletes nothing). Their events have no person profile and no content, and
  once the session row is gone (Delete my data, or the 24 h purge) nothing can tie a `g_` id to a cookie, an IP or a
  person; the daily key that made it is gone within 48 h.
- PostHog runs event deletion asynchronously (weekends on Cloud), so `/privacy` says: "removed from our analytics
  provider within about a week".
- Key: a second PostHog personal API key with ONLY `person:write` on project 712125, stored as
  `JOBLENS_POSTHOG_DELETE_KEY` (in `envsync.COPY`, pushed to EC2 by `envpush`). The broad key used to set this up
  never goes to a server. Verified 2026-11-05: the key is refused on `/query` (403), so it cannot read events; PostHog's
  write scope includes read for the same object, so it can list person profiles (country, sign-in provider, flags;
  never email or name).

## 6. Event catalogue

Naming: snake_case `object_verb` (past tense), one name per action, no aliases (the IncrediPets audit found dual-cased
events splitting every count). Common properties on every JobLens event: `app: "joblens"`, `release` (git sha of the
running release), `signed_in`, `is_demo` (the session shows the fictional sample resume), `internal` (VM/EC2 IPs in
`JOBLENS_INTERNAL_IPS`, default the VM's public IP). Request-time events also carry `$ip` (client IP from
`X-Vercel-Forwarded-For`, for GeoIP) and `$raw_user_agent`; background events carry `$geoip_disable: true` (else
every event would be placed at the EC2 server in Mumbai). A request from a crawler or link preview
(`web.notes.is_crawler`) sends no event at all; headless browsers still count (the live QA drives one).

### 6.1 JobLens, server-side

Visits
| Event | When | Key properties |
|---|---|---|
| `$pageview` | full-page HTML GET (not HTMX partials, not static/icons/robots/sitemap/healthz, not crawlers, not HEAD) | `$current_url`/`$pathname` = route template (`/p/:id/feed`, `/jobs/:id`, `/fit/:rid` never the token), `$referrer`/`$referring_domain` (external only), `utm_source/medium/campaign/content/term` (each cut to 80 chars), `status` (200/404), `$session_id` |

`$session_id`: a UUIDv7 per distinct_id, reused while the same id keeps making requests less than 30 minutes apart
(in-process map, bounded, single uvicorn worker), so PostHog Web Analytics (visitors, bounce, entry paths, referrers,
countries, devices) works for server-sent pageviews.

Activation
| Event | When | Key properties |
|---|---|---|
| `demo_started` | /demo clones the sample profile | `new_session`, `replaced_profile`, `visitor_id` |
| `resume_uploaded` | profile created (JS upload or no-JS /start) | `file_kind` (pdf/docx/txt), `ai_step` (`on`/`off_by_user`/`guest_limit`/`daily_budget`/`models_cooling`), `via` (js/no_js), `new_session`, `visitor_id` |
| `resume_upload_failed` | upload rejected | `status`, `reason` (too_large/unsupported_type/scanned/no_text/unreadable/malformed/not_multipart) |
| `resume_parsed` | background AI merge finished | `outcome` (hybrid/failed), `seconds` |
| `profile_edited` | profile/preferences saved | `fields` (names only, e.g. `["target_titles","salary_floor"]`), `errors` (count) |
| `feed_viewed` | feed page, filter change, "more" | `trigger` (page/filter/more), `offset`, `results`, filter values (`age`, `remote`, `seniority`, `source`, `min_fit`) |
| `deep_check_requested` | POST deep check (feed bar or API), or the feed's first view (activation auto-start) | `outcome` (started/already_running/busy/profile_gone), `ai` (on or the fallback reason), `top_n`, `trigger` (button/auto) |
| `deep_check_completed` | rerank job finished (background) | `status` (done/partial/fallback/error), `jobs`, `ai_scored`, `seconds`, `is_demo` (the /demo profile) |
| `fit_check_started` | /check or /jobs/{id}/fit creates a report | `input` (text/link/job), `resume_source` (profile/sample; named `resume_source` because the scrub drops the key `resume`), `ai` (on or reason), `jd_chars` (bucket), `new_session`, `visitor_id` |
| `fit_check_failed` | /check rejected the input | `reason` (empty/too_short/bad_link/unreadable_link/no_description/no_resume) |
| `fit_report_completed` | report worker finished (background) | `status` (done/partial/fallback/error), `score`, `tailoring` (llm/rules), `seconds`, `is_demo` (sample resume or the /demo profile) |

Intent
| Event | When | Key properties |
|---|---|---|
| `job_viewed` | job page or desktop pane | `job_id`, `via` (page/pane), `job_source` (ats/board key), `fit_state` (estimate/checked/none), `score` |
| `apply_clicked` | beacon from the Apply button | `job_id`, `from` (job_page/pane/fit_report), `fit_state`, `score` |
| `job_saved` / `job_unsaved` | save toggle | `job_id`, `from` (feed/pane/job_page/fit_report/saved/api) |
| `tracker_stage_changed` | tracker stage set | `from_stage`, `to_stage` (saved/applied/interview/offer/rejected) |
| `tracker_note_saved` | a note saved | `chars` bucket (never the text) |
| `tracker_next_step_saved` | a next step saved (DR-046, 2026-12-09) | `has_date` (never the text or the date) |
| `digest_click` | a job page opened from the email digest (DR-047, 2026-12-09) | none |
| `bullets_copied` | beacon: "Copy passing bullets" on a fit report | `count` |

Accounts and data
| Event | When | Key properties |
|---|---|---|
| `signin_prompt_opened` | beacon: the sign-in popup opened | `reason` (save/save_signin/limit/keep/none), `page` |
| `signin_started` | /auth/login/{provider} | `provider`, `gmail`, `link_mode` |
| `signed_in` | OAuth callback success | `provider`, `new_user`, `moved_guest_data`, `gmail_granted`, `prev_guest` |
| `signin_failed` | OAuth callback failure | `provider`, `reason` (cancelled/state_expired/state_mismatch/no_code/provider_error/identity_unlinked/identity_taken/link_session_changed) |
| `signed_out` | logout | |
| `data_deleted` | /delete or DELETE /api/me | `scope` (guest/account) |

Connect features
| Event | When | Key properties |
|---|---|---|
| `gmail_sync_finished` | Gmail alert sync finished (background) | `status`, `items_seen`, `items_new` |
| `alerts_imported` | pasted alert email parsed | `platform`, `seen`, `added` |
| `link_pasted` | /api/paste | `outcome` (linked/added/existing, or the PasteError code: unsupported_url/blocked_host/fetch_failed/no_job_found), `public` |
| `extension_paired` | extension pairing completed | |
| `extension_jobs_received` | extension batch | `platform`, `seen`, `added` |
| `extension_downloaded` | beacon: the extension zip link | |

Capacity and health
| Event | When | Key properties |
|---|---|---|
| `limit_reached` | a guest or global limit changed what the user got | `limit` (guest_deep_checks/guest_resume_reads/daily_ai_budget/models_cooling/rate_limit), `where`. `rate_limit` is sent once per (limit, client IP) per window: the first 429, not every refused request |
| `$ai_generation` | each Gemini call attempt (PostHog LLM analytics) | `$ai_model`, `$ai_provider`, `$ai_latency`, `$ai_http_status`, `$ai_input_tokens`/`$ai_output_tokens` when Gemini reports them, `outcome` (ok/rotated/429/5xx/timeout/bad_json/error/cooling), `kind`. **Never** `$ai_input`/`$ai_output_choices` (privacy mode) |
| `$exception` | every traceback the app already logs (`log.exception`, 26 call sites incl. the 500 handler) | route, logger; PostHog Error Tracking; client-side rate limit 30/min. **Content rule** (builder-check Q3, my call): exception type + stack frames (module, function, line, in-app flag) only. **No source-context lines and no code variables** (they would ship private code and could carry user data). The message is dropped for content-bearing types (pydantic `ValidationError`, `json.JSONDecodeError`, `UnicodeDecodeError`, `httpx` errors carrying URLs) and otherwise redacted: emails, URLs, quoted strings, digit runs of 4+ and anything over 160 chars removed. Tests feed exceptions carrying resume text, emails and `/fit/` tokens and assert none of it reaches the event. |

Beacon endpoint: `POST /api/ux` (neutral path; ad blockers match `/track`, `/collect`, `/beacon`), JSON
`{"e": name, "p": {...}}` sent with `navigator.sendBeacon` from `app.js`. Allow-list of event names and of property
keys/value types per event; anything else is dropped with 204. CSRF same-origin rules apply as today; a rate limit
(120/hour/IP) joins `security.LIMITS`. The handler derives the distinct_id and `$ip` server-side; the browser never
names a user.

### 6.2 Portfolio, posthog-js

Config: snippet in `site/index.html`, `site/privacy.html` and the `page()` template in `blog/build.py` (every
generated page). Loads only on `saumya.dabi.live` / `*.vercel.app` (like Vercel Analytics today; never on the
Amplify mirror). `api_host` = a Vercel rewrite path on the site's own domain (in `site/vercel.json`, a neutral name)
so blockers don't drop it; `ui_host` = https://us.posthog.com. `person_profiles: "identified_only"` and never
`identify()` (all events anonymous), `capture_exceptions: true`, autocapture + heatmaps + web vitals on, session
replay off. Super properties: `app: "portfolio"`, `build` (build.py VERSION). Persistence: PostHog's default first-party
storage (my call; a returning visitor counts once; disclosed on /privacy). Visiting any page with `?internal=1`
marks that browser internal (localStorage) and every later event carries `internal: true`.

Automatic: `$pageview`, `$pageleave` (with scroll depth = read depth), clicks (heatmaps), web vitals, `$exception`.

| Event | When | Key properties |
|---|---|---|
| `resume_chooser_opened` | the résumé dialog opens | `source` (hero/contact/footer/command_menu/console/blog/case_study/other), `page` |
| `resume_downloaded` | a variant is picked (or the no-dialog fallback) | `variant` (ai_product/fintech_b2b/product_strategy/general), `source`, `page` |
| `contact_clicked` | email link, copy-email, LinkedIn, GitHub | `channel` (email/email_copy/linkedin/github), `location` |
| `demo_clicked` | JobLens / Check any JD / CreditLens CTAs | `demo` (joblens/joblens_check/creditlens), `location` |
| `case_study_previewed` | "Quick look" on a case card | `case` |
| `post_finished` | the end of a post/case study scrolls into view | `slug`, `pillar`, `kind`, `seconds` |
| `post_shared` | copy link / native share | `slug`, `method` |
| `subscribe_clicked` | feed copy, Feedly, Inoreader, NewsBlur, LinkedIn follow | `method` |
| `archive_searched` | /blog search (debounced 1 s) | `query` (≤ 60 chars), `results` |
| `archive_filtered` | /blog layer filter | `layer` |
| `command_menu_used` | an item run from ⌘K | `item` |
| `console_command_run` | a console command | `command` (known name or `other`; never the raw text) |
| `layer_view_changed` | topic lens changed (keys/chips) | `layer` |

## 7. PostHog project configuration

- Project setting **Discard client IP data** on: GeoIP still runs, then `$ip` is dropped before storage.
- Enable the **User Agent Populator** transformation (server events get `$browser`, `$os`, `$device_type` from
  `$raw_user_agent`). Existing GeoIP transformation stays.
- Test-account filters (default on): existing cohort + `internal != true`.
- Dashboards (built through the API):
  - **JobLens · activation**: WAS (weekly unique people with `deep_check_completed` or `fit_report_completed` in
    done/partial), funnel `$pageview` → session started (upload/demo/fit check) → `feed_viewed` →
    `deep_check_completed` → `job_saved` or `apply_clicked`, visit→activation SQL insight via `visitor_id`,
    `limit_reached` by limit, sign-in starts vs completes.
  - **JobLens · health**: `$exception` by route, upload failures by reason, AI calls by outcome/model and latency,
    deep-check fallback share.
  - **Portfolio · recruiter signals**: visitors by country and referrer, résumé downloads by variant and source,
    contact and demo clicks, case-study reads, posts finished, subscribe clicks.

## 8. JobLens implementation constraints

- New module `joblens/analytics.py` owns the client, identity helpers, normalisation, allow-lists, the pageview
  middleware, the exception log handler and the beacon router. Handlers call one function (`analytics.track(...)`)
  that never raises.
- SDK: `posthog` (Python, 7.x) added to `requirements.txt` and `pyproject.toml` (new venv on EC2 at deploy).
  Client: `disable_geoip=False`, `$ip` set per event; capture is queued (non-blocking); lifespan exit flushes with a
  3 s cap.
- Settings: `JOBLENS_POSTHOG_TOKEN` (project token, public by design), `JOBLENS_POSTHOG_HOST`
  (default `https://us.i.posthog.com`), `JOBLENS_ANALYTICS` (kill switch, default on when a token is set),
  `JOBLENS_POSTHOG_DELETE_KEY` (person:write only, see 5.1), `JOBLENS_INTERNAL_IPS`, `JOBLENS_INTERNAL_EMAILS`.
  All six join `tests/conftest.py` ISOLATED_ENV; the token and the delete key join `envsync.COPY` so
  `joblens.ops.envpush` carries them to EC2.
- Tests (TDD): a fake client records events; tests assert each flow's event and properties, that no forbidden key
  (email, name, resume/JD text, note, rid) ever appears, that crawlers/HTMX/static requests send no pageview, the
  beacon allow-list, that sign-in sends no `$identify` and carries `prev_guest`, that guest ids change with the
  daily key, that deletions are queued and retried, that analytics failures never change a response, and that the CSP and
  "no inline script" tests still pass unchanged.
- Privacy copy:
  - Landing promise: "No ads, no trackers, no resale" / "No third-party analytics or ad pixels, and your data is never
    sold or shared." → "No ads, no resale" / "No ad pixels, and your data is never sold or shared."
  - /privacy "What we never do": "Use third-party analytics, ad pixels or trackers." → "Use ad pixels."
  - /privacy gains a short "Product analytics" section: usage events (pages and features used) go to PostHog (US) to
    improve JobLens; never resume text, job descriptions, notes, email or name; the IP is used once to look up the
    country/city and then discarded; guest usage can't be traced back to you once your 24 hours end; "Delete my data"
    also removes a signed-in account's usage events from PostHog (processed within about a week).
  - `docs/DECISIONS.md` gets DR-027 (supersedes DR-008's "no third-party tracking" line); `PRODUCT.md` success line
    updated; the pinned-copy test in `tests/test_redesign_shell.py` updated.
- Scope of sending (builder-check, lower priority, my call): the client is created only inside the web app
  (`create_app` lifespan). The CLI, ingest/embed/purge timers, evals, scorecard and scripts never send, even though
  they read the same env file; `$ai_generation` and background events fire only when the web app's client exists.
- Coordination and rollout order (builder-check Q4, my call): another session is shipping the `sweep` branch from
  `main` (final QA running at 12:25Z, deploy next). The portfolio has no dependency on it and **ships first**. This
  work stays in `joblens-wt/posthog`; it rebases onto `main` only after the sweep deploy is recorded in its ledger
  (`joblens-wt/sweep/.superpowers/sweep/progress.md`), then merges, `make deploy`s and `envpush`es. Checked
  12:25Z: sweep touches none of landing/privacy copy, the pinned-copy test, `main.py`, `config.py`,
  `requirements.txt`, `pyproject.toml`, `conftest.py` or `security.py`, so there is no copy conflict; only
  `router.py` (1 line) and `app.js` (+27) can need a routine rebase. If the sweep deploy is still not done when this
  is ready, I ask the owner instead of deploying over it. Ledger: `joblens-wt/posthog/.superpowers/posthog/progress.md`.

## 9. Portfolio implementation constraints

- Branch `posthog` in `~/portfolio`; commit author Saumya; generated pages only through `blog/build.py`.
- The wizard gets a temporary `CLAUDE.md` in the staging copy with these rules: static site, no package.json/npm,
  HTML snippet only, the event table above, never edit generated pages, never `identify()`.
- `site/privacy.html` (the Google OAuth app's policy page, must stay live) gains a "This website" paragraph: anonymous
  analytics by Vercel and PostHog, what is counted, no personal data.
- QA before deploy: local clean-URL server + Playwright at 1440 and 390 with a normal Chrome user agent (posthog-js
  ignores HeadlessChrome): no JS errors, `scrollWidth == innerWidth`, each custom event fires once with the right
  properties (network intercept), the résumé chooser and command menu still work. Deploy: GitHub push (Vercel), then
  `SKIP_VERCEL=1 ./deploy.sh` (Amplify). Live check: events from a tagged-internal visit appear in PostHog.

## 10. Done means

- Both sites send the events above to project 712125, verified by HogQL queries against live traffic I generate
  (tagged internal), plus the three dashboards existing and rendering.
- JobLens: `make check` green, deploy health-gated, CSP unchanged on live responses, privacy copy live.
- Portfolio: live on Vercel and Amplify, QA clean, events arriving.
- Skills/docs updated (portfolio-site-deploy, joblens-build) with the analytics facts.

## 11. Left to the builder

Exact code structure inside `joblens/analytics.py`; the rewrite path name; dashboard layout details; property bucket
edges (`jd_chars`, note `chars`); which existing log lines become events beyond the catalogue when an obvious gap
appears (record any addition in the ledger).
