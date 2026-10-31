# REDESIGN_PLAN-2: building "Cited" into the real app

Spec: [DESIGN.md](../../DESIGN.md) v2. Why: [DIRECTION-2.md](DIRECTION-2.md). Reference build: the static prototype in
[prototype-2/](prototype-2/) (`styles.css` is the CSS to port; `landing.html`, `feed.html`, `report.html` are the
markup to port; `shots/*-1440.png` and `*-390.png` are the visual acceptance targets).

Constraints that hold in every wave: server-rendered Jinja + HTMX (vendored), no JS framework, no build step; CSP
`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`
(no inline scripts, no `on*` handlers, no CDN); Lighthouse mobile Performance ≥ 90, Accessibility / Best Practices /
SEO ≥ 95; WCAG 2.1 AA; keyboard operable; `prefers-reduced-motion` respected; long company names, INR/USD/EUR/BRL
and non-Latin place names never break a layout; `make check` and `make scorecard` stay green; no real user data in
any screenshot.

## How to ship it

Four waves, each shippable on its own. Wave 1 swaps the token layer for the whole site, so pages not yet rebuilt
inherit the new colours and fonts through the tokens (their old components keep working until their wave replaces
them). Each wave ends with the same gate:

1. **Screens:** render the wave's pages at 1440 and 390 px (local headless Chromium, as in DESIGN.md's prototype
   step) with the demo persona and compare side by side with the prototype shots; look at every render.
2. **Lighthouse mobile** on the wave's pages (local, throttled): Performance ≥ 90, Accessibility, Best Practices and
   SEO ≥ 95. Record the four numbers in the wave's commit message or build log.
3. **Tests:** `make check` green. Tests that pin markup are updated deliberately in the same commit: the new assert
   states the v2 contract (shape + word, one score, token present, cap line), never a deletion to make it pass.
4. **Keyboard + reduced motion:** tab through the page; popovers open on focus and close with Esc; with reduced
   motion, nothing animates.
5. **Guards:** `grep -R "text-transform\|#0A84FF\|optician\|duochrome\|lamp" joblens/web` is empty for the files the
   wave touched; no external URL in CSS or templates.

## Wave 1: tokens, fonts, top bar and footer, landing

Goal: the brand world changes everywhere at once; the landing is fully v2.

| File | Change |
|---|---|
| `joblens/web/static/fonts/public-sans.woff2` + `OFL-public-sans.txt` | add (copy from `docs/design/prototype-2/fonts/`; 27.0 KB subset) |
| `joblens/web/static/fonts/atkinson-mono.woff2` + `OFL-atkinson-mono.txt` | add (19.6 KB subset) |
| `joblens/web/static/fonts/optician-sans.woff2`, `OPTICIAN-SANS-LICENSE.md`, `atkinson-400.woff2`, `atkinson-400i.woff2`, `atkinson-700.woff2` | remove once no CSS references them (end of the wave) |
| `joblens/web/static/app.css` | replace the `:root` token block with DESIGN.md v2 tokens (paper, ground, ink, ink-2, ink-3, rule, rule-strong, lens, lens-deep, lens-tint, strong/partial/gap + tints, brand-ink, brand-amber, on-ink); two `@font-face` rules; base type (Public Sans, tabular figures), selection, caret, focus ring (2 px lens), scrollbar colour, links; buttons, chips, icon button, top bar, menu disclosure, demo strip, footer, landing sections from `prototype-2/styles.css`. Map legacy variables used by not-yet-rebuilt components (`--room`, `--chart`, `--lamp`, …) onto v2 values for the transition, then delete them in wave 4. |
| `joblens/web/templates/base.html` | preload the two fonts (and only those); top bar: lockup (J-loupe 28 px, colourway a), nav with `aria-current`, the meter, Sign in / account button; `<details class="menu-m">` for ≤ 860 px; footer (paper; ink on the landing); `theme-color` stays the brand ink. |
| `joblens/web/templates/_macros.html` | `brand_mark()` lockup sizes (28/26/22 px); new macros: `verdict(kind)` (16 px SVG + word), `token(line_id, quote, source)` (link + popover), `meter(left, total)`, `score(n, state, cap)` |
| `joblens/web/templates/landing.html` | rebuild per prototype `landing.html`: hero (headline, intro, both actions, fine print), annotated specimen card (fictional), "Which is clearer, 1 or 2?", "How the 100 points split", sources and **live** counts with sync time (from the stats context, never hardcoded), six promises, ink close band |
| `joblens/web/templates/partials/demo_banner.html` | one-line demo strip (long and short copy) |
| `joblens/web/static/app.js` | small: Esc closes an open popover or the menu; popover flips below/clamps inside the viewport on narrow screens. No behaviour change otherwise. |

Acceptance (wave 1):
- `/` at 1440 and 390 matches `shots/landing-1440.png` and `landing-390.png` in structure, type and colour; the live
  counts render from data; no tinted bands (paper and ink only).
- Every other page renders in Public Sans with v2 colours and the new top bar/footer; no Optician Sans, no lamp yellow,
  no duochrome red/green left on any page (the old feed gauge may remain, in v2 verdict colours, until wave 2).
- Fonts: two woff2 files preloaded, both served immutable; total ≤ 50 KB.
- Lighthouse mobile on `/`: ≥ 90 / 95 / 95 / 95.
- Tests likely to change: `test_redesign_shell.py::test_landing_renders_the_chart_hero` (chart hero → specimen with a
  token and a cap bar); `test_static_caching.py::test_fonts_are_immutable_and_preloads_match_css` (new font list);
  `test_redesign_pages.py::test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls` (new token names; the
  transition aliases must be allowed until wave 4 or the rule relaxed for that wave);
  `test_redesign_shell.py::test_brand_favicon_is_the_j_loupe` and `::test_stylesheet_requests_nothing_external` must
  pass unchanged.

## Wave 2: feed, cards, deep-check bar

Goal: one score per job with its state word; compact cards; the batch deep check; three or more cards per 844 px.

| File | Change |
|---|---|
| `joblens/web/templates/feed.html` | page head ("Your ranked jobs" + "Edit profile and preferences"); filters as a desktop `<aside>` and a phone `<details>` ("Filters · 2 active"); results header with the one explanation of estimate vs checked (with an example token); list as `<ol class="jobs">` |
| `joblens/web/templates/partials/job_card.html` | compact card per prototype: score block via `score()` macro (number, "estimate"/"checked", "capped"; bar with cap tick; one screen-reader sentence), title link, company · place · workplace, meta row (age first; fresh = dot + 600; applicants; pay as posted; "via source" or "From your Gmail alert"), one icon action, **one** evidence line: checked = verdict + requirement + quote + token (+ cap line or "All N must-haves backed"); estimate = "Closest overlap: …"; closed = muted + note. Remove the per-card "not deep-checked" sentence, skill pills and the 11-tick gauge. |
| `joblens/web/templates/partials/save_button.html` | icon toggle with `aria-pressed` and an object-specific `aria-label` |
| `joblens/web/templates/partials/deep_check.html` | deep-check bar: "Deep check · N of your top 10 are checked." + cost line before the action ("Checking the other 6 uses 1 of the 2 left today. Signed-in checks are unlimited.") + meter + "Deep check top 10"; running state with progress in a polite live region; done state tallies by score range and capped count (replaces the High/Medium/Low band counts); limit and AI-unavailable states per DESIGN.md |
| `joblens/web/templates/partials/feed_results.html`, `feed_more.html`, `more_button.html`, `filter_count.html`, `your_jobs.html`, `fit_badge.html`, `llm_banner.html` | port to the v2 classes; `fit_badge` becomes the state word + bar (no separate badge); `your_jobs` uses the "Your job · only you see it" tag; fallback banners say "estimate" instead of "match score" |
| `joblens/web/templates/sample.html`, `demo_confirm.html` | same card and header components; `/demo` and `/jobs/sample` open with their top 10 already checked (cached deep check for the fictional persona; RESEARCH-2 P0 #5) |
| `joblens/web/static/app.css` | feed grid, filters, chips, results header, deep-check bar, `.job` compact card (desktop column and phone strip), `.fresh`, `.tag.yours`, closed state, `.tok`/`.pop`, `.v` verdict marks |
| `joblens/web/static/app.js` | only if the save toggle's optimistic state or the deep-check polling hook needs new selectors |

Acceptance (wave 2):
- `/demo` at 1440 and 390 matches `shots/feed-1440.png` / `feed-390.png`: six card kinds render (checked, checked +
  capped, estimate, closed, Your job, fresh), each with one icon action and no repeated sentence; phone cards measure
  ≤ 240 px with real data (≥ 3 per 844 px), long company names wrap without overflow.
- The first frame of `/demo` and `/jobs/sample` shows at least three cited lines with tokens.
- Keyboard: every card's title, token and save are reachable; token popovers open on focus.
- Lighthouse mobile on `/demo` and `/jobs/sample`: ≥ 90 / 95 / 95 / 95; `/jobs/sample` keeps its full SEO.
- Tests likely to change: `test_redesign_shell.py::test_gauge_fills_to_the_score_and_marks_the_cap` (gauge → bar with
  cap tick; keep the contract "fill = score, cap marked"), `::test_vmark_carries_shape_and_word` (new `.v` markup; same
  shape + word contract), `::test_fit_block_quotes_the_credited_line_and_names_the_cap` (token + cap line);
  `test_sample_feed.py::test_sample_feed_shows_ranked_cards_banner_and_ctas` (banner copy, CTAs);
  `test_feed_userjobs.py` (screen-reader text "match score N out of 100" → "Score N out of 100, estimate");
  `test_web_pages.py` fallback banner asserts ("showing match score" → "showing the estimate", "3 jobs fell back …");
  `test_qa_run11.py` deep-check copy ("free AI checks" → "free deep checks"); `test_ai_trial.py` limit copy
  ("You've used today's 3 free AI checks." → the DESIGN.md limit sentence).

## Wave 3: job page, JD Fit report, Check a JD

Goal: the fit receipt, evidence map, bullets and talking points; one score on the job page.

| File | Change |
|---|---|
| `joblens/web/templates/job.html` | full job header (breadcrumb, display-job title, company line, meta row, "Apply on the original site" + "Save"); "What they ask / what you have" (evidence map or upload prompt) **above** the posting; the posting keeps its own headings and bullets; rail after content on phones |
| `joblens/web/templates/fit_report.html`, `partials/fit_report_body.html` | summary panel (score-report + state, 12 px bar with cap tick, hatched unreachable zone, dotted uncapped mark, tallies "5 strong · 2 partial · 1 gap, a must-have", cap note); **fit receipt** `<table>` (row groups, "x of N" points, cap line, ruled total); evidence map rows; tailored bullets with guard results; gap talking points; rail (track, deep checks with meter, where it was seen) |
| `joblens/web/templates/partials/fit_resume_choice.html`, `fit_trial_cost.html`, `fit_trial_signin.html` | v2 forms and copy; the cost line before the action ("Uses 1 of your 2 deep checks left today"); the limit state; sign-in buttons per provider branding |
| `joblens/web/templates/check.html` | paste box or link, "Check this posting", same report components |
| `joblens/web/static/fit.css` | rewrite for the receipt, evidence map (wire 64 px, verdict-coloured, dashed partial, none for gap), bullets, talking points, summary bar; phone layouts (receipt rows two lines, wire hidden) |
| `joblens/web/static/fitmap.js` | keep only if the wire map still needs measuring; the v2 map is CSS-only per row, so this file likely goes |
| `joblens/web/static/app.css` | report grid + rail, `.panel`, `.capnote`, the one authored motion (score bar fill, reduced-motion off) |

Acceptance (wave 3):
- `/jobs/{id}/fit` for the demo persona at 1440 and 390 matches `shots/report-1440.png` / `report-390.png`: receipt
  numbers share one right edge, the cap is its own line, the total is ruled off, the popover stays inside 390 px.
- No page shows two numbers for one job ("Match score" + "fit score"): one score, its state word, its cap.
- Lighthouse mobile on a job page and a report: ≥ 90 / 95 / 95 / 95.
- Tests likely to change: `test_redesign_report.py::test_summary_uses_the_cap_gauge_and_tallies` (gauge → bar +
  tallies), `::test_report_emits_the_wire_map_class_contract` (new evidence-map classes),
  `::test_tailored_bullets_and_talking_points_markup`, `::test_states_generating_fallback_error_and_limit` (copy),
  `::test_job_detail_renders_the_report_grid_wire_map_and_side_rail`, `::test_job_detail_banners_and_no_fit_state`;
  `::test_inline_citation_is_always_server_rendered` and `::test_report_assets_are_csp_safe` must pass unchanged.
  `test_jdfit_report.py` (about 14 asserts on "free AI check(s)" and "Match score" copy: rename to "deep check(s)"
  and "estimate" deliberately); `test_redesign_pages.py::test_job_page_shows_the_free_check_meter` (meter markup
  "●●○ 2 left today"); `test_web_pages.py` "Evidence map" + "Match score" assert; `test_job_detail.py` (run; update
  only markup pins).

## Wave 4: saved, tracker, connect/sign-in, account, privacy/terms, errors, empty and limit, 404

Goal: every remaining page in v2; legacy tokens and classes deleted.

| File | Change |
|---|---|
| `joblens/web/templates/saved.html`, `partials/saved_row.html` | compact cards with a stage `<select>`; empty state "Nothing saved yet." |
| `joblens/web/templates/tracker.html`, `partials/board.html` | five stage columns ≥ 1061 px, stage-grouped list below; moves by select/buttons with a live-region announcement; empty state |
| `joblens/web/templates/connect.html` | paper/ink top band ("Bring every alert into one ranked list."), Gmail read-only sync, the extension, paste-a-link, sign-in buttons (Google, GitHub; LinkedIn "coming soon"), each with what is stored |
| `joblens/web/templates/account.html` (**new**, signed-in users) + route `GET /account` (and the POSTs it needs) | email; sign-in methods with add/remove (at least one must remain); what is stored and where, with retention; "Sign out"; "Delete my account and data" linking to the confirmation |
| `joblens/web/templates/start.html`, `profile.html`, `partials/profile_form.html` | v2 forms (labels above, help below, errors that name the fix), file input inside the upload button |
| `joblens/web/templates/privacy.html`, `terms.html` | Read mode: one 68ch column, h2 per section, last-updated date |
| `joblens/web/templates/delete.html` | one panel naming what goes; the action is an ink primary button labelled with the consequence ("Delete everything now"), not a verdict colour |
| `joblens/web/templates/error.html` | 404 "This page isn't here" + links; 500 "Something broke on our side" + "Try again" |
| `joblens/web/static/app.css` | saved, tracker, connect, account, legal, forms, states; **delete** the transition aliases (`--room`, `--chart`, `--lamp`, duochrome) and any unused v1 class |

Acceptance (wave 4):
- Each page at 1440 and 390 follows DESIGN.md (no prototype shot exists for these: compare to the components and
  Operate rules); every form control labelled (`test_template_form_controls_are_labelled` passes); account works for a
  signed-in user and is not reachable by guests.
- Lighthouse mobile on `/saved`, `/tracker`, `/connect`, `/privacy`, the 404: ≥ 90 / 95 / 95 / 95.
- `grep` finds no v1 token or class names in `joblens/web/`.
- Tests likely to change: `test_redesign_pages.py::test_connect_opens_with_the_room_band` (room band → v2 top band),
  `::test_404_is_the_mini_chart_with_one_home_button` (mini chart → heading + links),
  `::test_delete_is_one_panel_with_a_gap_coloured_action` (gap colour is for verdicts only → ink action with the
  consequence in its label), `::test_legal_pages_are_read_mode`, `::test_saved_rows_and_empty_states`,
  `::test_tracker_has_stage_tabs_outside_the_board_and_announces_moves`,
  `::test_start_is_one_panel_with_the_drop_target_and_the_sample_link`,
  `::test_profile_page_keeps_the_form_and_uses_the_page_head`, `::test_css_has_no_alias_tokens_has_tab_rules_and_no_external_urls`
  (back to strict: no aliases); `test_tracker.py` (run; update markup pins only); new tests for `/account`
  (guest gets a redirect, signed-in sees email and methods, cannot remove the last method, delete link present).

## Existing tests likely to need deliberate updates (all waves)

| Test file | Why | Wave |
|---|---|---|
| `tests/test_redesign_shell.py` (6 tests) | pins the v1 gauge, `vmark`, Optician Sans/chart hero, lamp | 1, 2 |
| `tests/test_redesign_pages.py` (10 tests) | room band, mini-chart 404, gap-coloured delete, meter wording, CSS token rules | 1, 3, 4 |
| `tests/test_redesign_report.py` (8 tests) | cap gauge, wire-map class contract, report grid and rail markup, state copy | 3 |
| `tests/test_jdfit_report.py` (23 tests; ~14 copy asserts) | "free AI check(s)" and "Match score" copy | 3 |
| `tests/test_qa_run11.py` (10 tests) | "free AI checks" cost and limit copy | 2, 3 |
| `tests/test_ai_trial.py` (12 tests; 2 copy asserts) | limit sentence | 2 |
| `tests/test_web_pages.py` (16 tests; ~5 asserts) | "Match score" fallback banners, "Evidence map" | 2, 3 |
| `tests/test_feed_userjobs.py` (6 tests; 1 assert) | screen-reader score sentence | 2 |
| `tests/test_sample_feed.py` (6 tests; 1-2 asserts) | banner and card markup | 2 |
| `tests/test_static_caching.py` (7 tests) | font files and preloads | 1 |
| `tests/test_job_detail.py`, `tests/test_tracker.py`, `tests/test_launch_readiness.py`, `tests/test_scorecard.py`, `tests/test_security_http.py` | run each wave; expected to pass; update only markup pins, never security or CSP asserts | 1-4 |

## Risks and how the plan handles them

- **Half-redesigned site between waves:** wave 1's token aliases keep old components coherent; each wave deletes what
  it replaced; wave 4 removes the aliases.
- **Copy renames ripple through tests** ("free AI check" → "deep check", "match score" → "estimate"): do each rename
  once per wave, in the template and its tests in the same commit, and grep for leftovers.
- **Font metrics shift layouts** (Public Sans is narrower than Atkinson): re-render every page in wave 1, not only the
  landing; fix overflow before shipping.
- **Lighthouse performance:** two preloaded fonts (46.6 KB), no new JS beyond a few lines in `app.js`, no images in
  the hero (the specimen is HTML), so the budget is unchanged or better.
- **Owner decisions pending** (DIRECTION-2 §7): the type change and the batch-quota wording; neither blocks wave 1's
  structure (the text face is one token and one file).
