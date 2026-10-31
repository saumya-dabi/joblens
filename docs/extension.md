# JobLens Sync: the browser extension (P6)

JobLens Sync is a Chrome extension (Manifest V3, loaded unpacked for v1). When you are signed in to LinkedIn,
Naukri, Indeed, Wellfound or Instahyre in your own browser, it lets you send the job cards you are looking at to
your JobLens feed with one click. JobLens never sees your platform password or cookies, and never logs in anywhere
as you (DR-001).

Code: `extension/` (no build step, no remote code). Server side: `joblens/pairing/` (API and store). Download:
`joblens/web/static/extension/joblens-extension-<version>.zip`, linked from **Connect** (see Install).

## Install (unpacked)

1. On JobLens, open **Connect**, go to **Browser extension** and click **Download the extension** (a zip named
   `joblens-extension-<version>.zip`). Unzip it.
2. Open `chrome://extensions` in Chrome 110 or later (or Edge, Brave or another Chromium browser), and turn on
   **Developer mode** (top right).
3. Click **Load unpacked** and choose the unzipped `joblens-extension-<version>` folder (the one with `manifest.json`
   inside).
4. Optional: pin "JobLens Sync" from the puzzle-piece menu.

The extension needs no `npm install`. `extension/package.json` only holds the test dependency.

The zip is built by `make ext-zip` (`scripts/build_extension_zip.py`): an allow-list of the files the extension runs
(`manifest.json`, `background.js`, `popup.html`, `popup.js`, `popup.css`, `lib/*.js`, `parsers/*.js`, `icons/*.png`)
under one `joblens-extension-<version>/` folder, with byte-identical output for the same files. It takes the version
from `extension/manifest.json`, deletes older zips so one version is served, and refuses to ship a file that links
the private repo. The zip is committed: after any change under `extension/`, run `make ext-zip` and commit the new
zip, or `tests/test_private_repo.py` fails `make check`.

## Pair

1. On JobLens, upload a resume (guest) or sign in, then open **Connect** and choose **Browser extension**. The page
   shows a one-time code such as `ABCD-2345`, valid for 10 minutes.
2. Open the extension popup, type the code and an optional name for this browser, and click **Pair**.
3. The popup now shows **Sync this page**. Paired browsers are listed on the Connect page, where you can remove any
   of them (or all of them).

Pairing rules (server-enforced):
- A code works once and expires after 10 minutes. Asking for a new code cancels the previous unused one.
- 5 wrong codes from one IP address within 10 minutes block further attempts from that IP for the rest of the
  window (HTTP 429).
- The token the extension receives lasts 30 days for a signed-in user. For a guest it lasts only as long as the
  guest session (24 h, DR-008), and it is deleted with the guest's data.
- **Unpair** in the popup revokes the token on the server and forgets it locally. Changing the JobLens URL in
  Settings also forgets it.

## Sync

1. Open a job list: a search results page or a recommended-jobs page (see the per-platform notes below).
2. Scroll the list so the cards you want are loaded. The extension reads only what the page has already rendered.
3. Click the extension icon, then **Sync this page**. The popup shows how many jobs it found, how many are new in your
   feed, and how many already exist in the public index.

Synced jobs become your private jobs (`user_jobs`, `via = extension`). A job that matches an open public job by URL
links to that public row instead of creating a copy. Private rows are visible only to you, and a guest's rows are
deleted with the guest session. Re-syncing the same page is safe: duplicates are ignored.

Limits: at most 100 jobs per request (the extension splits bigger pages into batches) and 1000 jobs per rolling
24 hours per owner (HTTP 429 beyond that, with the number left).

## Privacy: what is read, what is sent

**Read:** only when you click **Sync this page**, and only in the active tab. The platform's parser reads the job
cards already shown: title, company, location, link and job id, posted-date text, salary text, workplace, the
card's short snippet, and the full description of the job that is open in the side panel, if one is open.

**Sent:** only to the JobLens URL set in the popup (default `https://getjoblens.vercel.app`):
- `POST /api/ext/pair` with the pairing code and the browser name you chose;
- `POST /api/ext/jobs` with the bearer token, the platform name, the page URL and the parsed job fields above;
- `DELETE /api/ext/pair` with the bearer token when you unpair.

Requests are sent with `credentials: "omit"`, so no cookies go with them.

**Never:** no passwords, no cookies or session tokens from any site, no profile, messages, applications or contact
data, no browsing history. The extension does not run in the background, crawl, open pages, follow pagination,
scroll, click, apply or submit anything for you. It has no content scripts that run on their own, and it requests
no `cookies`, `tabs`, `history` or `<all_urls>` permission.

**Stored in the browser:** `chrome.storage.local` keeps the JobLens URL, the token and its expiry, the browser name,
and the counts from the last sync.

**Stored on the server:** the sha256 of the token, never the token itself. Pairing codes are stored the same way.
The synced jobs are kept as private rows, and each sync is recorded in `sync_runs` (counts only).

## Permissions

| Permission | Why |
|---|---|
| `activeTab` | Read the tab you are on, only after you open the popup |
| `scripting` | Inject the platform parser into that tab when you press Sync |
| `storage` | Keep the JobLens URL and the token |
| Host permissions: `https://www.linkedin.com/jobs/*`, `https://www.naukri.com/*`, `https://*.indeed.com/*`, `https://wellfound.com/*`, `https://www.instahyre.com/*` | The five platforms' job pages |
| Host permission: `https://getjoblens.vercel.app/*` | The JobLens API |

A custom JobLens URL (for example `http://localhost:8710` in development) works through CORS. The API sends
`Access-Control-Allow-Origin` only to `chrome-extension://` origins, and only on `/api/ext/*`.

## Per-platform notes and limitations

Each parser is a pure function, `parse(document, location) -> {platform, jobs[]}`, in `extension/parsers/<platform>.js`.
It tries stable anchors first (ids in data attributes and job-link URLs, then ARIA labels and test ids), then falls
back to text patterns on the card's lines, and then to schema.org `JobPosting` JSON-LD for single job pages.
Platforms change their markup often. The fixtures are synthetic pages modelled on each platform's public DOM
structure, not saved real pages, so a live page can drift from them. When a sync finds 0 jobs on a list that clearly
has cards, the selectors need an update: add a new fixture that reproduces the new markup, then fix the parser.

| Platform | Pages | Anchors | Known limits |
|---|---|---|---|
| LinkedIn | `/jobs/search/`, `/jobs/collections/*` (recommended, top picks) | `data-occludable-job-id`, `data-job-id`, `/jobs/view/<id>` and `?currentJobId=<id>` links, the link's `aria-label` | Long lists are virtualised, so cards scrolled far out of view are empty and skipped: scroll through the list before syncing. Only the job open in the side panel gets a full description. A single `/jobs/view/<id>` page is parsed only through its JSON-LD, if any. The public LinkedIn index uses the same `/jobs/view/<id>` URL, so matches link to the public row. |
| Naukri | Search results, `mnjuser/recommendedjobs` | `data-job-id`, `a.title`, `/job-listings-…-<id>` links | "Not disclosed" salaries are dropped. Lakh ranges ("12-18 Lacs PA") become INR yearly min/max on the server. Experience and skills tags are added to the description. |
| Indeed | `/jobs?q=…` on any `*.indeed.com` country site | `data-jk`, `jk=` in links, `data-testid` attributes | URLs become `/viewjob?jk=<jk>` on the same country host. "Posted" or "Active N days ago" is used as the posted date. Only the job open in the right pane gets the full description. |
| Wellfound | `/jobs` (results grouped by startup) | `/jobs/<id>-<slug>` links, `/company/<slug>` links, `data-test="StartupResult"` | No description on the list page. Equity ranges are dropped from the salary text. |
| Instahyre | `/candidate/opportunities/` | `.employer-block`, "Company - Title" headings, `/job-<id>-<title>-at-<company>…` links | The page shows no posted date. When class names change, the link slug identifies the title and company lines. |

## API (server)

`joblens/pairing/api.py` (contract in its docstring) with `joblens/pairing/store.py`:

- Web (cookie session): `POST /api/pairing` returns `{code, expires_at}`. `GET /api/pairing` returns `{devices}`.
  `DELETE /api/pairing` revokes everything. `DELETE /api/pairing/{id}` revokes one device.
- Extension: `POST /api/ext/pair`, `DELETE /api/ext/pair`, and `POST /api/ext/jobs`, with explicit `OPTIONS`
  handlers. CORS headers are also set on error responses.
- Each job goes through `joblens.userjobs.store.add_user_job(via="extension", platform, external_ref=external_id)`.
  Before that, the server strips tracking parameters from platform URLs, turns relative "posted" text into a
  timestamp, and parses INR lakh ranges. Each batch is one `sync_runs` row.

**Storage decision (no new migration).** Pairing codes reuse migration 0008's `pairing_tokens` table:
`token_sha256 = sha256("code:" + code)` and `label = 'code:pending'`. Device labels can never start with `code:`.
Code rows are excluded from device lists and are never accepted as bearer tokens. Redeeming a code deletes its row,
which makes codes one-time. This keeps ownership and the guest-purge cascade identical for codes and tokens, and
avoids a schema change while the ingest timers migrate the live DB. The cost is one shared table with a label
convention.

Two simplifications:
- The 1000-a-day cap is counted per owner from `sync_runs`, not per token. With several paired browsers, this is
  stricter than a per-token cap.
- The wrong-code throttle lives in process memory, which is enough for the single API process. It resets when the
  API restarts.

## Tests

- `make ext-test` runs `npm ci --prefix extension` (only when `node_modules` is missing), then
  `node --test extension/test/`. That covers fixture parsing for every platform, purity (no fetch, no DOM changes),
  the server-contract field limits, the JSON-LD fallback, platform detection, and the API client against a fake
  fetch.
- `tests/test_extension_parsers.py` runs the same Node tests from `make check`. It skips with a reason when Node or
  `extension/node_modules` is missing. `ext-test` is not part of `check`, because `npm ci` needs the network.
- `tests/test_extension_manifest.py` checks the manifest fields, least-privilege permissions, no remote code, and
  the privacy guardrails (no cookies, passwords, clicks or polling).
- `tests/test_pairing_api.py` covers the pairing API: codes, throttle, bearer auth, revocation, caps, guest expiry,
  CORS and ownership.
- `tests/test_private_repo.py` checks the download: the committed zip equals a fresh build byte for byte, ships
  exactly the allow-list under `joblens-extension-<version>/`, matches the manifest version, and is served from
  `/connect`.
