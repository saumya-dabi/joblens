# Plan D: build the "Cited" redesign into the app, plus returning-user UI and the account page

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. One implementer at a time
> in the `redesign` worktree; task reviewer after each task; one whole-branch review per wave before it merges.

**Goal:** ship DESIGN.md v2 ("Cited") to every page of https://getjoblens.vercel.app in four shippable waves, then the
returning-user flows and `/account` (spec §7) once Plan A is on main.

**Authority:** spec `docs/superpowers/specs/2026-10-31-joblens-aws-supabase-redesign-design.md` (§7, §9, §11) >
`DESIGN.md` v2 > `docs/design/REDESIGN_PLAN-2.md` (the file-by-file build list, per-wave acceptance and the tests each
wave changes; every task below cites its rows) > the static prototype `docs/design/prototype-2/` (`styles.css` is the
CSS to port, `landing.html` / `feed.html` / `report.html` the markup, `shots/*.png` the visual targets).
Owner decisions (Saumya, 31 Oct): preview approved; type = Public Sans (text) + Atkinson Hyperlegible Mono (line ids
only); J-loupe colourway (a) unchanged.

## Global constraints

- Worktree `/home/opc/projects/joblens-wt/redesign` (branch `redesign`); terminal `workdir=` that path. Never touch the
  live checkout `/home/opc/projects/joblens` or the other worktrees. Before tests or a scratch server:
  `unset JOBLENS_DB_PATH JOBLENS_ORIGIN_KEY JOBLENS_READ_ONLY JOBLENS_REQUIRE_SECRET`. Scratch servers run in the
  background on a free port against a scratch DB copy (the terminal refuses foreground commands containing `uvicorn`);
  kill them by PID, never `pkill -f`.
- Server-rendered Jinja + vendored HTMX; no JS framework, no build step. CSP `default-src 'self'; script-src 'self';
  style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`: no inline scripts, no `on*` handlers, no
  CDN, no external URL in CSS or templates. Static assets referenced through `static()` (?v=mtime) so edge caches
  refresh.
- WCAG 2.1 AA, keyboard operable (popovers open on focus, close on Esc), `prefers-reduced-motion` respected, no
  `text-transform`/all-caps, sentence case. Long company names, INR/USD/EUR/BRL and non-Latin place names never break a
  layout. Verdict = shape + word + colour (strong #005766, partial #4A5260, gap #BD400D); lens blue #2348C9 is the only
  accent; gap colour is for verdicts only (never for buttons). No real user data in any screenshot (demo persona only).
- Every wave ends with REDESIGN_PLAN-2's gate: renders at 1440 and 390 px of the wave's pages compared with the
  prototype shots (vision check; a PNG under ~60 KB is a blank page), Lighthouse mobile ≥ 90 / 95 / 95 / 95 on the
  wave's pages (same runner as `scripts/scorecard_measure.py` S6, against a scratch server), `make check` green, the
  keyboard/reduced-motion pass and the grep guards. Tests that pin markup change deliberately in the same commit (the
  new assert states the v2 contract); never weaken a security, CSP or privacy assert.
- Copy renames ("free AI check" -> "deep check", "match score" -> "estimate") happen once per wave in templates and their
  tests together; grep for leftovers.
- Decision records in `docs/DECISIONS.md` (DR-018..021 belong to Plans A/B): DR-022 one score per job with a state
  (estimate / checked) and the cap on the same bar (Task D4); DR-023 type: Public Sans + Atkinson Hyperlegible Mono,
  evidence DIRECTION-2 §4 (Task D1); DR-024 direction "Cited": citation token, verdict by shape + word + colour, lens
  blue accent (Task D3).
- Shipping: a wave merges to `main` only after its gate and a whole-branch review of the wave. Until the AWS cutover
  (Plan B B11) the live API renders templates/static files straight from the Oracle main checkout, so the merge is live
  at once: merge, `make check` in the main checkout, `sudo systemctl restart joblens-api`, then curl `/`,
  `/jobs/sample`, `/check`, `/privacy`, `/connect`, `/healthz` (200) and `/demo` (303); on any failure revert the merge
  on main, restart, re-check. After the cutover ship with `make deploy REF=<sha>` (Plan B B5). Merge `main` into
  `redesign` before each wave starts.

## Wave 1: tokens, fonts, top bar and footer, landing (REDESIGN_PLAN-2 "Wave 1")

### Task D1: Fonts, tokens and base styles

**Files:** add `joblens/web/static/fonts/public-sans.woff2`, `atkinson-mono.woff2` + their OFL files (copy from
`docs/design/prototype-2/fonts/`; check the OFL text); modify `joblens/web/static/app.css` (`:root` token block per
DESIGN.md v2 front-matter, two `@font-face` rules, base type with tabular figures, selection, caret, 2 px lens focus
ring, links; transition aliases mapping legacy variables `--room`, `--chart`, `--lamp`, ... onto v2 values),
`joblens/web/templates/base.html` (preload exactly these two fonts), `docs/DECISIONS.md` (DR-023).
**Tests first:** update `tests/test_static_caching.py::test_fonts_are_immutable_and_preloads_match_css` to the new font
list; adjust `tests/test_redesign_pages.py::test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls` so the
transition aliases are allowed until Task D11 (say so in the test).
**Acceptance:** every page renders in Public Sans with v2 colours (render `/`, `/jobs/sample`, `/check`, `/privacy` at
390 and look); the two fonts total ≤ 50 KB and are served immutable; old font files stay until D11.
**Commit:** `redesign: v2 tokens and fonts (Public Sans + Atkinson Mono), DR-023`

### Task D2: Top bar, footer and shared macros

**Files:** `base.html` (lockup J-loupe 28 px colourway a, nav with `aria-current`, meter, Sign in / account button,
`<details class="menu-m">` for ≤ 860 px, footer), `_macros.html` (`brand_mark()` sizes 28/26/22; new macros
`verdict(kind)`, `token(line_id, quote, source)`, `meter(left, total)`, `score(n, state, cap)` exactly as DESIGN.md
v2 components), `partials/demo_banner.html` (one-line strip), `app.js` (Esc closes popover/menu; popover clamps inside
the viewport), `app.css` (buttons, chips, icon button, top bar, menu, demo strip, footer).
**Tests first:** a new `tests/test_redesign_v2_shell.py` pinning the macro contracts (verdict = svg + word; token =
link + popover with `aria-describedby` unique per page; meter text "●●○ 2 left today"; score = number + state word +
cap tick + one screen-reader sentence); `test_brand_favicon_is_the_j_loupe` and
`test_stylesheet_requests_nothing_external` pass unchanged.
**Commit:** `redesign: v2 top bar, footer and component macros`

### Task D3: Landing (and the wave-1 gate)

**Files:** `joblens/web/templates/landing.html` rebuilt per `prototype-2/landing.html` (hero headline, intro, both
actions, fine print; fictional specimen card with score + cap bar, title, one cited line with `[L4]`, one gap; "Which
is clearer, 1 or 2?"; "How the 100 points split"; sources with LIVE counts and sync time from the existing stats
context, never hard-coded; six promises; ink close band), `app.css` landing sections, `docs/DECISIONS.md` (DR-024).
**Tests first:** replace `test_redesign_shell.py::test_landing_renders_the_chart_hero` with a v2 contract test (specimen
has a token and a cap bar; counts come from the context: render with two different stats and assert both numbers).
**Gate:** the wave-1 gate above on `/` (shots `landing-1440.png`, `landing-390.png`) plus a 390 px render of every
other page for font-metric overflow; Lighthouse on `/`.
**Commit:** `redesign: v2 landing (Cited), DR-024`; then the wave review and the merge per Global constraints.

## Wave 2: feed, cards, deep-check bar (REDESIGN_PLAN-2 "Wave 2")

### Task D4: Compact job card and feed page

**Files:** `feed.html` (page head, filters as desktop `<aside>` / phone `<details>` "Filters · N active", results header
with the ONE estimate-vs-checked explanation, `<ol class="jobs">`), `partials/job_card.html` (score via `score()`,
title link, company · place · workplace, meta row, one icon action, one evidence line; remove the per-card
"not deep-checked" sentence, skill pills and the 11-tick gauge), `partials/save_button.html` (icon toggle,
`aria-pressed`, object-specific `aria-label`), `fit_badge.html` (state word + bar), `your_jobs.html` ("Your job · only
you see it"), `app.css` feed grid/cards, `docs/DECISIONS.md` (DR-022).
**Tests first:** REDESIGN_PLAN-2 wave-2 list (`test_gauge_fills_to_the_score_and_marks_the_cap` -> bar with cap tick,
same contract; `test_vmark_carries_shape_and_word`; `test_fit_block_quotes_the_credited_line_and_names_the_cap`;
`test_feed_userjobs.py` screen-reader sentence "Score N out of 100, estimate").
**Acceptance:** phone cards ≤ 240 px with real data; at 390 x 844 the first job card's title is visible without
scrolling (the explanation collapses to a one-line disclosure on phones if needed — operator finding on feed-390).
**Commit:** `redesign: v2 feed and compact job cards, DR-022`

### Task D5: Deep-check bar and feed partials

**Files:** `partials/deep_check.html` (bar copy and states per DESIGN.md: cost line before the action, meter,
"Deep check top 10", running state in a polite live region, done tallies by score range + capped count, limit and
AI-unavailable states), `feed_results.html`, `feed_more.html`, `more_button.html`, `filter_count.html`,
`llm_banner.html` (copy "estimate"), `app.css`.
**Tests first:** `test_web_pages.py` fallback-banner copy, `test_qa_run11.py` ("free deep checks"), `test_ai_trial.py`
limit sentence, plus a test per bar state. The batch still costs one guest check per batch (match/api.py), unchanged.
**Commit:** `redesign: v2 deep-check bar and feed partials`

### Task D6: Pre-checked demo and sample feeds (and the wave-2 gate)

**Files:** a cached deep check for the fictional persona's top 10 (computed by an offline/background step, e.g. a CLI
command or the warmup thread, stored in the existing caches) so `/demo` and `/jobs/sample` open with cited lines;
`sample.html`, `demo_confirm.html` ported to the v2 components.
**Rules:** a page view never spends a visitor's free check or the site-wide AI budget (`trial.py`); if the cache is
cold the pages show estimates, never an error; `/jobs/sample` keeps its full SEO, private feeds stay noindex.
**Tests first:** the first frame of `/demo` and `/jobs/sample` shows ≥ 3 cited lines with tokens when the cache is warm;
zero trial/budget rows are written by viewing them; cold cache -> estimates.
**Gate:** wave-2 gate on `/demo` and `/jobs/sample` (shots `feed-1440.png`, `feed-390.png`); Lighthouse on both.
**Commit:** `redesign: demo and sample feeds open pre-checked`; then the wave review and the merge.

## Wave 3: job page, JD Fit report, Check a JD (REDESIGN_PLAN-2 "Wave 3")

### Task D7: Job page

**Files:** `job.html` (header, "What they ask / what you have" above the posting, posting keeps its headings and
bullets, rail after content on phones), `app.css` report grid + rail.
**Tests first:** `test_redesign_report.py::test_job_detail_renders_the_report_grid_wire_map_and_side_rail` and
`::test_job_detail_banners_and_no_fit_state` to the v2 contract; `test_job_detail.py` passes (markup pins only).
**Commit:** `redesign: v2 job page`

### Task D8: Fit report, receipt and Check a JD (and the wave-3 gate)

**Files:** `fit_report.html`, `partials/fit_report_body.html` (summary panel, fit receipt `<table>` with row groups,
"x of N" points sharing one right edge, the cap as its own line, ruled total; evidence-map rows; tailored bullets with
guard results; gap talking points; rail), `fit_resume_choice.html`, `fit_trial_cost.html`, `fit_trial_signin.html`,
`check.html`, `fit.css` rewrite, remove `fitmap.js` if the CSS-only map no longer needs it.
**Tests first:** REDESIGN_PLAN-2 wave-3 list (`test_redesign_report.py` summary/wire-map/bullets/states tests to v2;
`test_jdfit_report.py` copy renames; `test_redesign_pages.py::test_job_page_shows_the_free_check_meter` -> "●●○ 2 left
today"); `test_inline_citation_is_always_server_rendered` and `test_report_assets_are_csp_safe` pass unchanged.
**Acceptance:** no page shows two numbers for one job; popovers stay inside 390 px.
**Gate:** wave-3 gate on a demo job page and its report (shots `report-1440.png`, `report-390.png`).
**Commit:** `redesign: v2 fit receipt and report`; then the wave review and the merge.

## Wave 4: remaining pages and cleanup (REDESIGN_PLAN-2 "Wave 4", minus `/account`, which moves to Task D12)

### Task D9: Saved, tracker, start and profile

**Files:** `saved.html`, `partials/saved_row.html`, `tracker.html`, `partials/board.html`, `start.html`,
`profile.html`, `partials/profile_form.html`, `app.css`.
**Tests first:** `test_redesign_pages.py::test_saved_rows_and_empty_states`,
`::test_tracker_has_stage_tabs_outside_the_board_and_announces_moves`,
`::test_start_is_one_panel_with_the_drop_target_and_the_sample_link`,
`::test_profile_page_keeps_the_form_and_uses_the_page_head` to v2; `test_template_form_controls_are_labelled` passes.
**Commit:** `redesign: v2 saved, tracker, start and profile`

### Task D10: Connect and legal pages

**Files:** `connect.html` (v2 top band, Gmail read-only sync, extension, paste-a-link, sign-in buttons per provider
branding with what each stores; copy states that saves, tracker, your jobs and real uploads move into the account at
sign-in and the demo does not — Plan A A2), `privacy.html`, `terms.html` (read mode: one 68ch column, h2 per section,
last-updated date; facts unchanged in this task — the AWS/Supabase facts land with Task D12).
**Tests first:** `test_connect_opens_with_the_room_band` -> v2 top band; a test pinning the demo sentence on connect;
`test_legal_pages_are_read_mode`.
**Commit:** `redesign: v2 connect and legal pages`

### Task D11: Delete, errors, 404 and removal of v1 (and the wave-4 gate)

**Files:** `delete.html` (one panel; ink primary action labelled with the consequence), `error.html` (404 "This page
isn't here" + links; 500 "Something broke on our side" + "Try again"), `app.css` (delete the transition aliases and
every unused v1 class), remove `optician-sans.woff2`, `OPTICIAN-SANS-LICENSE.md`, `atkinson-400*.woff2`,
`atkinson-700.woff2`.
**Tests first:** `test_404_is_the_mini_chart_with_one_home_button` -> heading + links;
`test_delete_is_one_panel_with_a_gap_coloured_action` -> ink action with the consequence;
`test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls` back to strict.
**Gate:** wave-4 gate on `/saved`, `/tracker`, `/connect`, `/privacy`, the 404; `grep` finds no v1 token or class.
**Commit:** `redesign: v2 delete, errors and 404; v1 tokens removed`; then the wave review and the merge.

## Wave 5: returning users and the account page (spec §7; starts after Plan A is merged to main and main is merged into `redesign`)

### Task D12: Account page, account menu and privacy facts

**Files:** route `GET /account` (signed-in only; guests 303 to `/connect`) + `account.html`: email; connected sign-in
methods with add (Plan A A4 `GET /auth/login/{provider}?link=1`) and remove (`POST /auth/unlink/{provider}`; the last
method cannot be removed, show A4's copy); what is stored and where (AWS Mumbai server; encrypted copy in Supabase,
Ireland), last sign-in, "Sign out", "Delete my account and data" -> the confirmation; top-bar account menu;
`privacy.html` facts per spec §7 (AWS hosting, Supabase as processor + region, what is encrypted vs plaintext,
retention: signed-in data kept until the user deletes it, guests 24 h, backups up to 7 days, deletion).
**Rule:** the AWS lines ship only after the Plan B cutover; until then say what is true (Oracle VM, India).
**Tests first:** guest gets the redirect; signed-in sees email and methods; cannot remove the last method; the link
and unlink controls point at A4's routes; delete link present; privacy facts pinned.
**Commit:** `accounts: /account page and privacy facts (spec §7)`

### Task D13: Returning-user flows

**Files:** `/` for a signed-in user -> their feed with a dismissible "Welcome back, {first name}. {N} new matches since
{last visit}." (Plan A A3 `prev_seen(conn, uid)`); guest with a live session on `/` -> slim "Continue where you left
off" bar with the time left before deletion and "Sign in to keep it"; inline, dismissible sign-in invitations shown at
most once per moment (after the first feed renders, on the first save, on tracker and saved, on the session-ended
page) stating what is kept, that it is free, and one-click deletion; a signed-in user with a real profile who opens
`/demo` goes to `/jobs/sample` instead of the replace-confirm page (Plan A ledger). Crawlers and guests without a
session always get the landing.
**Tests first:** one test per flow, including the crawler case and the dismiss persistence.
**Gate:** wave gate on `/` (signed-in and guest), `/account`, a feed with the invitation; then the wave review and
the merge.
**Commit:** `accounts: returning-user flows (welcome back, continue, invitations)`

## Execution notes

- Order: D1 -> D2 -> D3 (merge) -> D4 -> D5 -> D6 (merge) -> D7 -> D8 (merge) -> D9 -> D10 -> D11 (merge) -> D12 -> D13
  (merge). Waves 1-4 have no Plan A dependency; wave 5 waits for Plan A on main.
- Targets: waves 1-3 live by 3 Nov; everything live before the Product Hunt launch gate (6 Nov 18:00Z). The operator
  recaptures the Product Hunt gallery shots after waves 2 and 3.
- Each task's implementer works from its brief (`brief.py PLAN D<n> OUTDIR`) and the REDESIGN_PLAN-2 rows it cites; it
  ports markup/CSS from the prototype instead of re-inventing it, and keeps reads lean (DESIGN.md sections it needs,
  not whole files).
