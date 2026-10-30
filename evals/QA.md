# Browser QA: JobLens guest experience (scorecard row S7)

- Date: 2026-10-30 (QA window 12:00 to 12:45 UTC)
- Git HEAD: fae2582 (live API = HEAD as of 11:56 UTC restart). The fixes below are in the working tree on top of fae2582; they go live when the parent commits and restarts `joblens-api`.
- Environment: https://getjoblens.vercel.app (Vercel rewrite → Cloudflare tunnel → uvicorn, 1 worker). Headless Chromium 1243 (Playwright build) driven over raw CDP; desktop 1440x900 (DPR 1) and mobile 375x812 (DPR 2, mobile emulation). Fixes verified on a local scratch server (synthetic fictional index from `tests/test_match_retrieve.py`, LLM off, port 8779), with pytest, and with `scripts/scorecard_cdp.py` `walkthrough()` against that server (desktop and mobile: all 6 steps, 0 console errors).
- Test data: the built-in fictional demo resume (Alex Rivera) and fictional resumes `evals/match/resumes/001_software_engineering.txt`, `021_marketing.txt`, `036_healthcare_nursing.txt`. Every guest session created on the live site was deleted afterwards with Delete my data (POST /delete; last check: no cookie left).

## Steps covered

Both viewports unless noted. Console errors were recorded the whole time (console.error, uncaught exceptions, Log-domain errors including failed loads and CSP reports).

| Step | Result |
|---|---|
| Landing: copy, CTAs, stats, layout | Clear value prop; "Upload your resume" and "Try with a sample resume" above the fold at 375 px; no overflow. Tab order: skip link, brand, nav, CTA; 3 px focus outline on every stop. |
| "Try with a sample resume" (/demo) → feed | Feed in 2.2 to 2.7 s cold, 0.4 s warm; demo banner explains the fictional resume. 590 jobs, cards show match score, component bar, skills found, freshness, source badges. |
| Filters | Remote only: 144 of 590, every card tagged Remote, URL pushed, "1 on" count on the collapsed mobile filter. Minimum match 80+: 20 jobs, all scores ≥ 80. Results dim while loading. |
| Load more | "Show the next 20" 20 → 40 cards in 0.5 s, no duplicate ids, focus moves to the first new card, "Showing 40 of 590". |
| Job detail | Evidence map, score table, posting text; "Apply on the original site" and the source badge open the source posting (`target=_blank`, `rel=noopener nofollow`). Found QA-01, QA-02, QA-06. |
| Save, saved page, tracker | Save flips to "Saved" with focus kept; /saved lists it with stage menu and note; tracker stage change Saved → Applied moves the card and keeps focus on its select. |
| Deep check (LLM rerank) | Polls every 2 s with "n of 10 done" and a progress bar; finished in 4 s (cached) with band counts and capped counts; with the AI step off (fresh upload) falls back in 3.2 s and each card says why. Found QA-07, QA-08. |
| Upload own resume (/start) | Empty submit, wrong type (.png) and good file messages correct; upload 0.6 s, profile page, AI refine banner finished in 1.3 s. |
| Profile edit | Invalid salary floor → error summary focused; chip input adds a skill on Enter; "Save and see my jobs" saved and opened the feed but took 5.8 s with no feedback (QA-03). |
| Demo after own upload | Confirm page ("Swap your profile for the demo?") with keep/replace. |
| Connect | Paste a link (invalid → message; Greenhouse link → scored and linked in 0.5 s), pairing code shown with expiry, sign-in buttons: Google → accounts.google.com sign-in page, GitHub → github.com/login (not logged in), LinkedIn "coming soon". Found QA-04, QA-12. |
| Privacy, terms, 404, unknown job, expired profile | All render with useful next steps; the only console errors are the deliberate 404/401 document loads. Found QA-09. |
| Delete my data | Counts shown before, itemised result after, focus on the heading, cookie cleared; afterwards /p/… pages say the session ended (401). |
| Fresh visitor (no cookie) | /saved, /tracker, /delete, /connect, /jobs/{id} empty states. Found QA-04, QA-11. |
| 375 px layout | No horizontal overflow on any page above (scrollWidth = clientWidth = 375). |

## Findings

| ID | Severity | Status | Finding | Evidence |
|---|---|---|---|---|
| QA-01 | Medium | Fixed | Job detail evidence summary said "No must-have is missing" whenever the score wasn't capped, even with must-have gaps listed right below (demo, job 276: Low fit 40 with 4 must-have gaps). The card badge also hid the gaps. | Summary and badge now come from `must_gaps`, not `capped` (job.html, partials/fit_badge.html). Tests: `test_evidence_summary_names_must_have_gaps_even_when_not_capped`, `test_evidence_summary_still_says_no_gap_when_there_is_none`, `test_feed_fit_badge_counts_must_have_gaps_when_not_capped`. |
| QA-02 | Medium | Fixed | Evidence map showed pipeline jargon as the reason: "credit revoked (no overlap): …" and "not assessed". | `view.fit_reason` turns them into plain sentences. Tests: `test_fit_reason_translates_pipeline_notes`, `test_job_page_shows_no_pipeline_jargon`. |
| QA-03 | Medium | Fixed | "Save and see my jobs" took 5.8 s (re-rank, then HX-Redirect) with no visible feedback; other HTMX buttons and links had none either. | app.js puts `is-busy` + `aria-busy` (spinner, app.css) on the button or link that started an HTMX request and keeps it through an HX-Redirect. Test: `test_htmx_forms_and_links_show_a_busy_state`; local browser: MutationObserver saw `btn btn-secondary is-busy` / `aria-busy=true` on Save. |
| QA-04 | Medium | Fixed | /connect without a guest session logged a console error on every load (GET /api/pairing → 401); "Get a pairing code", paste and alert import also fired requests that 401. | `#connect` carries `data-has-session`; app.js skips the device list and shows "Start a guest session first: upload your resume or try the sample resume". Test: `test_connect_page_tells_the_script_whether_a_session_exists`; local browser, fresh profile: 0 console errors after load, pair click and paste. |
| QA-05 | High | Open | The live API stalled twice for about 3.5 minutes: 12:06:37 to 12:09:50 and 12:16:24 to 12:19:49 UTC. Vercel answered 502 BAD_GATEWAY / timed out; `/healthz` took 205 s, `/sitemap.xml` 173 s, a real visitor's GET /p/1/feed 298 s and 230 s (over the 120 s rule). Every flow was down meanwhile. Outside S7's files (match/ops); needs an owner. | `journalctl -u joblens-api` request `ms` values. Not reproduced in isolation: the same profile ranks in 13.7 s cold / 1.3 s warm in a separate read-only process; a JobMeta snapshot load (the 5-minute background refresh) starves other threads by at most 0.3 s; no kernel/OOM events; swap 65 MB used. Both stalls coincided with heavy concurrent build load on the 4-vCPU VM (S2 grid search at 100% CPU, Lighthouse runs, the `feeds` ingest group). Next step: `py-spy dump --pid <uvicorn>` during a stall; consider 2 workers. |
| QA-06 | Low | Fixed | Location "Remote" printed next to a "Remote" tag ("12twenty · Remote Remote") on cards and the job page. | The location text is dropped when it only repeats the workplace tag. Test: `test_remote_location_is_not_repeated_next_to_the_remote_tag`. |
| QA-07 | Low | Fixed | Keyboard focus fell to `<body>` when the deep-check panel swapped itself (start and every 2 s poll). | app.js returns focus to the panel (while running) or its button (when done). Local browser (`verify2.py`): focus `SECTION` in #deep-check while running, `BUTTON` in #deep-check when done. |
| QA-08 | Low | Fixed | With the AI step off the deep check promised "Takes about a minute" (it took 3.2 s) and said "The AI step was unavailable (you turned it off)". | Copy now "Takes a few seconds" / "The AI step is off for this upload, so these bands use the match score". Test: `test_deep_check_copy_when_the_ai_step_is_off`. |
| QA-09 | Low | Fixed | 404 page had two buttons to the same place ("Go to the start" and "Home"). | Home is only added when the main action goes elsewhere. Test: `test_error_page_has_one_link_home`. |
| QA-10 | Low | Fixed | "You're viewing a demo" banner also showed on the landing page and /start, where the visitor isn't viewing the demo. | Banner skipped on home and start. Test: `test_demo_banner_is_not_on_the_landing_page`. |
| QA-11 | Low | Fixed | /start and the no-session /saved and /tracker pages offered only "Upload a resume", not the no-upload demo a first-time visitor is after. | "Try with a sample resume" link added (plus button spacing at 375 px). Test: `test_start_and_empty_states_offer_the_sample_resume`; local 375 px screenshot. |
| QA-12 | Low | Fixed | Connect copy "Signing in with LinkedIn gives JobLens your name and email only" while LinkedIn shows "coming soon". | Reworded to "LinkedIn sign-in (coming soon) will give…" (connect.html); verified on the local page. |
| QA-13 | Low | Accepted | The job page can show a deep-check verdict from an earlier run of the same resume text (match_cache) while the feed card shows none until the deep check runs on this profile. | Seen on the demo (same fictional resume text across sessions). By design (DR-013 cache keyed by resume text hash); no cross-user data, only identical resume text. |
| QA-14 | Low | Accepted | Source data quirks visible as published: "Senior Product Manager 1", "-REMOTE, USA-". | Titles and locations are shown as the source publishes them; ingest normalisation is not a UI concern. |
| QA-15 | Low | Accepted | On 375 px the first demo job card starts just below the fold (demo banner, heading, filters toggle, deep-check panel come first). | Mobile feed screenshot; each block is needed context for a first visit. |
| QA-16 | Info | Accepted | Saved jobs from the demo stay when the visitor then uploads their own resume in the same session. | The demo confirm page states it ("Your saved jobs and tracker stay"); consistent. |
| QA-17 | Info | Accepted | A 90 "match" job can get a "Low fit 40" deep check. | Two different measures (first-pass match vs requirement-by-requirement read), labelled differently on the card; the job page explains both. |

## Console errors

None from the app on any page, except the deliberate non-2xx document loads (404 page, 401 expired-session page) and, before the QA-04 fix, `GET /api/pairing 401` on /connect without a session. No CSP violations, no uncaught exceptions.
