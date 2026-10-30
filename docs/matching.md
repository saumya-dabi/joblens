# Matching: stages 1 and 2 (P4)

Code: `joblens/match/`. Decision record: DR-005 (spike S2). Stage 3 (the LLM rerank) lives in
`joblens/match/jdfit/` and consumes the output of `feed.rank()`.

## Contract

```python
from joblens.match.feed import rank, profile_query_text, RankedJob

rank(conn, profile, prefs, *, limit=50, user_id=None, now=None) -> list[RankedJob]  # best first (diversified)
profile_query_text(profile, prefs) -> str                                          # body query text
```

`RankedJob`: `job_id`, `score` (0-100), `components` (dict of 0..1 values), `evidence` (matched skills, matched
title tokens, title similarity, required years, location reason, age, annual salary, and for collapsed postings
`also_ids` / `also_locations`), `title`, `company_name`, `location`, `posted_at`, `url`, `retrieval` (`bm25_rank`,
`dense_rank`, `local_rank`, `rrf`, `dense`).
`feed.rank_all(...)` returns every scored candidate and also accepts `options=FeedOptions(...)`, an injected
`embedder`/`index` (tests), a `timing` dict and `diversity=False` (plain score order).

API: `GET /api/feed/{profile_id}?limit=&offset=&min_fit=&max_age_days=&remote=&seniority=&source=` (jl_sid cookie
session must own the profile; 401/404 otherwise). It returns `{items, total, offset, limit, cached, timing_ms}`. The
full scored list is cached for 2 minutes per (profile, filters), so paging doesn't re-rank.

## Embeddings (`embed.py`, `vectors.py`)

- Model `BAAI/bge-small-en-v1.5` (384-d, int8 ONNX) through fastembed, loaded from `models/` with
  `local_files_only`. The query embedder (2 threads) loads lazily in the web process (~0.6 s, once).
- Two vectors per job. **Title:** the normalized title (lowercased, gender markers such as "(m/w/d)" removed);
  each unique title is embedded once and jobs map to its row (143,944 visible jobs share 96,542 titles).
  **Body:** `"<title>. "` plus about 500 chars of description, starting at the role section ("About the role",
  "Responsibilities", "We're looking for", ...) when the text before it doesn't name the job title, otherwise after
  leading "About us / About <company> / At <company>, we" paragraphs. Descriptions under 40 usable chars get no
  body vector.
- Storage: `data/vectors/` (`JOBLENS_VECTORS_DIR` overrides). float16 `.npy` segments plus id arrays and
  `manifest.json` (written atomically). Each embed run appends segments; titles and bodies are embedded freshest
  first, bodies in segments of 2,000 jobs, so a running backfill becomes searchable segment by segment. Nothing is
  deleted: closed or hidden jobs are filtered at query time. `joblens embed --rebuild` compacts to one segment
  per kind and drops jobs that are no longer visible. A changed title is detected by crc32 and re-mapped (last
  mapping wins). Body text changes are not re-embedded until a rebuild drops the job.
- The job bookkeeping lives in the vector files (no `job_vectors` table, no migration): `joblens embed` opens the
  database read-only and never writes to it. An flock on `data/vectors/.lock` keeps two embed runs apart.
- Readers mmap the segments and convert 16k-row chunks to float32 for the dot products. The index is a
  per-process singleton reloaded when `manifest.json` changes (mtime + size).
- Commands: `joblens embed` (titles, then bodies), `--titles-only`, `--bodies`, `--limit N`, `--rebuild`,
  `--threads 3`, `--batch-size 16`. Template units: `deploy/systemd/joblens-embed.{service,timer}` (every 2 h at
  :50, 40 min after the feeds ingest; Nice=10, idle I/O, MemoryMax=2G, bash-wrapped ExecStart for SELinux). They
  are installed and enabled (run 4). To reinstall them:
  `sudo cp deploy/systemd/joblens-embed.* /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl
  enable --now joblens-embed.timer`.
- Measured on the live index: titles at about 121/s (96,542 unique titles in 795 s, 3 threads, nice 10). The body
  rate is logged per segment in `logs/embed-bodies.log`.

## Stage 1: retrieval (`retrieve.py`)

1. **Hard filters**, applied as a numpy mask over an in-process snapshot of the filterable columns of every
   visible job (`JobMeta`). Loading it takes ~1.5 s, because jobs rows overflow pages and the full scan has to
   read them. After that the mask costs about 5 ms, and the snapshot refreshes in a background thread every 5
   minutes. Rules (`violations()` is the row-wise reference; tests check that the mask agrees with it):
   - visible: open, and fresh within 45 days (or within `max_age_days`);
   - owner: public jobs, plus the user's own private jobs;
   - geography: allowed = `prefs.countries` + `prefs.work_authorization`. When that list is non-empty, a job passes
     if its country is allowed. It also passes if `prefs.remote_ok` is set and the job is remote with no country,
     unless a region word in its location ("Remote - Europe", "LATAM", "EMEA", "USA", ...) leaves out every
     allowed country. A remote job that has a country counts as restricted to that country. `remote_ok` only
     widens the filter. With no countries there is no geographic filter;
   - job type in `prefs.job_types` (unknown passes); seniority within one band of a preferred band (unknown
     passes);
   - internships: seniority `intern` or employment_type `internship` is excluded unless the prefs include the
     `intern` level (or the API `seniority` override does) or the `internship` job type. Without this rule a
     junior user saw intern jobs (intern is the band next to junior), which `evals/match/constraints.py` counts
     as a violation;
   - salary floor: only enforced when the job states a salary in the same currency with a known period, using the
     annualised top of the range;
   - dealbreakers: case-insensitive substrings of the title or company name (snapshot mask); the row-wise
     re-check of the final candidates also drops a whole-word, case-insensitive hit in the description (the
     eval's definition), which the snapshot can't see;
   - API extras: `remote` (remote only), `seniority` (overrides the preference), `source` (job seen on that
     source).
2. **BM25** (FTS5, `bm25(jobs_fts, 8, 0.5, 0, 1)` weighting title, company, location, description): each target
   title becomes a `title : NEAR(...)` group with seniority words dropped. Skills count only in jobs that mention
   a target title's words: `T1 OR T2 OR ((T1any OR T2any) AND (skill1 OR ...))`. Every token is double-quoted. The
   search over-fetches `2k / allowed_fraction` rows, filters them by the mask, and widens once if fewer than k=300
   survive.
3. **Dense**: the title similarity is the max over the target titles (each normalized like job titles) against the
   unique-title matrix. Body similarity uses `profile_query_text()` against the body matrix. Dense = 0.7·title +
   0.3·body, or the title alone while a job has no body vector, so partial body coverage works. The mask is
   applied **before** the top-300 `argpartition`, so restrictive filters can't empty the result. Query vectors are
   cached per sha256 of the text (LRU of 512).
   **Local channel**: the same dense scores, top 100 among the allowed non-remote jobs whose normalized city
   (`score.norm_city`, kept in the snapshot) is one of the user's cities (`prefs.locations`, else the resume's
   locations). In a large country a nearby job with a differently worded title ("Technical Support Engineer" for
   an "Application Support Engineer") otherwise sits at dense rank ~4,000 of 69,000 and never reaches Stage 2.
4. **Fusion**: reciprocal rank fusion, `rrf = Σ 1/(60 + rank)` over the BM25, dense and local lists. Every fused
   candidate (typically 350-650) goes to Stage 2. Their current rows are re-read from SQL (`closed_at IS NULL`)
   and re-checked with `violations()`, so a stale snapshot can't leak a closed or non-matching job.

## Stage 2: score (`score.py`)

The score is 100 × the weighted sum of these components, each 0..1. An unknown value is neutral (0.5).

| component | weight | definition |
|---|---:|---|
| title | 0.30 | per target title: 0.65 × rescaled dense cosine with that title ((sim − 0.62) / 0.30, clipped) + 0.35 × token overlap with it, times the title's weight; the best target wins. Weights: resume titles (most recent first) 1.0, 0.9, 0.85, 0.8; titles typed in `prefs.target_titles` all 1.0. Overlap alone when there's no vector |
| skills | 0.25 | profile skills found in the title or description (word-boundary regex with a small alias table; 1-2 letter skills such as "R" and "Go" match case-sensitively) ÷ min(8, number of skills) |
| seniority | 0.15 | 0.6 × band distance score (0 → 1, 1 → 0.6, 2 → 0.25, more → 0) + 0.4 × years fit (smallest "N+ years ... experience" in the text against `total_years`) |
| location | 0.15 | preferred city 1.0 (city aliases such as "New York City" = "New York"; also a city named inside a multi-city location string); remote and allowed 0.9 (0.5 if `remote_ok` is false); same state/province as one the user named 0.75; same allowed country 0.5 when the user named cities or states, 0.8 when only countries are known; elsewhere 0.2 |
| freshness | 0.07 | 0.5^(age_days / 21), using posted_at or first_seen_at |
| salary | 0.04 | annualised top ≥ floor in the same currency → 1, linear penalty below; stated but no floor → 0.6; unknown or other currency → 0.5 |
| competition | 0.04 | 1 / (1 + applicants / 50) when the applicant count is known (no source provides it yet) |

The user's places come from `score.place_prefs()`: "Waukesha, WI, USA" gives the city waukesha and the state
wisconsin; "Massachusetts, USA" gives a state only; country words and "Remote" are dropped. State/province codes
are resolved for the US, Canada and Australia; jobs carry the full region name in `jobs.region`.

Title words (`score.title_words`, used by the BM25 query and the token overlap) drop seniority and stop words, but
keep a trailing "Associate" or "Lead" of the main title part, where it names the role: "Sales Associate, Jewelry"
→ sales, associate, jewelry; "Associate Product Manager" → product, manager.

Weights were changed on 2026-10-29 from title .30 / skills .25 / seniority .15 / location .10 / freshness .10
(half-life 14 d) / salary .05 / competition .05, after the known-item diagnosis (`evals/match/DIAGNOSIS.md`): a
same-city job beat a job 3,000 km away by only 3 points, and a 2-week-old posting lost 5.

## Diversity (`feed.diversify`)

After sorting by score:

1. **Collapse.** Results with the same company (case-insensitive, legal suffixes such as Inc/LLC/GmbH dropped) and
   the same title, after removing "(...)" groups and the job's own location words ("Financial Controller -
   Waukesha, WI"), are one posting advertised in several places. The best-scoring one stays; the others are listed
   in its `evidence.also_ids` and `evidence.also_locations`.
2. **Cap.** At most 2 results of one company in any 10 consecutive results. A result that would break the cap moves
   down to the first position where it fits; nothing is dropped, so the list is score-descending except for these
   moves.

The known-item harness counts a target found in `also_ids` as a hit (it is the same posting).

The cosine range comes from bge-small title pairs. Unrelated titles score about 0.56-0.60 (backend engineer vs
registered nurse 0.56). Related titles score 0.73-0.93 (backend engineer vs software engineer 0.74, vs senior
backend engineer 0.92).

## Latency

`evals/match/latency.py` runs 10 fictional personas × 5 runs against the live database and writes
`evals/match/LATENCY.md`. The first call in a process costs about 2-3 s (metadata snapshot plus query model load).
After that the latency is dominated by BM25 (FTS5 has to score every match of the query), Stage 2 scoring over the
full descriptions, and the candidate row fetch.

## Known limits

- The diversity rule collapses only identical titles: "Registered Nurse (RN) - Urgent Care" and "Urgent Care -
  Registered Nurse (RN)" from one company stay two entries (the per-company cap still applies).
- Location tiers know US/CA/AU state codes only; a resume saying "Bengaluru" doesn't match a job in "Karnataka"
  without a city (it scores as same country).
- A job whose title belongs to a different family than every resume title (e.g. "Business Recruiter" for a
  "Talent Acquisition Specialist") is found only through BM25 skills or the body vector; with partial body
  coverage it can be missed entirely (2 known-item misses).
- The porter stemmer folds "accountant" into "account", so BM25 for accountants also matches "account
  executive". The dense title similarity and the title component push those back down.
- Body vectors are English-only in practice. Non-English titles still match through the title vector and BM25.
