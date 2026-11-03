# Lane D (v3-pages) report, 2026-11-03

Branch `v3-pages`, scratch server :8784 (sliced live DB, stubbed LLM). Audit: `audit.md` (attempt 1, 28 defects).
All P0 and P1 items are fixed, plus most P2 items. Overrides are in the app.css `v3 pages` marker block and in fit.css
(lane D owns all of it). Markup changes stay in lane D templates; lane A's lines are untouched (the job.html meter
`<p>`, the saved.html guest note and the fit_report_body sign-in offer).

## Verification
- `tests/test_v3_pages.py`: 18 tests that pin each structural change (markup contracts plus the CSS rules).
- `make check` (ruff lint, format and the full suite): **EXIT 0, 1957 passed, 1 skipped**.
- Sign-off sweep (`scripts/v1_signoff.py --no-llm --parts sweep`): before 220/221 (404 1440 FAIL not_blank), after
  **221/221 PASS**. One FAIL appeared mid-run: 768 touch targets on the job crumbs. It was fixed (coarse-pointer
  44 px rule restored inside the block) and re-swept.
- After shots: `shots/after-*.png` (shoot.py). Vision checked the job estimate (1440 fold + 390), /check (1440 fold
  + 390), tracker 1440 (three rounds), fit report 1440 fold and the 404 at 1440. Vision reported a "dangling dot" on
  the 390 meta row; a DOM measurement (`dots.py`) disproved it, since every wrapped line starts at x=0 with its dot
  in the clipped strip.
- Shoot metrics, small targets at 390 (before → after): job 11 → 7, fit report 11 → 7, check 10 → 7, saved
  12 → 7, tracker 12 → 9, start 7 → 6. The 7 that remain are shell items (top-bar Menu 40 px, demo-strip
  "Upload yours", footer links), which belong to lane A. The 2 extra on the tracker are card titles at 41 px tall
  (> 24). Overflow: 0 on every page, both viewports.

## Audit table (before → after)

| # | Sev | Before | After |
|---|---|---|---|
| J1 | P1 | Two ink buttons in the header (Apply + "Saved · Applied") plus a third ("Full fit report") | Apply is the one ink primary; Save / "Saved · Applied" are paper secondaries with a bookmark mark; no fit-report button in the header |
| J2 | P1 | Fit report under two names; the estimate state adds a second primary "Check this job" | One name, "Full fit report", in one place (the checked CTA panel or the estimate panel), as a secondary; the page has 1 `btn-primary` |
| J3 | P1 | Meta items wrap unaligned with no separators; title breaks before " - " | Dot separators clipped at line starts (no dangling dots); " - " becomes NBSP + hyphen; `text-wrap: balance` on the title |
| J4 | P2 | 20 + 24 = 44 px between main panels, 40 in the rail; 32 px padding on phones | The grid gap is the only gap (24 main, 16 rail); 24/16 px panel padding at ≤ 600 |
| J5 | P1 | "Estimate 72 no AI" read as fragments; 0 px swatches; the only score sat in the rail | The estimate panel shows the one-score block (72, estimate) beside "Evidence map"; the rail heading is "Estimate 72" + a bordered "No AI" tag; swatches are 10 px |
| J6 | P0 | "Open the tracker" 16 px tall; crumbs/rail links 24-36 px at ≤ 600 | `.rail-link` 24 px on desktop, 44 px at ≤ 600 and on coarse pointers; crumbs/rail rows 44 px at ≤ 600 |
| F1 | P1 | Icon-only Save; "Remote" twice; 13 px "via"; Save hidden without an apply link | The job page's header actions: Apply (if linked) + text Save, always present; the workplace once; "Seen on …" in the meta row; NBSP hyphen |
| F2 | P1 | Rail `.side-dl`, `.fit-lead`, `.fit-skills` unstyled; skeleton had no layout | `dt`/`dd` on one row with tabular points; lead lines with mono line ids; skeleton in two columns with widths and a pulse (reduced motion is off) |
| F3 | P2 | "Points" head not over the numbers; double panel gap | The head carries the "of N" offset; one panel rhythm (J4 rules cover `.fit-report`) |
| C1 | P1 | Sticky bar had no elevation, cut through the inputs, 2-line cost (~135 px) | A deliberate bar: card-width, top rule, lifted shadow, nowrap, cost at 0.875rem capped at 52ch, `scroll-padding-bottom` so it never hides a focused field |
| C2 | P1 | Pill toggle floating 12 px above the box; layout shift when app.js ran | Underline tabs on a rule, the selected tab in ink with a 2 px underline, 44 px tall, 4 px to the field; `.js` pre-hides the inactive pane and the "or" so nothing shifts |
| C3 | P1 | CTA in view only because of the sticky bar | Still sticky on tall screens (≥ 600 × 640) and now intentional; in flow and full width on phones (vision: visible, in flow) |
| S1 | P2 | Aside heading 1rem < numerals 1.45rem | Heading 1.125rem; numerals 1.125rem in ink-2, tabular |
| S2 | P2 | Upload panel padding differed; the AI-help line ran full width | App panel padding clamp(16, 3vw, 32); hints capped at 62ch |
| S3 | P0 | "Or try a sample resume" etc. 32-36 px at ≤ 600 | `.quiet-link`, `.start-aside a` 44 px at ≤ 600 |
| V1 | P1 | Cards printed "Pay not stated" (and "Date not stated") | Absence facts dropped from saved cards (R6); the job page keeps them |
| V2 | P2/P0 | Lede and count both said "newest activity first"; pills 32 px, Board view 36 px | Lede reworded (the count keeps the sort); `.tabs a` and `.pagehead-side .btn` 44 px at ≤ 600 |
| V3 | P0 | Remove/Note/stage 36 px at ≤ 600 | `.btn-link`, `.btn-sm`, `.btn-quiet`, `.scard-note summary` 44 px at ≤ 600 |
| T1 | P1 | Counts 1.375rem bold, zeros as loud as real counts | Count pills at 0.8125rem on ground; zeros muted (`.is-zero`) |
| T2 | P0/P1 | Titles in lens blue; 21 px one-line title target; select and Remove on separate rows | Ink titles, 24 px min (44 px hit at ≤ 600 via pad/negative margin); select + Remove in one `.tcard-bar`; at 5 columns Remove is a 36 px trash button (the word stays in its accessible name) so "Applied"/"Interview" never clip |
| T3 | P2 | Empty columns were bare grey sentences | Dashed drop-place boxes ("Nothing in Interview yet.") |
| R1 | P1 | h2 up to 1.75rem vs h1 2rem | Read h1 clamp(2rem → 2.75rem), h2 1.375rem |
| R2 | P0 | Promise icons in verdict teal | Ink |
| R3 | n/a | Destructive = ink primary (DESIGN) | Unchanged by rule |
| E1 | P0 | 404 at 1440 was a 54 KB PNG (sweep FAIL blank); three bare links | Display heading, one sentence, four destinations (sample/feed, upload, Check a JD, how the score works), each with a one-line description; 66 KB; sweep PASS |
| E2 | P2 | Short box with dead ground | Taller state card (rows plus 48 px of padding); still no illustration or buttons (DESIGN) |
| P1 | P0 | Chip remove 28 × 28 at ≤ 600 | 32 px at ≤ 600 plus an 8 px `::after` hit extension (48 px hit area) |
| A1 | P2 | /account panel rhythm | Not changed (signed-in only; shares `.acct-*` rules already on the read column) |

## Tests changed (behaviour kept)
- `test_qa_run11.py`: the estimate panel's first button is still `/jobs/1/fit`, now a secondary (Apply is the one primary).
- `test_redesign_pages.py` / `test_qa_s7.py`: the 404 link list gains "Check a JD" (/check).
- Kept: CSRF Origin on POST /check, maxlength 60000, the SSRF guard, guest quota copy, AI opt-out, noindex,
  `?p=` on tokens, a keyboard-operable tracker (select + no-JS Move), delete confirms. The full suite is green.

## Not done / concerns
- A1 /account: no visual pass (needs a signed-in render).
- Vision nits left alone: the hatched estimate bar (the shared score macro, lane C), the top-nav active double
  indicator and the quota dots (shell, lane A), and the tracker-stage `select` chevron in the rail (global select styling).
- At 1440 the 404 is 66 KB, above the 60 KB blank threshold but not by much. If lane A slims the shell, re-check it.
