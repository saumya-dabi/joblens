# Pre-sign-off fixes B: 44 px targets, phone card budget, compact /saved

Branch `targets` (BASE main c313fef). Harness: `scripts/v1_signoff.py` (thresholds and exemption logic unchanged)
against a scratch server of this branch (`scripts/v1_signoff_server.py --slice-from data/joblens.db`, 2367 jobs, LLM stubbed).

| Run | Result |
|---|---|
| Baseline (`.cache/base`) | 176/221 sweep checks pass, 45 FAIL (44 touch targets + 404 not_blank) |
| After the targets fix, sweep only (`.cache/r2`) | 220/221 |
| Final, e2e + sweep, fresh server (`.cache/r3`) | **228/229**. The one FAIL is `sweep/404/1440x900/not_blank` (see item 4) |
| `make check` | ruff check + format clean; 1903 passed, 1 skipped |

## 1. Touch targets (0 FAILs, was 44)
- **Change:** an `app.css` block at the end gives standalone links a box. It uses `inline-flex` + `min-height` (24 px by
  default, 44 px under `@media (pointer: coarse)`) and never grows the font. Links covered: the demo-strip "Upload yours",
  the sample-banner CTA, `/connect` jump links and the "How we handle your data" link, landing "Read the privacy page",
  feed "Edit profile and preferences" (now underlined, V-6), job-page breadcrumb and source links. On coarse pointers it
  also sets 44 px on: footer links (with min-width 44, since "Terms" was 40 px wide), stage tabs, `.btn-quiet`/`.btn-sm`/`.btn-link`, `.icon-btn` (Menu,
  Save; the card column grows to 44 px above 600 px), filter chips and checks, the `/connect` file label, and the `/check` resume radios
  (`fit.css`). Card title links get a 12 px vertical pad pulled back by a negative margin (phones: 23 px top only, so the
  2-line clamp never shows a 3rd line). This makes them 44 px with no layout change. `.job .action` sits above the pad.
  Markup changes: `intro-link` (landing) and `connect-foot` (connect) hooks.
- **Tests:** `test_phone_card_title_clamps...` now also asserts that the title link is >= 44 px. Its line count excludes the pad.
- **Evidence:** r3 sweep has 0 `targets` FAILs across 11 pages x 4 viewports.

## 2. V-3: phone feed card <= 240 px
- **Change (<= 600 px):** the whole `.line.cap` is one 2-line clamp, with `.cap-text`/`.cap-tail` inline (the audit's fix).
  `.job-co` is one line with an ellipsis. Meta line-height is 1.3. The title clamp is unchanged.
- **Tests:** new `test_phone_capped_card_with_a_two_line_title_and_wrapped_meta_keeps_the_budget` covers the 70-character V-3 title on
  every card, a long company/place, and worst-case capped fits. It was red at 279-297 px and is green now. The RA-5 tests were moved to the new
  clamp box. The full sentence stays in the DOM.
- **Evidence:** max phone card at 390x844 is 195 px on `/jobs/sample` and the demo feed (was 217; the worst-case fixture is <= 240).

## 3. V-4: compact /saved
- **Change:** `partials/saved_row.html` now has one `.scard-bar` row holding:
  - the stage select, which auto-submits (`hx-trigger="change"`) and has a `js-hide` "Move" fallback button, as on `board.html:22`;
  - `<details>` "Add a note"/"Edit note" with the textarea and "Save note";
  - Remove.
  A saved note shows as one clamped line. The meta says "Updated ..." and no longer repeats the stage. The router passes `focus`,
  so after an htmx swap the select gets `data-autofocus` back (or the note disclosure re-opens), and keyboard focus stays in place.
  On phones the visible "Stage" word is visually hidden but keeps its `<label for>`.
- **Tests:** new `test_saved_card_is_one_compact_row_under_the_budget` checks:
  - the auto-submit and js-hide markup, `<details>`, and the meta;
  - focus is restored after the swap;
  - CDP at 390 and 1440: card <= 240 px, the 3 controls share a row, and the tab order is select, summary, Remove.
- **Evidence (live slice, 4 saved demo jobs):**
  - 1440: 222/192/192/192 px (was 274).
  - 390: 222/230/233/192 px (was 415-454).

## 4. 404 at 1440: not_blank row (left as is)
- The full-page PNG is 54 KB. A vision check shows a complete page (header, demo strip, "This page isn't here" card with
  3 recovery links, footer) with no defects: it is just sparse. I didn't pad it to pass the 60 KB heuristic.

## Vision checks (`.cache/shots`)
- 390 `/saved` and 1440 `/saved`: one control row per card, nothing overlapping or clipped.
- 390 feed: legible, and Save doesn't collide with text.
- 1440 404: normal sparse page.
