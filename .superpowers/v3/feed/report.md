# Lane C (v3-feed) report

Branch `v3-feed` (base 962aa0e). Task C of `docs/superpowers/plans/2026-11-03-joblens-v3-redesign.md`: desktop list +
job detail pane, compact cards without absence facts, one-line deep-check bar. No merge, no deploy.

## What changed, per spec item

- **Pane route** `GET /jobs/{job_id}/pane?p=` (`joblens/web/router.py::job_pane`, registered before `/jobs/{job_id}`):
  HTMX only (non-HTMX → 303 `/jobs/{id}[?p=]`); ownership logic copied from `job_page` (`?p=` only when
  `get_profile_row(db, p, sid)` is owned, else the session's newest profile); `job_detail(..., owner=_owner(request))`
  so `can_view_job` applies (private job of another session → 404 partial); `X-Robots-Tag: noindex` on 200 and 404.
- **Pane partial** `partials/job_pane.html`: title, company · place · workplace, meta (pay, level, posted), actions
  (Apply on the original site, Save `variant="text"`, `Open the job page` = `a.btn.pane-open` → `/jobs/{id}?p={pid}`),
  then for a checked fit the `score()` summary + tallies + `fit_capnote.html` + `evidence_map.html` (same Jinja as
  job.html) + Full fit report link; for an estimate the `score()` + `cbar()` + breakdown table (job.html's logic) +
  "Check this job"; then a truncated posting with a link to the job page. One score (DR-022).
- **Split layout (R3/R5)**: `feed.html` → `.wrap.feed-wrap` (max 1360 px at ≥ 1061 px); the desktop filters are one
  `.filterbar` (Posted within + Minimum match chips inline, `<details class="more-filters">` holds Where/Level/Source;
  same single form, same field names/HTMX; "Clear filters" only when a filter is on). `feed_results.html` wraps the list
  in `.feed-split` (480 px list + sticky `<aside id="job-pane" class="job-pane" aria-label="Selected job"
  aria-live="polite">` with a lazy "Select a job" state). Below 1061 px: one column, Filters disclosure, `#job-pane`
  `display: none`. fit.css (evidence map styles) loads on the feed only with `media="(min-width: 1061px)"`.
- **app.js pane block** (inside the v3 feed markers): `matchMedia('(min-width: 1061px)')`; delegated click on
  `#job-list .job-title a[data-pane]` (left button, no modifier keys) → `aria-current="true"` on the card,
  `htmx.ajax('GET', url, {target:'#job-pane', swap:'innerHTML'})`, focus to `#pane-h`; first card loads on
  DOMContentLoaded, after a results swap (new empty pane) and when a narrow window grows past 1061 px; j/k move the
  selection (never in input/textarea/select/contenteditable, never with `dialog[open]`), Enter opens the job page when
  focus is in the list. Phones never request a pane (render check: 0 `/pane` requests at 768/390).
- **Cards (R6)**: `job_card.html` drops "Applicants not shared" and "Pay not stated"; pay prints first when stated;
  "Remote · Remote" collapse kept; title carries `data-pane="/jobs/{id}/pane?p={pid}"` (only on the private feed, never on
  /jobs/sample), `href` stays the job page; `data-job-id` on the article. Compact desktop rules scoped to `.job-list`.
- **Estimate overlap de-dupe (R6)**: `fit_badge.html` skips "Closest overlap: …" when identical to the previous card's
  (a `namespace(prev)` from `feed_results.html`; a checked card resets it).
- **Results head**: count stays visible; the explanation is inside `<details class="how-scores"><summary>How scores
  work</summary>`.
- **Deep-check bar**: one row; tally in words ("1 strong fit (80+), 2 good (60-79), 7 weak (<60) · 6 capped"), meter,
  action. The limit block's `{% if trial.providers %}…{% endif %}` is byte-identical to base (diffed).
- **R7** `scripts/scorecard_cdp.py`: at desktop width, after the title click, wait for the job page OR
  `#job-pane .pane-open`, then click the pane link before asserting `/jobs/`; phones unchanged.
  `scripts/v1_signoff.py` navigates by URL: no change needed.
- **sample.html**: untouched; it gets the new cards via `job_card.html` and has no pane (R3).

## Tests

- New `tests/test_v3_feed.py` (9): pane route HTML + 303 + 404 + noindex + foreign `?p=` ignored; private job never
  shown to another session; list + pane slots and `data-pane` on every title; sample has no pane; cards drop absence
  facts (pay first); overlap line not repeated; results head disclosure; deep bar tally in words; feed order = shown
  score + one score per card.
- Updated deliberately (behaviour asserts kept): `test_redesign_feed_cards.py` (filter bar markup + How scores work;
  desktop title width > 300 at 1440 since the list is now the 480 px column; touch test opens How scores work so the
  example token is measured), `test_redesign_feed_truth.py` (tally regex reads the worded tally; RA-4 sum check kept).
- `make check` (ruff check + format --check + pytest): **1949 passed, 1 skipped, exit 0** (`.cache/v3feed-makecheck3.log`).
  Note: `tests/test_llm.py::test_env_file_keys_are_read_when_not_in_environment` fails if the shell exports
  `GOOGLE_API_KEY` (the test doesn't delenv it; lane C doesn't touch llm.py); run with it unset.

## Not done / concerns

- `/jobs/sample` results head keeps its always-on explain paragraph (brief: "sample.html (cards only)").
- The pane's evidence rows show the offline LLM stub's reason text "stub" on the scratch server (stub data, not markup).
- The pane is a lazy client fill; no-JS desktop users get the list + the empty "Select a job" state and titles that
  open the job page (by design, R3).

## Evidence

- Shots (`.superpowers/v3/feed/shots/`): feed-1440-viewport/full (pane open on a checked, cap-noted job), feed-768,
  feed-390, sample-1440, sample-390; all > 60 KB; vision-checked. Layout facts (shoot.py): no horizontal overflow at
  1440/768/390; desktop cards 117–158 px; pane `display:block` at 1440, `none` at 768/390; `j` moves the pane to the
  next job; 0 console errors; no absence facts.
- Sign-off harness (`.cache/v3feed-signoff/report.md`, `--no-llm`, fresh server): 228/229; Guest E2E 7/7 PASS (the
  harness has 7 steps: landing, upload, feed, deep_check_1-3, limit_banner); sweep rows demo feed and /jobs/sample PASS
  at 1440/768/390/375. The one FAIL, `404 @1440 not_blank` (PNG 54 KB), fails identically on lane D's pre-change
  baseline (`v3-pages/.cache/v3pages-signoff-before`), so it is pre-existing and outside lane C.
- R7 path exercised with scorecard_cdp's own Browser/Page (`.superpowers/v3/feed/r7_demo.py`): 1440 → title → pane →
  `.pane-open` → `/jobs/968727?p=3`; 390 → title navigates directly; 0 console errors. (The full `walkthrough()` times
  out at its *upload* step at both widths on the scratch server, before any feed code; unchanged by this lane.)
