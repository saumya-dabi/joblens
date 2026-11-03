# v3 feed review fixes (branch v3-fixfeed, from v3 b7c2eca)

Commits: d7b8976 (44 px + test rename), 9173c89 (404 swap + .js-only split), f73982b (fallback reason),
c2cbb93 (pane Save; the requested final message). Not pushed.

| Item | Status | Evidence |
|---|---|---|
| Important 2: pane Save focus, announcement and card sync | done | In the app.js v3 feed block: an `htmx:beforeRequest` listener, registered after the core one, sees `#job-pane .save-form`, then sets `lastSaveForm = null` and `paneSaving`. The block's `htmx:afterSettle` focuses `#job-pane .save-form .btn` and announces from it ("Saved." / "Removed from saved jobs."). It then copies the new state onto the card's `.save-form` button (aria-pressed, aria-label, the svg fill, the hidden text, the hidden `action` input) without another request. The shared save-focus code is untouched. Test `test_pane_save_keeps_focus_in_the_pane_and_syncs_the_card` (real Chromium, live uvicorn, 1440x900) checks save then unsave: focus stays in the pane, the announcer is right, and the card follows. With the old app.js it fails with `inPane False, said 'Removed from saved jobs.', card 'false'`, which is the bug the review described. |
| Important 1: 44 px on wide touch screens | done | `@media (pointer: coarse) and (min-width: 1061px)` in the feed CSS block covers the More filters summary, the filter-actions `.btn`, `.pane-foot a`, `.pane .hint a` / `.pane-desc .hint a` and the pane's `.state-actions .btn`, all at 44 px. `.feed-split .job` gets a 44 px action column. Test `test_wide_touch_screens_get_44px_targets_in_the_split_view` was red before the change and green after. |
| Minor 1: pane 404 swap | done | `htmx:beforeSwap` in the block: target `#job-pane` with status 404 sets `shouldSwap = true; isError = false`. Test `test_pane_404_partial_is_swapped_in` (red, then green). |
| Minor 2: no-JS single list | done | `.js .feed-split { display: grid … }` and `.js .job-pane { display: block … }`. Test `test_no_js_desktop_gets_the_single_list_not_a_dead_pane` (red, then green). |
| Minor 3: fallback reason | done | job_pane.html reuses job.html's sentence with `use_llm`. Test `test_pane_fallback_says_why_like_the_job_page` (red, then green). |
| Minor 5: misnamed test | done | Renamed to `test_feed_order_matches_the_shown_scores_one_score_per_card`. |
| Minors 4, 6, 7 | skipped | Operator decisions, per the brief. |

Verify: `pytest tests/test_v3_feed.py tests/test_redesign_feed_cards.py tests/test_redesign_feed_truth.py
tests/test_sample_feed.py` gave 60 passed, exit 0 (before the ruff reformat, which changed only line wrapping). On
tests/test_v3_feed.py, `ruff check` passes and `ruff format --check` is clean after the format.

Browser check on the scratch server :8785 (live slice, 317 jobs), 1440x900, `/demo` → `/p/1/feed`:
- Clicking the third card's title swapped the pane to job 962129. The URL stayed on the feed and focus went to `#pane-h`.
- Save in the pane kept focus in the pane (`Saved`). The announcer said "Saved.", and the card's toggle showed
  aria-pressed true with the label "Saved: Senior Product Manager. Press to unsave."
- j, j, k moved the selection to index 3, and the pane followed (962130).
- No console errors.
- Screenshot: .superpowers/v3/fixfeed-shots/pane-after-save-1440.png. vision_analyze confirms that the pane's "Saved" is
  filled, the selected card's bookmark is filled dark, and nothing overlaps or overflows. Focus is not drawn on a mouse
  click, which is expected with `:focus-visible`. The server was killed by PID afterwards.

Edits stayed inside the allowed files and marker blocks: app.js and app.css (only between the v3 feed markers),
partials/job_pane.html and tests/test_v3_feed.py. feed_results.html needed no change.
