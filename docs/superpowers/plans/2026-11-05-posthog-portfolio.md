# Portfolio PostHog Analytics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** saumya.dabi.live sends anonymous PostHog analytics (pageviews, web vitals, heatmaps, recruiter-signal events) to project 712125. The integration is made with the PostHog wizard.

**Architecture:** The wizard runs on a scratch staging copy that holds only the public site files and `blog/build.py`. Its output is reconciled into one external file, `site/assets/ph.js` (loader + init + delegated event hooks), loaded by `index.html`, `privacy.html` and the `build.py` page template. Ingestion goes through a Vercel rewrite on the site's own domain.

**Tech Stack:** static HTML/JS, posthog-js (snippet loader), Vercel rewrites, Python `build.py`, Playwright (`~/.venvs/pw`).

**Spec:** `/home/opc/projects/joblens-wt/posthog/docs/superpowers/specs/2026-11-05-posthog-analytics-design.md` (§4 portfolio, §6.2, §9).

## Global Constraints

- **Load rules:** PostHog loads only when `location.hostname` matches `/(\.vercel\.app|(^|\.)dabi\.live)$/`, the same test as Vercel Analytics, so it never loads on the Amplify mirror.
- **Ingestion host:** `api_host: "/relay"` (proxied by Vercel to `us.i.posthog.com`; `/relay/static/*` goes to `us-assets.i.posthog.com`) and `ui_host: "https://us.posthog.com"`.
- **Init options:** `person_profiles: "identified_only"`, never call `identify()`, `capture_exceptions: true`, `disable_session_recording: true`, `defaults: "2026-08-30"`.
- **Super properties:** `app: "portfolio"`, `build` (the `?v=` of the page's `die.js`), and `internal: true` when `localStorage.sd_internal === "1"`. Visiting `?internal=1` sets that key; `?internal=0` clears it.
- **Event names and properties** exactly as in spec §6.2, with one change: `archive_filtered` folds into `layer_view_changed`, because the /blog legend and the homepage layer lens are the same `setView` mechanism.
- **Variant keys:** `ai` → `ai_product`, `fintech` → `fintech_b2b`, `strategy` → `product_strategy`, `general` → `general`. `console_command_run.command` is a known command name or `other`, never the typed text.
- **Never hand-edit generated pages.** `build.py` writes `site/blog/**`, `site/work/*.html`, `site/404.html` and the sitemap and feed.
- **Commits and deploy:** commit author Saumya; push with `blog/github_push.py`; Amplify via `SKIP_VERCEL=1 ./deploy.sh`. Vercel `rootDirectory` must stay `site`.
- **Isolation:** work in the worktree `~/portfolio-wt/posthog` (branch `posthog`). The blog cron publishes from `~/portfolio` main on Tue/Sat at 02:00Z.

## Review Focus

1. **Résumé download still works with PostHog blocked or slow.** Tracking must never delay or break the download or the dialog (every `capture` is wrapped). A2 tests this with relay requests aborted.
2. **Mobile layout and boot timing are unchanged:** no new JS errors, `scrollWidth == innerWidth` at 390 px, and the boot plate still lifts by about 1.6 s.
3. **No PostHog on the Amplify host or on localhost** unless the QA host-map is used.
4. **The console never sends what the visitor typed.**
5. **The Vercel rewrite forwards the visitor's IP.** If it doesn't, GeoIP shows Vercel edges. A3 checks the raw `$ip` before IP discarding is switched on.

---

### Task A1: Staging copy and wizard run

- [ ] **Step 1: Build the staging copy** at `~/.hermes/cache/scratch/posthog/portfolio-stage`.
  - Copy `site/` without binaries: keep `*.html`, `*.js`, `*.css`, `*.json`, `*.xml` and `*.webmanifest`; drop fonts, images and PDFs.
  - Add `blog/build.py`.
  - `git init`, then commit a baseline.
  - Never copy `blog/posts/`, `blog/EXPERIENCE.md`, `blog/STYLE.md`, `.impeccable/`, `work/*.md` or `PRODUCT.md`.
- [ ] **Step 2: Write `CLAUDE.md`** in the staging root. It holds the Global Constraints, the spec §6.2 event table, and the editable-file list:
  - `site/index.html`, `site/privacy.html`, `blog/build.py`
  - `site/assets/die.js`, `site/blog/blog.js`, `site/vercel.json`
  - a new `site/assets/ph.js`

  Also state the rules: no `package.json` and no npm (it is a static site with no bundler); use the HTML snippet only; never edit generated pages.
- [ ] **Step 3: Run the wizard in a PTY.**
  - Command: `npx -y @posthog/wizard@latest --install-dir <stage> --project-id 712125 --no-telemetry`.
  - Pass `POSTHOG_WIZARD_API_KEY` through the environment (from `~/.hermes/.env`), never in argv.
  - If no framework is detected, pick `javascript_web`. Answer the prompts using CLAUDE.md, log to `<stage>/wizard.log`, and allow 25 minutes.
- [ ] **Step 4: Collect the wizard's output:** `git -C <stage> diff --stat` and the full diff. The wizard may also have created dashboards or event definitions in PostHog; list them with the API.
  - If the wizard can't run headless, or produces an npm/bundler integration: record the reason in the ledger, keep any useful pieces, and continue A2 by hand. The spec allows this, and Saumya is told in the final report.

### Task A2: Reconcile into the portfolio (worktree `~/portfolio-wt/posthog`)

**Files:**
- Create: `site/assets/ph.js`, `.impeccable/build/qa_posthog.py`
- Modify:
  - `site/index.html`: add the ph.js script tag next to die.js; `krun` calls `Die.resume('command_menu')`; the console `resume` calls `Die.resume('console')`; `run()` reports the command name.
  - `site/privacy.html`: script tag, plus a "This website" paragraph.
  - `blog/build.py`: `PH_TAG` next to `VA_SNIPPET` in `page()`, and the cache-bust regex adds `ph\.js`.
  - `site/assets/die.js`: `resume(src)` emits `resume_chooser_opened`, the option click emits `resume_downloaded`, and `setView` emits `layer_view_changed`.
  - `site/blog/blog.js`: search, debounced to 1 s, emits `archive_searched` with a query of at most 60 characters plus the result count; `data-copy` and `.sbtn` emit `post_shared`; subscribe buttons emit `subscribe_clicked`.
  - `site/vercel.json`: two rewrites before the redirects; keep the existing keys.

**Interfaces:**
- `ph.js` defines `window.SDA = {track(e, p)}`, which never throws and does nothing when PostHog didn't load.
- `die.js`, `blog.js` and `index.html` call only `window.SDA && SDA.track(...)`.
- Delegated listeners in `ph.js` handle:
  - `contact_clicked` (mailto, `#copyMail`, LinkedIn profile, GitHub profile);
  - `demo_clicked` (joblens.club, joblens.club/check, /creditlens);
  - `case_study_previewed` (`button.openb`);
  - `post_finished` (IntersectionObserver on `.pend`, once per page, with `seconds`);
  - `location` = the nearest `section[id]`, `header` or `footer`.
- "This website" paragraph in privacy.html (exact):
  > This website (saumya.dabi.live) uses Vercel Web Analytics and PostHog to count visits anonymously: pages viewed, clicks, scroll depth, country and city, and which résumé version is downloaded. No account, name or email is collected, and IP addresses are discarded after the location lookup. PostHog keeps a small first-party identifier in your browser so a return visit counts once.

- [ ] **Step 1: Write `qa_posthog.py BASE`.** It maps `saumya.dabi.live` to the local clean-URL server (`--host-resolver-rules`), uses a normal desktop Chrome UA, intercepts `**/relay/**` (recording the decoded event payloads and answering 200), and runs at 1440 and 390. It asserts:
  - a home `$pageview` with `app == "portfolio"`;
  - contact résumé link, then the Fintech option, gives `resume_chooser_opened{source:"contact"}` and then `resume_downloaded{variant:"fintech_b2b", source:"contact"}`, and the PDF download still starts;
  - ⌘K → résumé gives `source:"command_menu"`;
  - the JobLens "Try it live" link gives `demo_clicked{demo:"joblens"}`; the email link gives `contact_clicked{channel:"email"}`;
  - a post scrolled to the end gives `post_finished{slug}`; the subscribe page's Feedly link gives `subscribe_clicked{method:"feedly"}`; /blog search "eval" gives `archive_searched{query:"eval"}`;
  - the console `resume` command gives `console_command_run{command:"resume"}`, and an arbitrary console line gives `command:"other"`;
  - zero page errors, `scrollWidth == innerWidth`;
  - with `**/relay/**` aborted, the résumé download still works and there are no page errors;
  - on hostname `localhost`, no PostHog request.
- [ ] **Step 2:** Run it against the unmodified branch. Expected: FAIL (no ph.js).
- [ ] **Step 3:** Apply the reconciled changes, then run `~/portfolio/.venv/bin/python blog/build.py`.
- [ ] **Step 4:** Run `qa_posthog.py`, `qa_boot.py`, `qa_resume.py` and `qa_live.py` (background) against `serve_clean.py`. Expected: all pass, and qa_live shows no new `!!` lines.
- [ ] **Step 5: Commit** `PostHog analytics: ph.js (anonymous), recruiter-signal events, relay rewrite, privacy note` (author Saumya).

### Task A3: Deploy and verify live

- [ ] **Step 1: Ship.** Merge `posthog` into `main` in `~/portfolio`, carrying any blog posts that landed meanwhile. Then run `blog/vercel_guard.py`, then `blog/github_push.py`. Poll `https://saumya.dabi.live/assets/ph.js?nc=$RANDOM` until it returns 200. Then run `SKIP_VERCEL=1 ./deploy.sh` (expect `SUCCEED`) and `blog/check_links.py`.
- [ ] **Step 2: Live event check.** Run a Playwright pass on `https://saumya.dabi.live/?internal=1`: home, résumé chooser, Fintech download, one post read to the end. After 5 minutes, a HogQL query shows each event with `app = 'portfolio'` and `internal = true`.
- [ ] **Step 3: IP forwarding check.** Read the raw `properties.$ip` of those events (IP discarding is still off). It should equal the VM's IP `80.225.247.159`. If it shows a Vercel edge IP instead, switch `api_host` to `https://us.i.posthog.com` (direct) and redeploy before Task A4.

### Task A4: PostHog project settings (shared by both apps)

- [ ] **Step 1:** Using the setup key:
  - `PATCH /api/projects/712125/` with `{"anonymize_ips": true}` (the "Discard client IP data" switch);
  - create the "User Agent Populator" transformation from template `template-user-agent` (enabled, default inputs);
  - append `{"key":"internal","type":"event","value":["true"],"operator":"is_not"}` to `test_account_filters`, keeping the cohort filter, and set `test_account_filters_default_checked: true`.
- [ ] **Step 2:** Verify:
  - a `GET` of the project shows `anonymize_ips: true` and both filters;
  - the hog_functions list shows GeoIP and User Agent Populator enabled;
  - a new test event has `$geoip_country_code` set and no `$ip`.
