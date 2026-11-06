# Web app (P5, P6 feed merge and connect page)

Server-rendered Jinja + HTMX (DR-007). Code: `joblens/web/` (`router.py` pages, `view.py` labels and score parts,
`stats.py` cached index stats, `templates/`, `static/`). Mounted in `joblens/main.py` by `mount_web(app)`, which adds
the router, `/static` and the HTML error pages (API paths keep JSON errors). Tests: `tests/test_web_pages.py`, `tests/test_feed_userjobs.py` (P6 merge), `tests/test_feed_one_list.py` (one ranked list + Source "Your jobs"),
`tests/test_delete_p6.py` (delete-my-data for P6 data), `tests/test_match_api.py` (filter monotonicity regression).

## Page map

| Route | Page | Built on |
|---|---|---|
| `GET /` | Landing (DESIGN.md v2 "Cited", DR-024): headline + upload/sample actions, an annotated fictional example result (score + cap bar, a cited `[L4]` line, a gap), "Which is clearer, 1 or 2?", how the 100 points split, sources with live index counts and sync time, six privacy promises, ink close band | `web/stats.py` (index-backed counts, cached 10 min per process) |
| `GET /start`, `POST /start` | Upload: drag and drop or file input, PDF/DOCX/TXT, 5 MB, AI-step toggle (DR-008), progress, then the feed `/p/{id}/feed` (DR-026; the profile form stays at `/p/{id}`); the AI-step help line says the first deep check of the top 10 starts by itself | JS posts to `POST /api/profile` with upload progress; without JS the form posts to `/start`, which calls the same handler and redirects (303) |
| `GET/POST /p/{id}` | Profile (titles, years, level, skills as chips) and preferences (titles, places, remote, countries, levels, salary floor + currency, job types, industries, dealbreakers, work authorization) | `profile.store.validate_profile_edit` / `update_profile_fields` (also `PUT /api/profile/{id}/profile`; locked with 409 while the AI merge runs) and `update_preferences`; both drop the profile's cached feeds (`match.api.invalidate_profile`) |
| `GET /p/{id}/status` | Polled banner while the LLM merge runs (every 2 s, stops when done/failed) | `profiles.llm_status` |
| `GET /p/{id}/feed` | Ranked feed: cards (title, company, place, workplace tag, age, salary, source badges, match score + component bar, matched skills, "also in N locations", save, apply); jobs the user brought in carry a badge ("From your LinkedIn alert", "Synced by extension", "Pasted link") and an orange edge, and a compact "Your jobs" strip above the ranked list (`partials/your_jobs.html`, outside the HTMX `#results` swap, so filters don't touch it) lists the 10 newest with badge, match score and a job link (a swipeable row on phones), then "See all N on Connect" (hidden when there are none; the ranked list stays in honest score order); filters (posting age, minimum match, remote only, levels, source). DR-026 R2: the first feed view starts the deep check of the top 10 by itself, once per profile (no `rerank_jobs` row yet), only when the AI step can run (never a no-AI fallback run, never in read-only mode), through `start_rerank`'s own checks (one guest trial charged only when it starts; logged `deep check auto-started`); R3: a guest's "Keep this feed" invitation waits until that check finished with checked results | `match.api.get_feed`: every card field comes on the feed item (workplace, salary, fresh_at, sources, yours); the body also has `your_jobs` (the strip, unfiltered) and `your_jobs_total`; filters are applied to one cached candidate pool per profile, so a narrower filter is always a subset; HTMX partial when `HX-Target: results`; `fragment=more` appends 20 more |
| `POST/GET /p/{id}/deep-check` | Stage 3 "Deep check top 10" of the feed as filtered on screen (the filter query rides on the button, the poll and the no-JS redirect): starts the rerank, polls every 2 s (`hx-trigger="every 2s"` only while queued/running), writes band, score and capped flag into each card out-of-band; a card that fell back to the match score says why ("AI quota exhausted or the AI provider is down, showing match score") | `match.api.start_rerank` (same filter params as the feed) / `get_rerank`; reasons from `view.fallback_reason(fit.note)` |
| `GET /jobs/{id}?p={profile}` | Job detail: header, "yours" badge and "Private: only you can see this job", source badges with links, apply link, save / tracker stage + note, evidence map (must-haves and nice-to-haves with strong/partial/gap and the cited resume line, cap explained), Stage 2 breakdown table, the posting text | `jobs.detail.job_detail` (profile used only when this session owns it; a private job someone else brought in is a 404 here and in `/api/jobs/{id}`, via `userjobs.store.can_view_job`) |
| `POST /saved/{job}` | Save / unsave toggle (HTMX swaps the button; no-JS redirects to `next`). Without a session (DR-026 R4) Save is a sign-in popup trigger (`data-signin-reason="save-signin"`), and a POST answers 401 "Sign in to save jobs" (HTMX: the button in its trigger form) | `tracker.store.save_job` / `unsave` |
| `GET /saved` | Saved list with stage tabs, stage select, notes, remove; 401 "Sign in to save jobs" without a session (DR-026) | `tracker.store.list_saved` |
| `GET /tracker`; `POST`/`PATCH /tracker/{job}` | Board: Saved, Applied, Interview, Offer, Rejected; stage `<select>` per card (HTMX PATCH on change, focus kept on the moved card, change announced); Remove; 401 "Sign in to save jobs" without a session (DR-026) | `tracker.store.update_saved` / `unsave` |
| `GET /connect` | Live P6 tools: paste a job link (result card with match score and a link to the job, or the error in words), import a job-alert email (file or pasted text; the added jobs), browser extension (one-time pairing code with expiry, paired browsers, "Unpair all", install instructions on GitHub), sign-in buttons from the provider list (enabled: link to `/auth/login/{id}`; else "coming soon"), "Sync Gmail alerts" for a Google+Gmail user (polls every 2 s), and "Your jobs" | server renders the page and "Your jobs" (`userjobs.api.my_jobs`); the tools call `POST /api/paste`, `POST /api/alerts/import`, `/api/pairing`, `GET /api/auth/providers`, `/api/gmail/sync` from `static/app.js` and show a calm "not available yet" on 404/405/501 |
| `GET /api/my-jobs` | JSON: the jobs this session/user brought in, newest first `{jobs: [{job_id, title, company, location, via, platform, added_at, public, closed}]}`; 401 without a session | `userjobs/api.py`, mounted by `web.mount` |
| `GET /privacy` | What is stored, how long, the AI step and its provider chain, what we never do, delete | static (DR-008, DR-013) |
| `GET/POST /delete` | Confirm with counts (profiles, saved jobs, jobs brought in incl. private copies, paired browsers; the account wording for a signed-in user), then the deleted counts; clears the cookie | `profile.store.session_data_counts`, `profile.api.delete_me` |
| any other path | 404 page; 401 page when the guest session has ended; 500 page | `install_error_pages` |

## Design notes

- Direction: "field notebook under a loupe". Warm paper (`#f6f3ea`), blue-black ink (`#17202e`), one signal orange
  (`#f26a2e`) for primary actions and freshness, highlighter yellow (`#ffe36e`) only for resume evidence and matched
  skills. Fit bands use green / ochre / red with text labels (never colour alone).
- Type: Bricolage Grotesque (display, numerals) and Atkinson Hyperlegible (body), self-hosted woff2 (OFL) in
  `static/fonts/`. No CDN, no build step. HTMX 2.0.4 is vendored in `static/htmx.min.js` (version pinned in its first
  line).
- Surfaces: the landing page is the only page with a hero; the feed is an explore surface (filter rail plus a ranked
  list, not a grid); the job page is an inspector; the profile is a configure form with a sticky save bar.
- Two scores, two names: the Stage 2 number on cards and the detail table is the **match** score; the Stage 3 result is
  the **deep check** band and score, shown as a chip with "Capped: N must-haves missing" when the cap applies.
- Motion: the landing has no entrance animation (the example result is static and readable in the first frame);
  buttons, popovers and spinners animate briefly, and everything is off under `prefers-reduced-motion`.
- Static files are versioned (`?v=mtime`) and served with `Cache-Control: public, max-age=86400`; every page and partial
  keeps the app's `no-store`. All absolute URLs (canonical, `og:url`, `og:image`, the status link) come from
  `settings.absolute_url`. `static/og.png` (1200x630) is the v2 landing hero (headline + the fictional
  specimen), captured by `deploy/brand/capture_og.py`; it is served through `static()` (versioned URL), because the
  quick-tunnel edge caches unversioned PNGs for a day.
- HTMX partial responses are always 200 (htmx 2 doesn't swap 4xx/5xx and logs them as console errors); validation
  errors render inside the partial. Every form also works without JavaScript (normal POST, 303 redirect or 422 page).

## Accessibility checks done

- Contrast (computed, WCAG relative luminance): body ink 14.8:1, secondary 7.9:1, hints 5.6:1 (5.0:1 on the sunken
  background), button text on orange 5.4:1, white on the danger button 6.5:1, band text on band tints 5.1-5.5:1,
  placeholders 4.95:1. All text pairs are at least 4.5:1.
- Keyboard: skip link; visible focus rings (3px); the tracker has no drag interactions: a labelled stage `<select>`
  moves a card, focus returns to that card's select after the swap and an `aria-live` region announces "Moved to
  Applied". Chips are a progressive enhancement of a one-per-line textarea: Enter (or comma for codes) adds,
  Backspace removes the last, each chip has a "Remove X" button, and additions/removals are announced.
- Semantics: one `h1` per page, labelled landmarks and regions, `fieldset`/`legend` for grouped checkboxes and
  filter pills, `aria-invalid` and an error summary with links to the fields, `role=status` for upload, LLM and deep
  check progress, real `<progress>` elements, `aria-current` on nav and tabs, external links say they open a new tab.
- Hit targets are at least 44 px on mobile (`.btn-sm` grows at 720 px and below).
- Responsive: verified at 1440x900 and 375x812 (no horizontal page overflow on any page; the mobile nav row scrolls
  horizontally by design).
- `impeccable detect` over the templates and CSS: one finding (a width transition on the progress bar), fixed.

## Walkthrough (29 Oct 2026, live DB, Chromium over CDP)

Desktop 1440x900 and mobile 375x812: landing, upload (TXT, AI on and AI off), profile edit (chip added with the
keyboard, a validation error, then a save), feed, filter changes through HTMX, deep check polled to completion (51 s
with the LLM; 2 s with the AI step off, fallback bands), job detail with the evidence map, save, tracker moves with
the keyboard, saved notes, delete my data. Upload to first feed: 1.8 to 4.7 s. Console errors from the app: 0. The
only browser log errors were the network lines for pages that are deliberately 404/401 (the 404 test pages and a
feed visit after deleting the session).

## Walkthrough (30 Oct 2026, scratch DB with the synthetic jobs, Chromium over CDP)

Desktop 1440x900 and mobile 375x812: a guest with three brought-in jobs (pasted, LinkedIn alert, extension-linked
public job) sees all three badges on their cards in the ranked feed; "Remote only" through HTMX gives 5 results and the
deep check reranks exactly those 5, each card saying "You turned the AI step off, showing match score"; on /connect
the pairing code and the alert-import error render, paste (API not merged at the time) showed "This isn't available yet", the
sign-in buttons show "coming soon". No JS exceptions; the only browser log errors are the deliberate API 404/422
responses. No horizontal overflow at 375 px (a grid min-width bug that let the textarea overflow was fixed).

Run 5 parent re-run (live index, port 8731, fictional r02 resume, AI step off): landing, upload, profile, feed (20
cards, first feed 6.4 s desktop / 3.5 s mobile from upload), Remote-only filter (587 -> 212), job detail, save,
saved, tracker (stage -> Applied), connect (paste of a public Lever URL linked to the indexed job, pairing code),
privacy, delete: 0 console errors at 1440x900 and 375x812; one 6 px overflow at 375 px (a nowrap button label on the
job page) fixed by letting `.btn` labels wrap under 480 px. Saving a guest's own private job now works
(`tracker.store._check_job` uses `can_view_job`).

## Known gaps

- The connect-page tools (paste, alert import, pairing, sign-in, Gmail sync) need JavaScript: they call JSON APIs
  owned by other modules. Without JS the page explains this in a `<noscript>` banner; the ranked list (with the user's own jobs in it) still renders.
- On-screen filters narrow the profile's candidate pool (retrieval's capped channels, about 300 to 600 jobs) rather
  than re-running retrieval, so a narrow filter (24 hours, a rare source) shows the matching jobs among the profile's
  best candidates, not every such job in the index. That is what keeps totals consistent (live check, a fictional
  Data Analyst profile in GB: no filter 329, 14 days 154, 7 days 89, remote 131; before the fix 14 days returned 331).
  A level selection that widens the preference still retrieves its own pool.
