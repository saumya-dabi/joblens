# JobLens v3 redesign + sign-in popup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Ship today: a sign-in popup with every sign-in option (opened from every Sign in link and the two
action moments, never on load) and a rebuilt landing, feed (desktop list + detail pane) and page polish, inside
DESIGN.md v2 "Cited".

**Architecture:** Server-rendered Jinja + HTMX, one app.css/fit.css/app.js. The popup is a native `<dialog>` in
base.html with a `/signin` page as the no-JS fallback. The pane is a new HTMX partial route. Four lanes run in
parallel in separate git worktrees (branch per lane, all from `v3` BASE); the operator merges them into `v3`.

**Tech Stack:** FastAPI, Jinja2, HTMX 2.0.4, vanilla JS (ES5 style like app.js), plain CSS, pytest, Playwright /
headless Chromium for renders.

**Spec:** `docs/superpowers/specs/2026-11-03-joblens-v3-redesign-design.md` (read it whole; its Rulings section
binds).

## Global constraints

- Work ONLY in your lane's worktree (path in your dispatch). The live site serves `/home/opc/projects/joblens`:
  never edit it, never restart services, never deploy, never touch other worktrees, never `git push --force`.
- Always `unset JOBLENS_DB_PATH JOBLENS_ORIGIN_KEY JOBLENS_READ_ONLY JOBLENS_REQUIRE_SECRET` before tests or
  servers, and run python as `PYTHONPATH=$PWD .venv/bin/python` (the shared venv's editable install points at main).
  Verify: `PYTHONPATH=$PWD .venv/bin/python -c 'import joblens;print(joblens.__file__)'` prints your worktree.
- CSP: no inline `<script>`, no `on*=` attributes, no external URLs (fonts, images, scripts). Inline `style=""` is
  allowed but prefer classes.
- Every page works without JS. JS is progressive enhancement, ES5-compatible style matching app.js (IIFE, `var`,
  `Array.prototype.forEach.call`), no new libraries.
- DESIGN.md v2 tokens only (`var(--ink)`, `var(--lens)`, …). Lens blue is the only accent; verdict colours only for
  verdicts; amber only in the logo; sentence case; no all-caps; no eyebrows/kickers; no gradients, glass, coloured
  side stripes > 1 px, or hard offset shadows; shadows only `--shadow-pop` / `--shadow-specimen`.
- Touch targets ≥ 44 px on touch viewports (`@media (pointer: coarse)` or ≤ 600 px), ≥ 24 px on desktop. No
  horizontal overflow at 1440/768/390/375. Text ≥ 12 px rendered. WCAG AA contrast.
- CSS ownership to avoid merge conflicts: put your NEW rules in a clearly delimited block at the END of app.css:
  `/* ===== v3 <lane>: <what> ===== */ ... /* ===== end v3 <lane> ===== */`. You may edit existing rules only for the
  selectors your task owns (listed in your task). Same for app.js: one new function + one call in `init`/
  `DOMContentLoaded`, in a delimited block.
- Tests: new tests in `tests/test_v3_<lane>.py`. Update old tests that pin markup you deliberately changed (say so
  in the report); never delete a behaviour/security assertion (CSRF Origin check, SSRF guard, quota, AI opt-out
  order RD-D11-2, noindex on private pages, `?p=` on tokens, one score per job, feed order = shown score).
- `make check` green before every non-WIP commit (ruff check, ruff format --check, pytest). Run `ruff format` only
  on files you touched. Full suite ~10 min: run your new/affected tests first, full suite before the final commit.
- Scratch server for renders: `PYTHONPATH=$PWD .venv/bin/python scripts/v1_signoff_server.py PORT --slice-from
  /home/opc/projects/joblens/data/joblens.db --db .cache/v1_signoff/scratch.db` started with the terminal tool's
  `background=true` (it refuses foreground commands containing "uvicorn"); kill only your own PID by number, never
  `pkill -f`. Ports: lane A 8781, lane B 8782, lane C 8783, lane D 8784.
- Renders: `~/.venvs/pw/bin/python` with Playwright (Chromium installed), or the CDP helper `scripts/scorecard_cdp.py`.
  Shoot 1440x900 and 390x844 (full page), look at them with `vision_analyze` (it refuses a file after 3 loads; crop
  or tile into new files). A PNG under 60 KB is a blank render. Save shots in `.superpowers/v3/<lane>/shots/`.
- Commit WIP every ~15 min (`WIP v3-<lane>: ...`), final commit message given in your task. Push your branch:
  `GITHUB_TOKEN=$(grep -m1 '^GITHUB_TOKEN=' ~/.hermes/.env | cut -d= -f2-) git -c credential.helper='!f() { echo
  username=x-access-token; echo "password=$GITHUB_TOKEN"; }; f' push -u origin <branch>`. Never print secrets.
- Never dispatch subagents. On a rate/usage-limit error: commit WIP, reply `BLOCKED LIMIT`.
- Write your report to `.superpowers/v3/<lane>/report.md` (what changed per spec item, evidence: test names, shot
  paths, sweep result). Final reply under 12 lines: status, commits, test summary, concerns.

## Review focus

1. A guest with JS off clicks "Sign in" anywhere → `/signin?next=…` page with working provider links.
2. The popup opened from an HTMX-swapped element (deep-check bar after polling, a save button) still works
   (event delegation, not per-element listeners).
3. `next` survives: sign in from the demo feed / a job page returns there (`safe_next` + `_landing` rules).
4. The desktop pane never loads on phones; a narrow-then-wide resize does not break the list.
5. Private data: the pane route enforces `can_view_job` and only uses an owned `?p=`; private feeds stay noindex.

---

### Task A: Sign-in popup + /signin page (lane A, branch `v3-signin`)

**Files:**
- Create: `joblens/web/templates/partials/signin_body.html`, `joblens/web/templates/signin.html`,
  `tests/test_v3_signin.py`
- Modify: `joblens/web/templates/base.html` (top bar Sign in, footer Sign in, dialog include),
  `joblens/web/router.py` (`GET /signin`, `/account` guest redirect target, `_sign_in_providers` reuse,
  save-toggle HX-Trigger), `joblens/web/fit.py` (limit responses' HX-Trigger only if they render the limit),
  every template with a `/connect#signin` link or a per-provider "Sign in with X" button outside /connect and
  /account: `partials/notes.html`, `saved.html`, `partials/deep_check.html` (limit block only),
  `partials/fit_trial_signin.html`, `partials/fit_report_body.html` (sign-in offer only), `job.html` (meter box
  line only), `landing.html` (close band fine print only), `connect.html` (the `#signin` card per spec),
  `joblens/web/static/app.js` (dialog block), `joblens/web/static/app.css` (dialog block; existing `.btn-provider`
  rules), `joblens/web/static/app.js` `renderProviders` (connect card change).
- Update tests pinning `/connect#signin`: `tests/test_redesign_v2_shell.py:149`, `tests/test_web_pages.py:104`,
  `tests/test_returning_users.py:130,154`, `tests/test_web_pages.py:305` and any others `grep -rn "connect#signin\|
  Sign in with" tests/` finds.

**Interfaces:**
- Produces: `GET /signin?next=<path>` (200 HTML for guests, 303 → `/account` when signed in, noindex);
  `partials/signin_body.html` expects `providers` (list of `{id, name, enabled}`, from `_sign_in_providers`) and
  `signin_next` (a safe relative path); base.html context var `signin_next` = current path + query (computed in
  `render()`: `request.url.path` + (`?` + query if any), never `/signin` itself → `/`).
- Produces: any element `[data-signin]` (usually `<a href="/signin?next=…" data-signin>`) opens the dialog; optional
  `data-next="/p/12/feed"` overrides next; optional `data-signin-reason="save|limit"` picks the context line.
- Produces: HTMX responses may send header `HX-Trigger: {"jl-signin": {"reason": "save"}}` to open the dialog.
- Consumes: `auth.api.safe_next`, `PROVIDERS`, `credentials`, `provider_mark` macro, `brand_mark`, `icon`.

- [ ] **Step 1: failing tests** in `tests/test_v3_signin.py`:
  - `test_topbar_sign_in_opens_the_popup_and_works_without_js`: guest GET `/privacy` → top bar has
    `<a class="btn btn-secondary btn-signin" href="/signin?next=/privacy" data-signin>Sign in</a>` (exact class list
    may differ but must include `data-signin` and that href); the page contains exactly one
    `<dialog id="signin-dialog"` with `aria-labelledby="signin-h"`.
  - `test_dialog_lists_every_provider_with_next`: with Google+GitHub+LinkedIn keys configured (use the settings
    fixture pattern from `tests/test_account_page.py`), the dialog has three links
    `href="/auth/login/{id}?next=/privacy"` with visible text `Continue with Google|GitHub|LinkedIn`, in that order;
    with LinkedIn unconfigured, LinkedIn shows the "Coming soon" disabled form (no href).
  - `test_signed_in_pages_have_no_dialog`: a signed-in session (pattern from `test_account_page.py`) gets no
    `signin-dialog` and no `/signin` link in the top bar; `GET /signin` → 303 `/account`.
  - `test_signin_page_without_js`: guest `GET /signin?next=/jobs/sample` → 200, `noindex`, three provider links with
    `next=/jobs/sample`; `GET /signin?next=//evil.com` → links use `next=/`.
  - `test_no_connect_signin_links_left`: render `/`, `/saved`, `/check`, `/connect`, `/privacy`, a feed, a job page,
    the guest limit bar → none contains `href="/connect#signin"`, and every "Sign in" link carries `data-signin`.
  - `test_limit_bar_has_one_sign_in_button`: guest at the limit (pattern from the existing quota tests) → the
    deep-check bar has one `data-signin` link with `data-next="/p/{pid}/feed"` and no `/auth/login/` links.
  - `test_first_guest_save_triggers_the_popup_once`: HTMX POST `/saved/{id}` (header `HX-Request: true`) as a guest
    → response header `HX-Trigger` JSON has `jl-signin.reason == "save"`; the second save (same client, cookie kept)
    has no such trigger. Non-HTMX POST keeps the 303.
  - `test_dialog_js_contract`: app.js contains `showModal`, handles `[data-signin]` via delegation on `document`,
    listens for `jl-signin`, restores focus; app.css has the `.signin-dialog` block and a
    `prefers-reduced-motion` rule for it.
- [ ] **Step 2: run them, verify they fail.**
- [ ] **Step 3: implement.** Dialog: `<dialog id="signin-dialog" class="signin-dialog" aria-labelledby="signin-h"
  data-copy-save="Saved for 24 hours. Sign in to keep it." data-copy-limit="You've used today's 3 free deep checks.
  Sign in for unlimited.">` → inner `<div class="signin-panel">` holding the close button (`icon-btn`, aria-label
  "Close", `value="close"` inside `<form method="dialog">`), the context line `<p class="signin-reason" hidden>`, and
  `{% include "partials/signin_body.html" %}`. The body (shared with signin.html): brand mark, `<h2 id="signin-h">`
  (h1 on the page) "Sign in to JobLens", lede, provider list, reassurance list, fine print (copy in the spec).
  Google button: white, `#747775` 1 px border, ink text. app.js: delegation on `document` click for
  `[data-signin]` → if `typeof dlg.showModal === "function"`: preventDefault, rewrite provider hrefs' `next` param
  (from `data-next` or the link's own `next`), show the reason line when `data-signin-reason` is set, `showModal()`,
  focus first enabled provider; `close` event → focus opener. Backdrop click: `click` on the dialog where
  `e.target === dlg`. `document.body.addEventListener("jl-signin", …)` (htmx dispatches HX-Trigger events on the
  target element and they bubble; also listen on `document`). CSS: `.signin-dialog` 440 px panel, `--r-lg`,
  `--shadow-pop`, `::backdrop { background: rgb(15 20 25 / .55) }`, ≤ 600 px bottom sheet, 180 ms fade/rise,
  reduced-motion none, `html:has(.signin-dialog[open]) { overflow: hidden }`.
  Save trigger: in `save_toggle`, where the D13 `save` invite is appended for a guest's first HTMX save, ALSO set
  `out.headers["HX-Trigger"] = json.dumps({"jl-signin": {"reason": "save"}})`; keep the OOB note (it is the no-dialog
  fallback) but make its button `data-signin`.
  Limit trigger: the deep-check POST that comes back limited for a guest (router `_deep_response` / the limited
  render) sets `HX-Trigger` `{"jl-signin": {"reason": "limit"}}` — only on the response to the user's own POST, never
  on the 2 s polling GETs.
- [ ] **Step 4: tests pass; update the old tests listed above; full `make check`.**
- [ ] **Step 5: renders + browser check**: on the scratch server (port 8781), Playwright: open `/privacy` at 1440 and
  390, click top-bar Sign in → dialog visible, screenshot both; press Escape → closed, focus back on the button;
  open `/signin` with JS disabled (`java_script_enabled=False`) → screenshot. Vision-check the three shots.
- [ ] **Step 6: commit** `v3: sign-in popup (dialog + /signin fallback) from every Sign in link and the save/limit
  moments`, push `v3-signin`, write the report.

### Task B: Landing rebuild (lane B, branch `v3-landing`)

**Files:** Modify `joblens/web/templates/landing.html` (everything except the close-band fine-print link, which
lane A owns — leave that `<p class="fineprint">` line byte-identical), the landing rules in app.css (selectors under
`.page-home`, `.hero*`, `.specimen*`, `.sp*`, `.compare`, `.opt*`, `.points*`, `.counts`, `.promises*`, `.close`;
move edits into the v3 landing block where practical), `tests/test_v3_landing.py`; update landing-pinning tests
(`tests/test_redesign_d11.py` landing tests, `tests/test_redesign_shell.py`, `tests/test_launch_readiness.py` — keep
the RD-D11-2 order assertion: the AI opt-out input precedes the file input in DOM order and posts its value).

**Interfaces:** Consumes the existing context (`stats`, `view.COMPONENTS`, `CAP_ONE_GAP`, `GUEST_DAILY_LIMIT`) and
macros (`score`, `verdict`, `token`, `icon`). No route changes.

- [ ] **Step 1: failing tests** `tests/test_v3_landing.py`:
  - `test_hero_actions_sit_under_the_headline`: in the hero, the order is h1 → lede → the upload button and "Try with
    a sample resume" → the AI-step row → fine print; the AI opt-out `<input type="checkbox" name="use_llm">` still
    precedes the file input in DOM order (RD-D11-2) — so the AI row is placed visually below via CSS order/grid, OR
    the AI row sits between lede and buttons as one compact line; pick one and pin it.
  - `test_hero_shows_a_product_window_with_three_rows`: `.hero-window` (role="img" is wrong for interactive
    tokens; use `role="group"` + `aria-label="Example ranked feed, fictional"`) holds exactly 3 `.hw-row`s: one with
    `.onescore-state.is-checked` and a `[L` token, one with a capped gap line, one `is-estimate`; caption contains
    "Example" and "fictional".
  - `test_points_band_has_one_stacked_bar`: `#how` holds one `.pbar-stack` with 7 segments whose widths sum to 100%
    (read the inline `--w` or width values), and the table remains (accessibility).
  - `test_sources_are_chips`: when stats.sources exist they render as `<ul class="src-chips">` items.
  - `test_landing_has_no_null_meta`: the hero window rows don't print "Applicants not shared"/"Pay not stated".
- [ ] **Step 2: fail. Step 3: implement** per spec "Landing". The product window is a paper panel with a thin top
  bar (three 8 px rule-strong dots are NOT allowed — no fake browser chrome; use a header row "Your ranked jobs ·
  610 match" in caption type and the lens fresh dot) containing three compact rows that reuse the feed card look
  (score block + title + company line + one evidence line with `token()`), fictional Kestrel Pay / Northwind /
  Halcyon jobs for Alex Rivera. Keep the annotated specimen idea only if it fits; the margin-notes block may go (the
  window replaces it). Equal-height compare cards (`align-items: stretch`). Stacked bar: 7 segments, ink-to-ink-3
  tints (no new hues), labels under it on desktop, legend list on phones.
- [ ] **Step 4: renders** 1440/390 on port 8782, vision check, fix; `make check`.
- [ ] **Step 5: commit** `v3: landing rebuild (actions under the headline, live product window, one 100-point bar)`,
  push `v3-landing`, report.

### Task C: Feed + cards + desktop split view (lane C, branch `v3-feed`)

**Files:** Create `joblens/web/templates/partials/job_pane.html`, `tests/test_v3_feed.py`. Modify `feed.html`,
`partials/job_card.html`, `partials/fit_badge.html` (estimate line de-dupe only), `partials/feed_results.html`,
`partials/deep_check.html` (everything EXCEPT the limit block's sign-in buttons, which lane A owns — leave the
`{% if trial.providers %}…{% endif %}` block byte-identical), `partials/feed_filter_form.html`,
`joblens/web/router.py` (new pane route only, plus feed ctx keys), feed rules in app.css (`.feed-grid`, `.filters*`,
`.results*`, `.deepbar*`, `.job*`, `.job-card*`, `.meta`), app.js (pane block), `sample.html` (cards only, no pane),
`scripts/scorecard_cdp.py` (R7 desktop path). Update feed-pinning tests (`test_redesign_feed_cards.py`,
`test_redesign_feed_truth.py`, `test_sample_feed.py`, `test_qa_run11.py`, `test_redesign_d11.py` phone-card
budget tests) deliberately.

**Interfaces:**
- Produces: `GET /jobs/{job_id}/pane?p=<pid>` → 200 partial HTML (HTMX requests), 303 → `/jobs/{job_id}` otherwise;
  404 partial when `job_detail` returns None; registered BEFORE `/jobs/{job_id}` (route order), `noindex` header
  (`X-Robots-Tag: noindex`). Uses `job_detail(conn, job_id, profile_id=<owned pid or None>, owner=_owner(request),
  llm_enabled=...)` exactly as `job_page` does (copy its ownership logic; do not loosen it).
- Produces: feed list items carry `data-job-id` and the title link `data-pane="/jobs/{id}/pane?p={pid}"`; the pane
  container `<aside id="job-pane" class="job-pane" aria-label="Selected job" aria-live="polite">`.
- Consumes: `fit_badge.html`, `evidence_map.html`, `fit_capnote.html`, `save_button.html` (variant text),
  `score()`/`verdict()`/`token()` macros.

- [ ] **Step 1: failing tests** `tests/test_v3_feed.py`:
  - `test_pane_route_html_and_redirect`: HTMX GET `/jobs/{id}/pane?p={pid}` → 200, contains the job title, an
    "Open the job page" link to `/jobs/{id}?p={pid}`, the apply link when the job has one, and a Save button;
    non-HTMX GET → 303 to `/jobs/{id}`; unknown id → 404; a foreign `?p=` (another session's profile) is ignored
    (no score from it).
  - `test_pane_never_shows_a_private_job_to_another_session`: a user job of session A requested by session B → 404.
  - `test_feed_has_list_and_pane_slots`: the feed page has `#job-pane` (empty or with the first job's server-render
    — pick lazy: empty with a "Select a job" state) and every card title has `data-pane`.
  - `test_cards_drop_absence_facts`: no card prints "Applicants not shared" or "Pay not stated"; a card with pay
    prints it; "Remote · Remote" never appears (location equal to workplace collapses).
  - `test_estimate_overlap_line_not_repeated`: two consecutive estimate cards with the same overlap text → only the
    first prints the "Closest overlap" line.
  - `test_results_head_explains_once_in_a_disclosure`: the long explain paragraph is inside
    `<details class="how-scores">` with `<summary>How scores work</summary>`; the count line stays visible.
  - keep (update if markup moved): feed order = shown score, one score per card, token links carry `?p=` and `#L`.
- [ ] **Step 2: fail. Step 3: implement** per spec "Feed" + R3/R5. Layout ≥ 1061 px: filters become a horizontal
  bar above the list (`.filterbar`: the "Posted within" and "Minimum match" chip groups inline + a "More filters"
  `<details>` holding Where/Level/Source; still ONE form, same field names, HTMX behaviour unchanged), then
  `.feed-split { grid-template-columns: minmax(0, 480px) minmax(0, 1fr); gap: 24px }`, pane
  `position: sticky; top: calc(var(--bar-h) + 16px); max-height: calc(100vh - var(--bar-h) - 32px); overflow: auto`.
  Below 1061 px: single column, the filters disclosure as today, no pane (`#job-pane` `display: none`). app.js:
  only when `matchMedia("(min-width: 1061px)").matches`: on click of a title with `data-pane` (no modifier keys, left
  button) preventDefault, mark the card `aria-current="true"`, `htmx.ajax("GET", url, {target: "#job-pane", swap:
  "innerHTML"})`, move focus to the pane heading; load the first card's pane on DOMContentLoaded and after the
  results swap; j/k keys move selection when focus is not in an input/textarea/select and no dialog is open.
  Cards: desktop ≤ ~130 px tall, phone ≤ 240 px (existing budget tests). Deep-check bar: one row, tally in words.
- [ ] **Step 4: R7** update `scripts/scorecard_cdp.py` walkthrough: at desktop width, after clicking the title, wait
  for `#job-pane .pane-open` then click it (the "Open the job page" link) before asserting `/jobs/`; phones unchanged.
  Update its unit test if one pins the flow.
- [ ] **Step 5: renders** demo feed (`/demo` on port 8783) at 1440 (pane visible with a checked job selected) and
  390; `/jobs/sample` 1440/390; vision check; `make check`.
- [ ] **Step 6: commit** `v3: feed list + detail pane, compact cards without absence facts, one-line deep-check bar`,
  push `v3-feed`, report.

### Task D: Page polish: job page, check, start, saved, tracker, connect, account, read pages, errors (lane D,
branch `v3-pages`)

**Files:** Modify `job.html` (NOT the meter-box sign-in line: lane A), `check.html` + `fit.css` +
`partials/fit_resume_choice.html` (finish the merged jdcheck work), `start.html`, `saved.html` (NOT the
"Signing in keeps them" line: lane A), `partials/saved_row.html`, `tracker.html`, `partials/board.html`,
`account.html`, `privacy.html`, `terms.html`, `delete.html`, `error.html`, `fit_report.html` +
`partials/fit_report_body.html` (NOT the sign-in offer block: lane A), the matching app.css/fit.css rules (job page
`.job-page`, `.jobhead`, `.report-grid`, `.rail`, `.side*`, `.panel*`, start `.start*`/`.upload*`, saved/tracker
`.saved*`/`.tcard*`/`.board*`, read pages `.read*`, `.prose`, errors `.state*`), `tests/test_v3_pages.py`.
Do NOT edit `connect.html` (lane A) or base.html (lane A).

- [ ] **Step 1: audit first**: render every page in your list at 1440 and 390 on port 8784 (guest + a demo session
  for /saved, /tracker after saving 2 jobs, a job page with a checked fit from the demo feed, a fit report), and
  write `.superpowers/v3/pages/audit.md` (per page: top 3 defects, from vision checks). Fix in priority order:
  overflow/targets/contrast first, then hierarchy and rhythm (page heads per DESIGN.md, one panel rhythm, the job
  page header with Apply as the one primary action, meta without absence facts on cards but the job page keeps
  them as facts), then /check finishing (the jdcheck WIP: sticky action bar must look intentional or go; the
  segmented control must read as tabs; CTA visible at 1440x900).
- [ ] **Step 2: tests** `tests/test_v3_pages.py` for each structural change you make (markup contracts), plus keep
  every existing behaviour test green.
- [ ] **Step 3: renders after**, vision check (before/after pairs), `make check`.
- [ ] **Step 4: commit** `v3: page polish (job page, check, start, saved, tracker, account, read pages, errors)`,
  push `v3-pages`, report with the audit table (before → after per defect).

### Task E: Integration, verification, ship (operator)

- [ ] Merge `v3-signin`, `v3-landing`, `v3-feed`, `v3-pages` into `v3` (resolve app.css/app.js block conflicts by
  keeping both blocks), `make check`.
- [ ] Whole-branch review (fresh Opus subagent, read-only) + impeccable detect + finish-reviewer; one fix wave.
- [ ] Scratch server: `scripts/v1_signoff.py BASE OUT --no-llm` E2E 8/8 + sweep 0 FAIL; popup browser checks
  (Review focus 1-4); Lighthouse mobile /, /jobs/sample, a job page ≥ 90/95/95/95.
- [ ] DESIGN.md v3 notes (popup component, pane, card meta rule R6), commit; merge `v3` into main after the cutover
  is done (CHECKPOINT says so), push, `make deploy REF=<sha>`, curl public pages, production renders + vision.
- [ ] Product Hunt: gallery 1270×760 from production (landing hero, demo feed with pane, a job page / fit report),
  move the launch to today per Saumya, verify "Scheduled"/live on the PH page.
