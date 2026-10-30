# Spike 001 — Source reachability (global job index)

**Question:** which job sources can JobLens P2 ingest from this VM, for free, within ToS — and can we reach
≥8 live sources, ≥20,000 unique open jobs and ≥25 countries?

**Run:** 2026-10-29, Oracle ARM VM (shared IP), `JobLensBot/0.1 (+https://getjoblens.vercel.app)` UA for APIs,
desktop-Chrome UA for HTML sites. ≤1 req/s per host, 20 s timeouts, hard caps on scraped hosts
(LinkedIn: 2 requests used of 3 allowed, 4.5 s apart, no 429/999 seen). Supersedes the earlier shallow README
(re-verified: Remotive's feed has shrunk to 12 jobs; Ashby `linear` exposes no salary but `openai` does).

```
../../.venv/bin/python probe.py sources [--only NAME ...] [--reuse-robots]   # -> results.json, samples/*.json
../../.venv/bin/python probe.py seed --skip-index-api [--ats lever ...]     # -> seeds/*.txt, seeding.json
```

Files: `probe.py` (probe + seeding), `results.json` (per-source records + seeding summary),
`samples/<source>.json` (probe metadata, raw field names, 2 normalised sample jobs), `seeding.json`
(Common Crawl details, per-slug validation), `seeds/<ats>.txt` (slugs, one per line).

## Source table

Fields = date / location / salary / description in the list response (Y = all sampled jobs, partial = some, N = none).
"Jobs/req" = jobs returned by the one sample request (the whole board for most ATS APIs).

| # | Source | Works (HTTP) | Auth | Jobs/req (reported total) | Date/Loc/Salary/Desc | Rate limit (doc / observed) | ToS / robots |
|---|---|---|---|---|---|---|---|
| 1 | Greenhouse board API (`stripe`) | yes (200) | none | 729 (whole board) | Y/Y/N*/Y | none documented; no RL headers | Public Job Board API; link to `absolute_url`. *`pay_input_ranges` empty; pay text in 25/729 descriptions |
| 2 | Lever postings API (`spotify`) | yes (200) | none | 89 (whole board) | Y/Y/N/Y | none documented (cache asked) | Public Postings API; link to `hostedUrl`. One transient 20 s timeout on a rerun |
| 3 | Ashby posting API (`openai`, includeCompensation) | yes (200) | none | 812 (whole board) | Y/Y/partial 646/812/Y | none documented | Public Job Postings API for career pages. Salary depends on company setting (`linear`: 0) |
| 4 | Workable widget v1 (`huggingface`) | yes (200); v3 POST also 200 | none | 6 (whole board) | Y/Y/N/Y | community reports 429 on bursts | Undocumented-public widget API; official API needs a token |
| 5 | SmartRecruiters posting API (`BoschGroup`) | yes (200) | none | 100/page (5,039) | Y/Y/N/N (detail call gives desc) | not documented; 1 detail call per job for desc | Public Posting API for career sites. `Visa` slug 404 |
| 6 | Recruitee offers API (`bunq`) | yes (200) | none | 24 (whole board) | Y/Y/N/Y | none documented | Public Careers Site API |
| 7 | Workday cxs JSON (nvidia wd5, salesforce wd12, adobe wd5) | yes (200 ×3) | none | 20/page (2,000 / 1,576 / 286) | Y (relative "Posted Today")/Y/N/N (detail call gives desc) | max 20/page; `total` caps at 2,000 | Undocumented internal JSON behind public career sites — grey area, be gentle |
| 8 | Adzuna API | no (400 without key) | app_id+app_key, free signup developer.adzuna.com — **keys absent** | — | (docs: Y/Y/Y/snippet) | free: 25/min, 250/day, 2,500/month | Attribution "Jobs by Adzuna" + use `redirect_url` |
| 9 | Jooble API | no (403 Cloudflare "Just a moment", no key) | API key, free signup — **key absent** | — | (docs: Y/Y/Y/snippet) | ~500 req/key default | Partner API; link to Jooble URLs |
| 10 | Remotive API | yes (200) | none | **12 (total 12)** | Y/Y/partial 7/12/Y | legal notice: ≤4 calls/day; jobs delayed 24 h | Credit + link back; **must not resubmit to other boards; showing jobs to collect signups breaches ToS**; full feed paid ($5k/mo) |
| 11 | Arbeitnow API | yes (200) | none | 300/page | Y/partial 294/300/N/Y | `x-ratelimit-limit: 50` (per min) | Free public API, "please link back"; site ToS applies. EU/DE-heavy |
| 12 | RemoteOK API | yes (200) | none | 99 (latest only) | Y/partial 44/99/partial 22/99/Y | none documented | Must link back (dofollow) + name Remote OK, else API suspended; no logo |
| 13 | Himalayas API | yes (200) | none | 20/req (127,692) | Y/partial 17/20/partial 10/20/Y | max 20/request | Public API; attribution + link back |
| 14 | The Muse API v2 | yes (200) | none (key optional) | 20/page (414,879 reported, 20,744 pages) | Y/Y/N/Y | `x-ratelimit-limit: 500` per 3600 s (3,600/h with key) | Public API; attribution/link to The Muse. US-heavy |
| 15 | Jobicy API v2 | yes (200) | none | 50 (count ≤100) | Y/Y/partial 24/50/Y | docs: poll ~hourly | Credit + direct link; apply buttons must go to Jobicy URL |
| 16 | USAJobs search API | no (401 unauthenticated) | API key + email UA, free signup developer.usajobs.gov — **absent** | — | (docs: Y/Y/Y/Y) | per key; 500 rows/page | US federal open data; US-only |
| 17 | LinkedIn guest search (HTML fragment) | yes (200), 2 requests total | none (guest) | 10 cards | Y/Y/N/N (desc = 1 extra call/job) | 429/999 after bursts; shared IP | **robots.txt disallows the path for `*`, our bot and even Googlebot; User Agreement prohibits scraping** |
| 18 | Naukri jobapi v3 | no (**406 "recaptcha required"**) | appid/systemid headers + reCAPTCHA | — | — | Akamai/reCAPTCHA | robots allows `/jobapi/v3/search` but ToS prohibits automated access |
| 19 | Wellfound `/jobs` (HTML) | yes (200, browser UA, no challenge) | none for page 1 | 49 (Apollo state in `__NEXT_DATA__`) | Y/partial 48/49/Y/N | Cloudflare (not triggered at 2 req) | robots allows `/jobs`; **ToS prohibits scraping**; full search needs login |
| 20 | Instahyre `api/v1/job_search` | yes (200, browser UA) | none | 20 (12,656 total) | N/Y/N/keywords only | undocumented | robots has 0 disallow rules; ToS forbids automated scraping; internal API, India only |
| 21 | Cutshort `/jobs/product-manager-jobs` | partial (200 with bot UA) | none | 50 job links (no structured list in `__NEXT_DATA__`) | — | Cloudflare (not triggered) | robots allows path; ToS restricts automated reuse |
| 22 | iimjobs `/c/product-management-jobs` | partial (200, browser UA) | none | 0 parsable (Next.js shell; jobs load via client XHR) | — | undocumented | robots allows path; Info Edge ToS prohibits scraping |
| 23 | hirist `/c/product-management-jobs` | partial (200, browser UA) | none | 0 parsable (same Next.js shell as iimjobs) | — | undocumented | robots allows path; Info Edge ToS prohibits scraping |
| 24 | Indeed `in.indeed.com/jobs` + `/rss` | **no (403 Cloudflare challenge ×2)** | — | — | — | Cloudflare bot management | ToS prohibits scraping; RSS 403; Publisher API closed |

The robots.txt verdicts come from Python `urllib.robotparser`, which uses first-match semantics. Take "allowed" as a rough signal, not a guarantee. The rate-limit and ToS columns combine observed headers and API legal notices with documented terms that I know but did not re-fetch in this run.

## Common Crawl seeding (ATS board discovery)

**Index API result:** `collinfo.json` → newest crawl `CC-MAIN-2026-43`. `showNumPages` worked (boards.greenhouse.io 2 pages,
job-boards.greenhouse.io 5, jobs.lever.co 1, jobs.ashbyhq.com 1, apply.workable.com 2, myworkdayjobs.com domain 6),
but **data page requests returned 504 Gateway Time-out at ~10 s** (also on CC-MAIN-2026-38), even with retries/backoff
(one greenhouse page succeeded early: 827 lines).
**Working path:** stream `cluster.idx` (104 MB from CloudFront), find the cdx blocks for each SURT prefix, then Range-fetch
those gz blocks from `data.commoncrawl.org`. The whole seeding run took about 3 minutes. Build on this path.

Validation: 15 random slugs per ATS (seed 42), checked against the live public API. A "hit" means HTTP 200 and at least 1 job.

| ATS | CC captures read | Unique slugs (`seeds/*.txt`) | Hit rate | Avg jobs / live board | Median | Est. open jobs (slugs × hit × avg) | Conservative (× median) |
|---|---|---|---|---|---|---|---|
| Greenhouse (boards. + job-boards.) | 72,004 (26 blocks) | 3,830 | 0.80 (12/15) | 22.5 | 9 | ~68,900 | ~27,600 |
| Lever | 524 (1 block; Lever is barely crawled) | 261 | 1.00 (15/15) | 53.7 | 45 | ~14,000 | ~11,700 |
| Ashby | 4,105 (2 blocks) | 1,025 | 0.93 (14/15) | 47.8 | 14 | ~45,700 | ~13,400 |
| Workable | 16,126 (6 blocks) | 3,818 | 0.27 (4/15; 8 live-but-empty, 3×404) | 13.5 | 15 | ~13,800 | ~15,300 |
| Workday (tenant.wdN/site) | 77,200 (27 blocks) | 3,425 (1,663 unique tenants) | 0.93 (14/15) | 313.7 | 116 | ~1,000,000 (inflated: big employers; `total` caps at 2,000) | ~370,000 |

**Countries:** location strings from only the 59 live sampled boards already cover **30 countries**, including the US, UK, India, Germany,
France, Canada, Brazil, Mexico, Japan, Singapore, Poland, Spain, Israel, Korea, the Philippines, Argentina, Colombia and Chile.

**Caveats:**
- Workday seed parsing picks up some junk site paths (one 404 had a job slug glued onto the site name) and several sites per tenant.
- Workday `total` saturates at 2,000.
- Each hit rate comes from 15 slugs, so treat it as ±~20 pp.
- Estimates assume jobs don't overlap across boards.

**Other free seed lists:**
- `kalebconfer-sys.github.io/job-board-directory` publishes a free CSV/JSON of 12,236 boards confirmed live: Greenhouse 3,576, Ashby 2,486,
  Workable 1,875, Workday 1,363, Recruitee 1,043, Personio 866, Rippling 864, Lever 163. It says "no attribution required". Combine it with
  the CC seeds, especially for Recruitee, Personio and Rippling, which this spike did not seed.
- Open-source ATS aggregators on GitHub (e.g. `timmKal01/ats-jobs-aggregator`) use the same endpoint shapes.
- An operator-provided list has 55 hand-picked Indian-startup boards.

## Verdict: VALIDATED (with constraints)

**Tier-1 for P2 bulk ingestion.** These are keyless, use documented or stable public JSON, and allow this use with attribution or link-back:

- **ATS boards** (seeded from Common Crawl + the free directory):
  1. Greenhouse
  2. Lever
  3. Ashby
  4. SmartRecruiters
  5. Recruitee
  6. Workable (widget API)
  7. Workday cxs — undocumented but public JSON. Rate-limit it hard; 20 per page; descriptions need 1 call per job.
- **Aggregator APIs:**
  8. Himalayas — 127k remote jobs, 20 per request
  9. The Muse — 500 requests/hour
  10. Arbeitnow — 300 per page, EU
  11. Jobicy
  12. RemoteOK — attribution and a dofollow link are mandatory

**Against the targets:**
- **≥8 live sources:** yes, 12.
- **20,000+ unique open jobs:** yes. On the conservative median estimate, Greenhouse + Ashby + Lever alone give ~52k, before counting Workday, Himalayas or The Muse.
- **25+ countries:** yes, 30 seen in a 59-board sample.

**Become tier-1 after free signup (no keys in `~/.hermes/.env` yet):**
- Adzuna: about 20 countries and salary data, but 250 requests/day means incremental updates only.
- Jooble: needs a key; the endpoint is currently behind Cloudflare.
- USAJobs: US federal jobs only.

**On-demand / search-style only.** Use these for per-user queries at tiny volume, never bulk crawls. Treat them as "deep-link out" candidates, not indexed sources:
- LinkedIn guest search: robots.txt disallows the path, ToS prohibits scraping, and the IP is shared. Keep its volume minimal (other LinkedIn guest traffic shares the IP) or drop it.
- Wellfound: worked for 2 requests, but ToS prohibits scraping and full search needs login.
- Instahyre: open internal JSON, India only, ToS restricts automated use.
- Cutshort: HTML job links only.

**Excluded:**
- Indeed: 403 Cloudflare on both the page and RSS; ToS prohibits scraping.
- Naukri: 406, reCAPTCHA required; ToS prohibits automated access.
- iimjobs / hirist: client-rendered shells, and Info Edge ToS prohibits scraping.
- Remotive: the free feed has only 12 jobs with a 24 h delay. Its legal notice also forbids showing jobs to collect signups, which conflicts with JobLens's resume/signup flow.

### Surprises
- The Common Crawl index server returned 504 on data pages, but the bulk `cluster.idx` + Range path was fast and reliable.
- Lever is almost absent from Common Crawl (524 captures). Seed Lever from the free directory or by probing company domains.
- Workable: 11 of 15 seeded boards were either live-but-empty or gone. Workable seeds need a cheap liveness filter before scheduling.
- Wellfound and Cutshort served full HTML to a plain client with no challenge. Reachable doesn't mean permitted.
- Remotive's free API has shrunk to 12 jobs.

### Recommendation for the real build
- **P2 ingestion:** fan out across the ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable, Workday) plus the 5 keyless aggregator APIs.
  - Build the seed table from CC `cluster.idx` + the free directory and refresh it weekly.
  - Store `source`, `source_url` and an attribution string for every job.
- **Politeness:** use a per-host token bucket (≤1 rps; Workday ≤0.5 rps per tenant). Send ETag/If-Modified-Since where supported. Mark a board dead after N empty fetches.
- **Descriptions:** SmartRecruiters and Workday need a detail call per job. Fetch these lazily, only for jobs that pass the coarse ranker.
