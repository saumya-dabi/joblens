# Web app (P5)

Server-rendered Jinja + HTMX (DR-007). Code: `joblens/web/` (`router.py` pages, `view.py` labels and score parts,
`stats.py` cached index stats, `templates/`, `static/`). Mounted in `joblens/main.py` by `mount_web(app)`, which adds
the router, `/static` and the HTML error pages (API paths keep JSON errors). Tests: `tests/test_web_pages.py`.

## Page map

| Route | Page | Built on |
|---|---|---|
| `GET /` | Landing: value proposition, example result (fictional), live index stats, how the score splits 100 points, how it works, sources, privacy promise, CTA | `web/stats.py` (index-backed counts, cached 10 min per process) |
| `GET /start`, `POST /start` | Upload: drag and drop or file input, PDF/DOCX/TXT, 5 MB, AI-step toggle (DR-008), progress, then `/p/{id}` | JS posts to `POST /api/profile` with upload progress; without JS the form posts to `/start`, which calls the same handler and redirects (303) |
| `GET/POST /p/{id}` | Profile (titles, years, level, skills as chips) and preferences (titles, places, remote, countries, levels, salary floor + currency, job types, industries, dealbreakers, work authorization) | `profile.store.update_preferences`; profile fields: see gaps |
| `GET /p/{id}/status` | Polled banner while the LLM merge runs (every 2 s, stops when done/failed) | `profiles.llm_status` |
| `GET /p/{id}/feed` | Ranked feed: cards (title, company, place, workplace tag, age, salary, source badges, match score + component bar, matched skills, "also in N locations", save, apply); filters (posting age, minimum match, remote only, levels, source) | `match.api.get_feed`; HTMX partial when `HX-Target: results`; `fragment=more` appends 20 more |
| `POST/GET /p/{id}/deep-check` | Stage 3 "Deep check top 10": starts the rerank, polls every 2 s (`hx-trigger="every 2s"` only while queued/running), writes band, score and capped flag into each card out-of-band | `match.api.start_rerank` / `get_rerank` |
| `GET /jobs/{id}?p={profile}` | Job detail: header, source badges with links, apply link, save / tracker stage + note, evidence map (must-haves and nice-to-haves with strong/partial/gap and the cited resume line, cap explained), Stage 2 breakdown table, the posting text | `jobs.detail.job_detail` (profile used only when this session owns it) |
| `POST /saved/{job}` | Save / unsave toggle (HTMX swaps the button; no-JS redirects to `next`) | `tracker.store.save_job` / `unsave` |
| `GET /saved` | Saved list with stage tabs, stage select, notes, remove | `tracker.store.list_saved` |
| `GET /tracker`; `POST`/`PATCH /tracker/{job}` | Board: Saved, Applied, Interview, Offer, Rejected; stage `<select>` per card (HTMX PATCH on change, focus kept on the moved card, change announced); Remove | `tracker.store.update_saved` / `unsave` |
| `GET /connect` | Gmail alerts, browser extension, paste a link, sign-in: all "Coming soon", with what each will do and its limits (DR-001) | static |
| `GET /privacy` | What is stored, how long, the AI step and its provider chain, what we never do, delete | static (DR-008, DR-013) |
| `GET/POST /delete` | Confirm with counts, then the deleted counts; clears the cookie | `profile.api.delete_me` |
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
- One authored motion moment: the landing example's evidence lines are "highlighted" in sequence. Spinners and the
  highlight are disabled under `prefers-reduced-motion`.
- Static files are versioned (`?v=mtime`) and served with `Cache-Control: public, max-age=86400`; every page and partial
  keeps the app's `no-store`. All absolute URLs (canonical, `og:url`, `og:image`, the status link) come from
  `settings.absolute_url`. `static/og.png` (1200x630) is a capture of the landing hero.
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

## Known gaps

- There is no profile-edit API (P3 has preferences only). The page writes the validated `Profile` JSON straight to
  `profiles.profile_json`, guarded with `llm_status != 'pending'` so the background LLM merge can't race it, and the
  profile fields stay disabled while the merge runs. Moving this into `profile.store` is a small follow-up.
- Feed items don't carry workplace, salary, source badges or `fresh_at`; the page adds them with one indexed lookup
  per page of 20 (`router._job_extras`).
- The deep check reranks the top 10 of the default filters, not the filtered list on screen, so with filters on some
  cards with a deep-check result may be off-screen.
