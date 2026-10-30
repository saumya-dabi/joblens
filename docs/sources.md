# Sources

Every connector lives in `joblens/ingest/sources/`. Timer groups are in `joblens/cli.py` (`GROUPS`) and
`deploy/systemd/`: **ats** every 6 h, **workday** daily, **feeds** every 2 h (the feeds run ends with `joblens expire`,
then `joblens retain`).
LinkedIn guest runs only on demand (`joblens fanout`, on a user's titles and locations). ToS notes come from spike S1
(`spikes/001-source-reachability/README.md`). Health: `joblens sources`; acceptance metrics: `joblens stats`.

**Closure.** *Snapshot*: one fetch returns the board's whole listing, so postings missing from it are marked gone and
a job with no live badge left is closed (`run._write` → `store.mark_gone`, scoped to the board). *Expire*: the
source only shows recent or matching postings, so a badge is marked gone when it hasn't been seen for 21 days and the job
closes once no live badge is left (`joblens/ingest/expire.py`). Feed runs also skip postings older than 45 days, since
the default view hides them anyway (`run._write`).

**Visibility.** The `visible_jobs` view (migration 0005): open, and `COALESCE(posted_at, first_seen_at)` within 45
days. The store clamps a future `posted_at` to first sight and drops dates before 2000.

**Retention.** `joblens retain [--dry-run] [--checkpoint]` (`joblens/ingest/retention.py`); the feeds group run ends
with it, after `expire` (about 1 s on the live DB). It deletes public jobs closed more than 30 days ago unless a user
saved them (`saved_jobs` keeps pointing at a live row; private `owner_user_id` jobs are never touched). FTS rows go
through the `jobs_ad` trigger, and badges and `match_cache` rows through `ON DELETE CASCADE` (migration 0006 indexes
`saved_jobs(job_id)` and `match_cache(job_id)` for this). Badges gone more than 7 days keep only the `raw_json` keys
the code reads: requisition ids, which the store's same-board veto still reads on closed candidates, and the `_badge`
snapshot. `source_runs` and `request_budget` rows older than 30 days and `fanout_cache` entries older than 7 days are
pruned. Deletes free pages inside the file. Only `VACUUM` returns them to the OS, and it rewrites the whole file under
an exclusive lock, so don't run it while an ingest unit is running. `retain` reports what it would reclaim
(`vacuum_would_reclaim_bytes` = freelist pages × page size).

Where the space goes (live DB, 2026-10-29 ~20:50 UTC, 2.68 GB plus a 479 MB WAL, `dbstat`):

| Object | MB | Note |
|---|---|---|
| `jobs` | 1,755 | `description_text` is 1,419 MB of it: 684 MB on the 143,930 visible jobs, 736 MB on the 155,309 open jobs older than 45 days (122 MB older than a year) |
| `jobs_fts` (data) | 729 | full-text index over title, company, location and description |
| `job_sources` | 67 | `raw_json` 11.5 MB |
| indexes | ~120 | largest: `idx_jobs_canonical` 25 MB |

Only 24 jobs were closed and 84 badges gone on day one, so retention reclaims nothing yet: it stops growth. The first
live run (2026-10-29 21:26 UTC) deleted and trimmed nothing in 0.69 s. A `PRAGMA wal_checkpoint(TRUNCATE)` after it
(no ingest writer was mid-transaction) took the WAL from 479 MB to 0. The freelist is 64 KB, so `VACUUM` would reclaim
almost nothing today. ATS snapshots close postings every run, and without retention closed rows would stay forever.
Options for the bigger win
(not done, since each needs a product decision): drop descriptions of open jobs that the default view hides (older
than 45 days, ~736 MB plus their FTS share), or keep descriptions out of the FTS index.

**Re-split.** `joblens resplit [--dry-run] [--limit N] [--refetch] [--audit FILE]` (`joblens/ingest/resplit.py`) is
a one-off pass. It re-judges jobs merged before the store vetoes existed (`evals/dedupe/PROD_CHECK.md`) and is safe
to run again. `--refetch` first fetches each needed board once (Greenhouse, Lever, Ashby, Workable and Recruitee
return a whole board per request) into `.cache/resplit/`, so each badge's own title, place, requisition id and full
text are known.

| Source | Endpoint | Auth | Group / cadence | Rate limit (ours) | Closure | Posting date used | ToS / attribution |
|---|---|---|---|---|---|---|---|
| greenhouse | `boards-api.greenhouse.io/v1/boards/<slug>/jobs?content=true` | none | ats, 6 h | 0.5 s/host spacing | snapshot per board | `first_published` (not `updated_at`, which changes on every edit; none → first seen) | Public Job Board API; link to `absolute_url` |
| lever | `api.lever.co/v0/postings/<slug>?mode=json` (EU: `api.eu.lever.co`) | none | ats, 6 h | 0.5 s/host | snapshot per board | `createdAt` (Lever has no publish date) | Public Postings API; link to `hostedUrl`. Company name from `data/seeds/company_names.tsv` |
| ashby | `api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true` | none | ats, 6 h | 0.5 s/host | snapshot per board (unlisted skipped) | `publishedAt` | Public Job Postings API for career pages. Company name from `company_names.tsv` |
| workable | `apply.workable.com/api/v1/widget/accounts/<slug>?details=true` | none | ats, 6 h | 1.5 s/host | snapshot per board | `published_on` (else `created_at`) | Undocumented public widget API; official API needs a token; 429s on bursts |
| recruitee | `<slug>.recruitee.com/api/offers/` | none | ats, 6 h | 1 s/host **and** 1 req/s for all of `recruitee.com`; 429 → domain back-off, 4 in a row → domain skipped, source paused 6 h | snapshot per board | `published_at` (else `created_at`) | Public Careers Site API |
| smartrecruiters | `api.smartrecruiters.com/v1/companies/<id>/postings` (100/page) | none | ats, 6 h | 0.5 s/host | snapshot when the whole list was read (cap reached → no closure) | `releasedDate` | Public Posting API for career sites. List has no description |
| workday | `<tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` (POST, 20/page) | none | workday, daily | 1 s per tenant host **and** 0.5 s per data centre (`wdN.myworkdayjobs.com`); 429 → back-off on that data centre; run capped at 225 min, stalest sites first | snapshot when ≤ 1,000 jobs per site | "Posted N Days Ago" → date (approx.; "30+ Days" → 30) | Undocumented internal JSON behind public career sites: grey area, be gentle. No description in the list |
| himalayas | `himalayas.app/jobs/api` (20/req, cursor) | none | feeds, 2 h | 1 s | expire (21 d) | `pubDate` | Public API; attribution + link back |
| themuse | `www.themuse.com/api/public/jobs?page=N` (20/page) | none (key optional) | feeds, 2 h; fan-out | 7.5 s (500 req/h) | expire (21 d) | `publication_date` | Public API; attribution/link to The Muse. No date sort: most pages are old, so stale postings are skipped |
| arbeitnow | `www.arbeitnow.com/api/job-board-api?page=N` | none | feeds, 2 h | 3 s (header: 50/min) | snapshot when the walk reached the last page, else expire | `created_at` | Free public API, "please link back" |
| jobicy | `jobicy.com/api/v2/remote-jobs?count=100` | none | feeds, 2 h | 2 s; 48 req/day | expire (21 d) | `pubDate` | Credit + direct link; apply buttons must go to the Jobicy URL |
| remoteok | `remoteok.com/api` | none | feeds, 2 h | 2 s; 48 req/day | expire (21 d) | `date` (else `epoch`) | Must link back (dofollow) and name Remote OK, else the API is suspended; no logo |
| adzuna | `api.adzuna.com/v1/api/jobs/<cc>/search/<page>` | app_id + app_key (not set yet) | feeds, 2 h; fan-out | 2.5 s; 250 req/day | expire (21 d) | `created` | Attribution "Jobs by Adzuna" and use `redirect_url` |
| jooble | `jooble.org/api/<key>` (POST) | API key (not set yet) | feeds, 2 h; fan-out | 2 s; 100 req/day | expire (21 d) | `updated` (Jooble exposes no posting date) | Partner API; link to Jooble URLs |
| usajobs | `data.usajobs.gov/api/search` | API key + email UA (not set yet) | feeds, 2 h | 2 s; 200 req/day | snapshot when all pages were read, else expire | `PublicationStartDate` | US federal open data |
| linkedin_guest | `www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search` | none (guest) | on demand only (`fanout`) | 4 s; 400 req/day budget shared with any other LinkedIn guest traffic from the host IP; 6 h pause on 429/999; kill switch `SOURCE_LINKEDIN_GUEST` | expire (21 d) | `<time datetime>` on the card (search limited to 30 days) | robots.txt disallows the path; the User Agreement prohibits scraping. Tiny per-user volume only |

Seeds: `data/seeds/<ats>.txt` (spike S1 Common Crawl + the CC0 board directory, `scripts/seed_merge.py`). Company
names for slug-only boards: `data/seeds/company_names.tsv`, built by `scripts/build_company_names.py` from the boards'
own hosted pages (`jobs.lever.co/<slug>` `<title>`, `jobs.ashbyhq.com/<slug>` `organization.name`), 1 request/second per
host; the directory's `company` column only repeats the slug for Lever and Ashby, and the Ashby API has no name field.
Boards without an entry fall back to a prettified slug (`seeds.prettify_slug`).

## Reliability: rate limits, writes, dead boards, memory

**Rate limits per domain** (`joblens/ingest/http.py`). Every request is spaced per host (the host lock is held for the
request). Multi-tenant ATS domains, where each customer board is its own subdomain but the vendor rate-limits the
domain, also share one schedule of request *starts* across all their subdomains and worker threads
(`http.DOMAIN_RULES`):

| Rate key | Hosts | Interval | Why |
|---|---|---|---|
| `recruitee.com` | `<slug>.recruitee.com` | 1.0 s (1 req/s for all boards) | Recruitee answered 429 at ~5.6 req/s spread over subdomains (2026-10-29, 41 of 996 boards done). No published limit for the Careers Site API |
| `wdN.myworkdayjobs.com` | `<tenant>.wdN.myworkdayjobs.com` | 0.5 s per data centre (wd1, wd3, wd5, …), on top of 1 s per tenant | Undocumented API; the old run reached ~11 req/s across tenants. Seeds: wd1 1,569 sites, wd5 930, wd3 786, others < 200 |
| host | `boards-api.greenhouse.io`, `api.ashbyhq.com`, `api.lever.co` / `api.eu.lever.co` | 0.5 s | Single-host APIs: the host is already the vendor |
| host | `apply.workable.com` | 1.5 s | Single host; 429s on bursts |
| host | `api.smartrecruiters.com` | 0.5 s | Single host |

On a 429 the ATS connectors (`client_options["retry_429"]`: 4 for Recruitee, 3 for the others) pause that rate key
(the domain for multi-tenant hosts, else the host) for `Retry-After` or 30 / 60 / 120 / 240 s, double its interval for
the rest of the run, and retry. When a key runs out of retries it is blocked for the run: the runner skips the
remaining boards on it without a request (`connector.target_host`), and the source is paused 6 h at the end of the run
(`sources.paused_until`, read back and logged). Other data centres or hosts keep going. Single-host sources still pause
on their first exhausted key; LinkedIn (`retry_429 = 0`) still stops for 6 h on its first 429/999. Every request has
httpx's 25 s per-operation timeout plus a 120 s total deadline and a 64 MB body cap (`PoliteClient._send`), so a
trickling server can't hold a worker.

**Writes** (`joblens/ingest/store.py`, `run.py`). Worker threads only fetch. The source thread writes, and every write
in a process goes through one lock (`store.WRITE_LOCK`), so the six sources of the ats group queue in Python instead of
racing in SQLite's busy handler. Transactions are short (`WRITE_BATCH` = 200 jobs), ingest connections wait up to
120 s for another process's lock (`store.configure_writer`), and `store.retry_locked` retries a locked unit 3 more
times (5, 20, 60 s). If a target still can't be written it is recorded as `write failed: …` and the run goes on; no
write error ends a source any more. Each `source_runs` row is written once, finished, so no `running` rows are left.
`http_requests` per row is now the target's own count (a per-thread counter); before, parallel workers inflated it
(Greenhouse showed 26,417 requests for 4,407 boards; the real count is about one per board).

Why the first Workday run stopped recording after 22 sites (2026-10-29 18:37 → 22:21): `_write` raised
`TypeError("'NoneType' object is not subscriptable")` on `absa.wd3/ABSAcareersite`. The code that run had loaded
looked a company up only by name after an `INSERT … ON CONFLICT DO NOTHING` that had conflicted on the
`(ats, ats_slug)` index (fixed in the store since). The exception left the `source_runs` row at `running`, and because
it was raised inside `with ThreadPoolExecutor`, the executor's exit waited for all ~3,900 queued sites to be fetched
and thrown away (3 h 44 min) before the error surfaced. Workable's `database is locked` (19:35 → 20:54) followed the
same path. Now a failed target is recorded and the loop goes on, pending fetches are cancelled
(`shutdown(cancel_futures=True)`) if the loop itself fails, and `write failed` lines carry the traceback.

**Time budget and rotation.** `ingest-group --max-minutes N` stops starting new targets after N minutes; the unit uses
225 (TimeoutStartSec is 4 h), so a run ends with its summary instead of a SIGTERM. Targets run stalest first (never
fetched, then oldest `source_runs.started_at`), so the Workday seed list, which doesn't fit in one run, rotates.

**Dead boards.** A seeded board whose last two finished runs both answered 404/410 goes on
`data/seeds/dead/<ats>.tsv` (slug, date, reason) and `seeds.load_seeds` skips it; `--target` still fetches it, and
deleting its line brings it back. `joblens ingest-errors [--since ISO]` (read-only) counts failed targets per source
by HTTP status or exception, with `gone_once` (one more 404 makes it dead), `gone_twice` and `on_dead_list`.

Triage of the first ATS run (2026-10-29 18:35–20:54 UTC): every recorded target error was a 404 — Greenhouse 624,
Ashby 79, Workable 69, Lever 57, Recruitee 1 (830 boards, all `gone_once`). The run's other failures never reached
`source_runs`: Workable stopped on `database is locked`, and the journal's 14 `retry` lines carried no host.

**Memory.** The old runner submitted every target at once and kept each finished future, holding a whole board's
postings, until the source ended, so memory grew with the jobs fetched (the ats unit hit its 2 GB cap and swapped
3.3 GB). Now at most `workers + 2` boards are in flight, single-host sources use at most 2 workers (`max_workers`:
Lever 3, Recruitee 4; more workers only queue on the host lock while holding fetched boards), a board's raw postings
are freed as they are normalized, and connectors drop the response body once parsed. The unit also sets
`MALLOC_ARENA_MAX=2`, `MALLOC_MMAP_THRESHOLD_=131072` and `MALLOC_TRIM_THRESHOLD_=262144`: with six fetch threads,
glibc kept freed memory in per-thread arenas (a probe showed ~410 MB of anonymous memory against ~50 MB of live
Python objects and 2 MB of SQLite). Measured peak RSS (`/usr/bin/time -v`, 2026-10-29):

| Run | Old runner | New runner |
|---|---|---|
| Synthetic, offline, scratch DB: 600 boards × 40 fictional jobs × ~6 KB | 302 MB | 137 MB |
| Same, 1,200 boards | 476 MB | 139 MB (flat) |
| `ingest greenhouse --limit 300 --workers 6`, scratch DB (12.3k jobs) | 658 MB | 523 MB (before the worker caps) |
| `ingest-group ats` minus Recruitee, `--limit 150 --workers 6`, scratch DB (38k jobs) | – | 828 MB without worker caps; 641 MB with; **389 MB** with caps + malloc settings |
| Live `ingest-group ats --only recruitee` (996 boards, live DB, default malloc) | – | 752 MB |
| One 2,550-job Greenhouse board (`andurilindustries`, 44.7 MB JSON), default malloc | – | 294 MB |

What remains is per board, not per run: the biggest boards (a 45 MB Greenhouse body, ~80 MB parsed, its postings
before and after normalizing) set the peak. The unit adds `MemoryHigh=1600M` and `MemorySwapMax=512M` so a regression
is throttled or killed rather than swapping the shared VM.

## Freshness findings (live DB, 2026-10-29 19:35 UTC, first ingest runs still in progress)

Share of open jobs posted in the last 30 days, by source (`joblens stats`):

| Source | Open jobs | Posted ≤ 30 d | Older than 1 year | Reading |
|---|---|---|---|---|
| greenhouse | 133,375 | 33% | 10% | Real `first_published` dates: big boards keep evergreen and long-running reqs open. Every sampled job had `first_published`, so the `updated_at` fallback (now removed) was not what skewed the share |
| ashby | 51,976 | 38% | 4% | `publishedAt`; same evergreen pattern |
| workable | 31,200 | 30% | 13% | `published_on` |
| lever | 22,985 | 48% | 14% | `createdAt` |
| smartrecruiters | 16,706 | 63% | 2% | `releasedDate` |
| himalayas | 4,983 | 94% | 1% | feed of recent remote jobs |
| workday | 4,180 | 66% | 0% | relative dates; "30+ Days Ago" maps to exactly 30 days, so it never counts as recent |
| arbeitnow | 4,112 | 90% | 1% | |
| themuse | 1,993 | 16% | 71% | The API has no date sort and serves postings years old. Fixed: feed runs now skip postings older than 45 days, and the ones already indexed expire after 21 days unseen |
| recruitee | 799 | 26% | 34% | |

Overall: 39.0% of 269,909 open jobs were posted in the last 30 days (by `posted_at`; 39.1% with the `first_seen_at`
fallback, which only matters for 0.1% of jobs), against the P2 target of 50%. Among the 132,975 jobs visible under the
45-day rule it is 79.2%. The share fell as the first ATS run added more Greenhouse and Workable boards (45.6% at 90k
jobs). The gap is structural: ATS boards are complete snapshots and keep long-open requisitions, and their dates are
real, not mis-mapped. No source had a better posting-date field left unused (Lever's API has no publish date;
Greenhouse `first_published` and Ashby `publishedAt` already are the publish dates). Whether the 50% target counts all
open jobs or the default (visible) view is a call for the plan: `joblens stats` reports both.
