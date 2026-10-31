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
| QA-05 | High | Fixed | The live API stalled twice for about 3.5 minutes: 12:06:37 to 12:09:50 and 12:16:24 to 12:19:49 UTC. Vercel answered 502 BAD_GATEWAY / timed out; `/healthz` took 205 s, `/sitemap.xml` 173 s, a real visitor's GET /p/1/feed 298 s and 230 s (over the 120 s rule). Every flow was down meanwhile. Root cause: the API cgroup's own `MemoryHigh=1300M`. Idle RSS is ~1.15 GB (JobMeta snapshot + vector maps, THP on) and a cold rank or the 5-minute snapshot refresh adds 150-400 MB, so new visitors pushed the cgroup into memory.high throttling (reclaim + swap-out of the hot set), which freezes every thread of the one uvicorn process; with the VM at 100% CPU the reclaim took minutes. Fix: `joblens-api.service` `MemoryHigh=2560M`, `MemoryMax=3G`, `CPUWeight=1000`; ingest, embed and purge `CPUWeight=20` (Nice alone does not cross cgroups). | Stalling process 3568122 ended with a 1.4G memory peak (> MemoryHigh); the 14:34 process was OOM-killed at 15:52 (kernel: cgroup usage 1572864 kB = MemoryMax, swap 256M full, file cache 0). Not SQLite or the event loop: in both stalls nothing at all was served (no log line 12:16:23 to 12:19:42), `/robots.txt` and `HEAD /` (no DB) took 7 to 17 s, every request finished in the same second when it ended, routes are sync `def` in the threadpool and `/healthz` reads on its own WAL read-only connection. Repro on the old limits, idle VM: one cold demo feed took memory.current to 1280 MB, 115 memory.high events, 146 MB to swap and froze /healthz and a warm feed for 4.1 s together. Before/after under load (4-core busy loop at background priority for 3 min, probe every 3 s through 127.0.0.1:8710, a new guest's cold feed every 20 s; scratch `qa05_probe.py`): before (MemoryHigh 1300M, load at CPUWeight 100) /healthz max 3.96 s p95 0.067 s, warm `/api/feed/{id}` max 4.00 s p95 0.97 s, cold feed max 5.4 s, 323 memory.high events; after (new limits live via daemon-reload, load at CPUWeight 20, joblens-embed also running) /healthz max 0.068 s p95 0.057 s, warm feed max 2.10 s p95 0.023 s, cold feed max 3.2 s, 0 memory.high events, memory peak 1347 MB (would have been throttled before). Public /healthz 200 in 0.15 s after. The 3.5-minute magnitude itself was not re-created (that needs the 12:00 mix of S2 grid search, Lighthouse and ingest I/O). Watch: `memory.events` `high` of joblens-api.service must stay 0; if it rises, cap THP for the API or shrink JobMeta. Test: `tests/test_deploy_units.py`. |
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

---

# Run 11 dogfood: first-time Product Hunt visitor (2026-10-30)

- Date: 2026-10-30, 18:40 to 19:15 UTC. Git HEAD 45a84f9; fixes are in the working tree. Template, CSS and copy fixes
  went live as soon as they were saved (the API renders from the working tree); the one Python change (QA-21,
  `joblens/web/fit.py`) goes live when the parent restarts `joblens-api`.
- Environment: https://getjoblens.vercel.app, headless Chromium 1243 over raw CDP (`scripts/scorecard_cdp.py` `Page`),
  desktop 1440x900 (DPR 1) and mobile 375x812 (DPR 2, touch emulation), two separate profiles. Every screenshot was
  looked at. Fixes verified with `tests/test_qa_run11.py`, `make check`, and in the browser on a scratch server
  (`127.0.0.1:8781`: synthetic fictional index from `tests/test_match_retrieve.py`, LLM off, 3 deep checks recorded
  for 127.0.0.1 to reproduce the limit state), desktop and mobile, 0 console errors.
- AI paths: the VM's IP (and 127.0.0.1) had used today's 3 guest deep checks, so every AI path showed the
  limit-reached state; that state is what was judged. No limit was bypassed.
- Test data: the built-in fictional demo resume (Alex Rivera), a made-up pasted JD ("Fictional Freight Co"), and
  `evals/match/resumes/021_marketing.txt` (fictional) uploaded with the AI step off. Both browser guest sessions were
  deleted with Delete my data (itemised result shown, cookie gone, their fit report rows verified gone from the DB).
  One more demo session was created by a cookie-less `curl https://getjoblens.vercel.app/demo` during the dead-link
  sweep; it has no cookie to delete it with and holds only the fictional demo profile, so the 24-hour purge removes it.

## Steps covered (both viewports)

| Step | Result |
|---|---|
| Landing | Loads in 1.2 s; hero, both CTAs and the eye-chart card fit above the fold at 1440 and 375; live counts (707,096 open in 45 days, 198,746 in 7 days, 13 sources, 234 countries, "Synced just now"); no overflow, 0 console errors. |
| "Try with a sample resume" -> feed | 2.2 s to a ranked feed of 610 jobs; demo banner, meter `0 of 3`, limit card with Google/GitHub sign-in. |
| Filters | Remote only 171, + 80+ 63 (all scores >= 80), + Intern 0 with an empty state (QA-22). Clear filters back to 610. Mobile count "3 active". |
| Load more | 20 -> 40 cards in 0.3 to 0.5 s, "Showing 40 of 610", focus on the first new card. |
| Card "Deep check" -> job page | 0.5 s. Cached verdicts render the evidence map with wires (desktop) and inline lines (mobile); a job without one hit a loop back to the feed (QA-20). |
| Full fit report (job) | Start page offered the demo resume twice (QA-18) and promised an AI check the visitor didn't have (QA-19); submit -> limit card + no-AI match score + "Lines to lead with" (server 0.19 s). Report called the demo resume "your resume" (QA-21). |
| Check any JD | Empty submit -> clear error; pasted fictional JD -> report in 0.4 s; Greenhouse job URL -> indexed job, report in 2.3 s. Same issues as above. |
| Save, saved, tracker | Save -> "Saved", focus kept; /saved lists it with stage + note; tracker Saved -> Applied moves the card and keeps focus on its select (desktop board, mobile stage tabs). |
| Upload own resume (mobile, AI off) | Profile in 0.3 s (rules parser note shown), feed in 3.0 s, 461 jobs. |
| Connect, privacy, terms, 404, /healthz | Render cleanly; extension docs and issue-tracker links 200; only console errors are the deliberate 404/401 document loads. |
| Delete my data | Counts before, itemised result after, cookie cleared; fit reports were deleted but not named anywhere (QA-23). |
| Fresh visitor (no cookie) | /saved, /tracker, /connect, /check, /jobs/{id}, /jobs/{id}/fit, a stale /fit/{id} (404 "Report not found"), a deleted /p/{id}/feed (401), /delete: all give a useful next step. |
| Dead links | Every internal nav/footer link 200; /demo 303; og.png, favicon, robots, sitemap 200; /apple-touch-icon.png 404 (QA-31). |
| 375 px layout | No horizontal overflow on any page (scrollWidth = clientWidth = 375) except the raw /healthz JSON. |

## Findings

| ID | Severity | Status | Finding | Evidence |
|---|---|---|---|---|
| QA-18 | Medium | Fixed | For a demo visitor, "Resume to check against" on /check and /jobs/{id}/fit listed the same fictional resume twice, the first lower-cased by Jinja's `capitalize` ("The fictional sample resume (alex rivera)" and "(Alex Rivera, a product manager)"). | `partials/fit_resume_choice.html`: a profile that is the demo shows one option (value `profile`, keeps its edited preferences) plus the upload hint; own-resume labels keep their case. Tests: `test_demo_visitor_is_offered_the_sample_resume_once`, `test_own_resume_and_the_sample_stay_two_choices`. Scratch browser: one option on both pages. |
| QA-19 | Medium | Fixed | With 0 free checks left, the report forms still said "Make the report / Uses 1 free AI check (0 free AI checks left today)" and "Takes about a minute with the AI step"; the visitor only learned after submitting that there would be no AI. | New `partials/fit_trial_cost.html` and `fit_trial_signin.html`: the button reads "Make the report without AI" / "Check the fit without AI", the line says the report will show the match score and closest resume lines, the foot says nothing is sent to an AI provider, and Google/GitHub sign-in buttons sit under the form. Tests: `test_spent_free_checks_are_announced_before_the_report_is_made`, `test_free_checks_left_keep_the_normal_cost_line`. Live /check verified with curl. |
| QA-20 | Medium | Fixed | Feed card "Deep check" -> job page "No deep check for this job yet" whose primary button was "Run the deep check from your feed", which led back to the feed (and, with the checks spent, to the limit card): a loop that never checked the job the visitor picked. | `job.html`: primary "Check this job" (-> `/jobs/{id}/fit`), secondary "Deep check your top 10"; when the free checks are spent it says what the visitor will get and when they reset. Test: `test_job_page_without_a_deep_check_offers_this_jobs_check_first`. Scratch browser desktop + mobile. |
| QA-21 | Low | Fixed | A fit report made on the demo profile said "... against your resume" although the resume is the fictional Alex Rivera. | `fit.py` `_is_demo_profile` for `resume_label`. Tests: `test_report_on_the_demo_profile_is_not_called_your_resume`, `test_report_on_an_own_resume_still_says_your_resume`. Scratch: "against the fictional sample resume (Alex Rivera)". Live after restart. |
| QA-22 | Low | Fixed | Empty filter state blamed the wrong filter: Remote + 80+ + Intern gave 0 and the page said "No job reaches a match of 80" (63 jobs did). | `partials/feed_results.html` names a cause only when one filter is on; otherwise "No job passes all N filters at once". Test: `test_empty_filter_state_blames_one_filter_only_when_it_is_the_only_one`. |
| QA-23 | Low | Fixed | Privacy "What we store" and the Delete my data list didn't mention fit reports or the job descriptions visitors paste (they were deleted: the session's report rows were gone after Delete my data, `ON DELETE CASCADE`). | privacy.html (store list, retention, delete paragraph) and delete.html name fit reports and pasted job descriptions. Test: `test_privacy_and_delete_pages_name_fit_reports`. |
| QA-24 | Low | Fixed | No-AI fit report: the "Lines to lead with" heading sat flush against the skill chips above it. | fit.css `.fit-rules .h3` margin; mobile scratch screenshot shows the gap. |
| QA-25 | Low | Fixed | "Point at a requirement to trace the line" on phones, where there is no pointer and the line is already printed under each requirement. | The pointer sentence is wrapped in `.hover-only`, hidden by `@media (hover: none)` (app.css). Test: `test_pointer_only_hint_is_hidden_on_touch_screens`. |
| QA-26 | Low | Fixed | The top bar's "Sign in" disappears for a guest on pages that don't carry the free-check meter (/saved, /tracker, /profile, /connect, /privacy). | Fixed 2026-10-31: `router.render` passes `signed_in` (session -> user_id lookup) and base.html shows "Sign in" to every guest; `tests/test_web_pages.py::test_guest_sees_sign_in_on_every_page` covers 7 pages; live check below. |
| QA-27 | Low | Accepted | Footer "Service status" opens raw /healthz JSON whose `open_jobs` (903,831: every open row) differs from the landing's 707,096 (open and posted in the last 45 days). | Both are live counts and the landing label states its window; /healthz is a machine endpoint for uptime checks. |
| QA-28 | Low | Accepted | The limit copy "You've used today's 3 free AI checks" also shows to a visitor who shares an IP (office, campus NAT) with someone who used them. | Per-IP counting is the DR-016 anti-abuse rule and the wording is the owner's (INBOX 2026-10-30, pinned by `test_ai_trial`/`test_jdfit_report`). |
| QA-29 | Low | Accepted | The fit report's limit card says "come back tomorrow" and then "reset at midnight UTC". | Same owner-specified sentence (`TRIAL_NOTE`, pinned by tests); the second sentence makes it exact. |
| QA-30 | Low | Accepted | Mobile: with the filter panel open, results update below a long panel; there is no "show results" jump. | The collapsed panel shows "N active" and the count updates; the filter panel collapses on the next visit. |
| QA-31 | Info | Fixed | `/apple-touch-icon.png` and `/manifest.webmanifest` return 404. | Fixed 2026-10-31: 180x180 icon + manifest (192 px PNG and SVG icons) served at the root paths and linked from base.html; `tests/test_web_pages.py::test_home_screen_icons_and_manifest`. |
| QA-32 | Info | Accepted | A pasted JD without a title is reported as "Pasted job description". | The title field is optional and labelled so; the report still names the company when given. |
| QA-33 | Info | Accepted | An AI verdict note can overstate ("8+ years of product management" for a resume line saying 8 years including engineering). | Model wording; the cited line is printed right beside it, which is the product's point (evidence before number). |

## Console errors

None from the app on any page in either viewport; the only entries are the deliberate non-2xx document loads (404
page, "Report not found" 404, 401 expired-session page). No CSP violations, no uncaught exceptions.

## PH gallery 2

Not regenerated: the meter counts `max(session, IP)` and both the VM IP and 127.0.0.1 had used today's 3 checks, so a
fresh guest session still shows `0 of 3`. `deploy/brand/README.md` now says to regenerate after 00:00Z.
