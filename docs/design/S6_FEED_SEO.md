# S6: Lighthouse SEO 58 on the feed page

Status: analysis and recommendation only (2026-10-30). No template, router or scorecard change was made.

## What fails

Source: `.cache/scorecard/lh_feed.json` (scorecard run, `https://getjoblens.vercel.app/p/8/feed`, fetched
2026-10-30T12:14:54Z, mobile, fresh guest cookie). Landing (`lh_landing.json`, 12:14:38Z) scores SEO 100.

| Audit | Weight | Feed | Landing | Lighthouse's reason on the feed |
|---|---|---|---|---|
| `is-crawlable` | 4.04 | 0 | 1 | "Page is blocked from indexing": `<meta name="robots" content="noindex">` (feed.html `{% block robots %}`) and response header `x-robots-tag: noindex` (Vercel `headers` rule from `joblens/ops/vercel.py` `_robots_headers()`: `noindex` on everything outside `PUBLIC_PATHS`). With robots.txt reachable it would also cite `Disallow: /p/` (`ROBOTS_DISALLOW` in `joblens/web/router.py`). |
| `robots-txt` | 1 | 0 | 1 | "Fetch of robots.txt failed: Timed out fetching resource". |
| the 7 other weighted audits | 1 each | 1 | 1 | |

Score: (12.04 - 4.04 - 1) / 12.04 = 0.58.

## Root cause

1. **`robots-txt` is a side effect of QA-05, not a robots.txt bug.** The feed run started at 12:14:54Z, inside the
   12:14:53 to 12:19:51 API stall (`journalctl -u joblens-api`: `/robots.txt` requests took 11.5 s at 12:16:08 and
   7.2 s at 12:19:49; nothing was served between 12:16:23 and 12:19:42). The landing run, 16 s earlier, fetched the
   same `/robots.txt` fine. The audit is origin-wide (it fetches `/robots.txt`, not a per-page file), so on a
   healthy API it passes on the feed too: today `/robots.txt` answers 200 in 0.25 s through Vercel. QA-05's
   mitigation (API `MemoryHigh` 1300M → 2560M, background `CPUWeight=20`) removes the cause.
2. **`is-crawlable` fails by design and cannot pass while the feed stays private.** `/p/{id}/feed` is a per-session
   page (a guest's ranked jobs for their own resume, deleted within 24 h, DR-008). It is noindex three ways on
   purpose: meta robots, `X-Robots-Tag`, `Disallow: /p/`. A crawler without the guest cookie gets 401 there anyway.
   Lighthouse's `is-crawlable` has weight 4.04 of 12.04, so **any** noindex page tops out at SEO 66
   ((12.04 - 4.04) / 12.04), below the 95 target, however good the rest is.

So after QA-05, the expected feed SEO is 66, and S6 still fails on the feed unless one of the options below is taken.

## Options

### A. Keep private feeds noindex; ask the owner to scope the SEO target to indexable pages (recommended)
- What: no code change. The owner amends S6 in docs/PLAN.md P9 to "SEO >= 95 on indexable pages (landing);
  feed: Perf/A11y/BP only, and `is-crawlable` must FAIL on per-session pages (privacy check)". Only the owner may
  change a P9 target (anti-gaming rule); an agent must not.
- For: correct behaviour. Indexing per-session, cookie-gated, 24 h pages is wrong for users (privacy) and for
  search (401 to crawlers, thin duplicate content). Turning the requirement into a privacy assertion keeps the
  row meaningful.
- Against: needs an owner decision; S6 stays FAIL until then.

### B. Add a real public, indexable sample feed and point S6 at it (product change + owner sign-off)
- What: a cookie-free page, e.g. `/jobs/sample` ("Jobs matched to a sample resume"), rendering the fictional demo
  resume's top 20 matches server-side, cached for 10 min, with title/description/canonical, listed in the sitemap.
  Private `/p/{id}/feed` stays noindex. S6 would measure the sample page instead of a guest feed, which is a
  change to the judge, so it also needs the owner's approval.
- Exact changes for a later agent (after the web agents finish and the owner approves):
  - `joblens/web/router.py`: new `GET /jobs/sample` route that ranks the demo profile (`joblens/web/demo.py`) with a
    read-only connection, no session, no writes; add `"/jobs/sample"` to `SITEMAP_PATHS`. Do NOT touch
    `ROBOTS_DISALLOW` (`/demo`, `/p/`, `/api/` stay disallowed).
  - `joblens/ops/vercel.py`: add `"/jobs/sample"` to `PUBLIC_PATHS` so the Vercel rule sends `X-Robots-Tag: all`;
    proxy-sync redeploys the rewrite on its next pass.
  - `joblens/web/templates/sample_feed.html`: extends base.html with no `robots` block, a `<link rel="canonical">`,
    reuses the feed card macros, and a CTA to upload a resume. No guest meter, no save buttons.
  - `scripts/scorecard_measure.py` `measure_s6`: lighthouse `/jobs/sample` instead of the guest feed, only with the
    owner's written approval recorded in docs/DECISIONS.md.
  - tests: route returns 200 without a cookie, has no noindex meta, is in sitemap.xml and `PUBLIC_PATHS`, and
    creates no session row.
- For: real SEO value (an indexable page showing what JobLens does with live jobs). Against: more build, cache and
  load on the API (crawlers hit a ranking page; must be cached), and it changes what S6 measures.

### C. Remove noindex from `/p/{id}/feed` (rejected)
- Would raise the measured score (Lighthouse runs with the cookie), but crawlers without the cookie still get 401,
  so it only changes what Lighthouse sees. That is gaming the judge, and it weakens the privacy posture of guest
  pages. Do not do this.

## Recommendation

Take **A** now: QA-05's fix already turns the `robots-txt` failure green (expected feed SEO 66, landing 100), and the
remaining `is-crawlable` failure is the intended privacy behaviour. Put the S6 scope question to the owner in
docs/INBOX.md. If the owner wants organic search traffic, follow with **B** as a product feature, approved and
recorded as a DR before S6 is re-pointed. Never C.

Verification after QA-05 is live: re-run `scripts/scorecard.py` S6 (or the one-off below) and confirm that only
`is-crawlable` fails on the feed:

    CHROME_PATH=~/.cache/ms-playwright/chromium-1243/chrome-linux-arm64/chrome npx -y lighthouse <feed url> \
      --form-factor=mobile --only-categories=seo --output=json --extra-headers=<{"Cookie": "jl_sid=..."}>

A one-off re-run at 16:58Z could not be scored: the live `/p/{id}/feed` answered HTTP 500 (`base.html` line 63:
`GUEST_DAILY_LIMIT` undefined; the production API renders the working-tree templates that another agent is editing).
