# JobLens scorecard (P9)

Generated 2026-10-30T13:33:24Z by `scripts/scorecard.py` against https://getjoblens.vercel.app, git HEAD `fae2582 (+uncommitted changes)`.
**7/13 rows pass.** Targets are fixed by docs/PLAN.md P9; `evals/scorecard.json` has the raw measurements.

| # | Metric | Target | Value | Pass | Measured at |
|---|---|---|---|---|---|
| S1 | `make check` | green; test count never below the previous run's | exit 0; 932 passed, prev 830 | PASS | 2026-10-30T13:32:52Z |
| S2 | Known-item match eval, HELD-OUT split | R@10 >= 0.90, MRR >= 0.70, 0 constraint violations | R@10 0.8571, MRR 0.6859, violations 0, neg leaks 0 (held n=35, stale 0) | **FAIL** | 2026-10-30T11:55:06Z |
| S3 | JD Fit eval (`--fresh`) | >= 9/10 band accuracy, 0 credit without evidence, fallbacks 0 | band 10/10, credit w/o evidence 0, fallbacks 0 | PASS | 2026-10-30T11:58:28Z |
| S4 | Dedupe production spot-check (fresh 50-job sample) | <= 1 false merge in 50 | 1 false merges in 50 (48 judged) | PASS | 2026-10-30T11:58:34Z |
| S5 | Feed latency via the public URL | p95 < 1.0 s; first feed after resume upload < 10 s | p95 0.234 s (n=20), first feed 1.35 s | PASS | 2026-10-30T11:58:38Z |
| S6 | Lighthouse on the public URL (mobile, landing and feed) | Perf >= 90, A11y >= 95, Best Practices >= 95, SEO >= 95 | landing: P 86! A11y 100 BP 100 SEO 100; feed: P 99 A11y 100 BP 100 SEO 58! | **FAIL** | 2026-10-30T12:16:05Z |
| S7 | Browser QA (desktop + mobile, guest flow upload/feed/detail/save/track) | 0 console errors, 0 open high/medium findings in `evals/QA.md` | desktop: flow ok, 0 console errors; mobile: flow ok, 0 console errors; QA.md 1 open high/medium of 17 | **FAIL** | 2026-10-30T13:33:17Z |
| S8 | Security review (`pip-audit`, `bandit -ll`, `evals/SECURITY.md`) | 0 open high/medium findings in `evals/SECURITY.md` | SECURITY.md 0 open high/medium of 72; bandit -ll 56 issues (B608; unlisted: none); pip-audit 0 vulns, 0 fixable (unlisted: none) | PASS | 2026-10-30T13:33:23Z |
| S9 | Uptime from `joblens-uptime` logs, trailing 24 h | >= 99.5% | 99.24% (130/131 ok, 0 missed slots) (log covers 10.9 h of 24) | **FAIL** | 2026-10-30T11:59:25Z |
| S10 | Ingest health | every live source fetched in its last scheduled run; failed targets < 5% | 12 live sources, failed targets 321/15899 = 2.02% | PASS | 2026-10-30T11:59:29Z |
| S11 | Alert-parser hold-out accuracy (new hand-labelled holdouts) | >= 90% of fields | 85.1% fields (131/154) over 10 holdouts | **FAIL** | 2026-10-30T13:33:24Z |
| S12 | Launch readiness | OG/Twitter meta + 1200x630 image, demo with no upload, privacy, terms, favicon, 404, robots.txt, sitemap.xml | 10/10 ok | PASS | 2026-10-30T11:59:32Z |
| S13 | OAuth | every provider whose keys exist completes a real sign-in end to end | google: 0 identities, handshake ok; github: 0 identities, handshake ok; disabled: linkedin | **FAIL** | 2026-10-30T11:59:34Z |

## Details and commands

- **S1** `make lint && make test (= make check)`: lint: .venv/bin/python -m ruff format --check . / 214 files already formatted / make[1]: Leaving directory '/home/opc/projects/joblens' \|\| pytest:     from starlette.testclient import TestClient as TestClient  # noqa / -- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html / 932 passed, 1 warning in 34.53s / make[1]: Leaving directory '/home/opc/projects/joblens'
- **S2** `.venv/bin/python evals/match/eval.py --split held --no-readme --out .cache/scorecard/match_held.json`: held-out pairs 35, stale 0, ranker errors 0; results in .cache/scorecard/match_held.json
- **S3** `.venv/bin/python -m evals.jdfit.eval --fresh`: run 2026-10-30 11:58 UTC, strict band 9/10, models ['gemini:gemini-3-flash-preview', 'gemini:gemini-flash-lite-latest', 'omniroute:auto/best-free']; fresh results in .cache/scorecard/jdfit_results.json (evals/jdfit files restored)
- **S4** `scorecard_measure.measure_s4 (live DB read-only; deterministic false-merge rule)`: seed 20261030; false merges: job 18703: different regions (bavaria vs hesse). Automated rule over stored badge snapshots, not a human label (see SCORECARD.md S4).
- **S5** `POST https://getjoblens.vercel.app/start (fictional resume) -> poll GET /p/{id}/feed -> 20x GET /p/{id}/feed -> DELETE /api/me`: profile 6; full feed page GETs at offsets 0-80, timings (s) [0.0503, 0.2446, 0.2323, 0.2278, 0.234, 0.2009, 0.1941, 0.1921, 0.1968, 0.2107, 0.0672, 0.0597, 0.1958, 0.2006, 0.0631, 0.2014, 0.0738, 0.0866, 0.0515, 0.0496]
- **S6** `npx -y lighthouse {url} --form-factor=mobile (landing; feed with a fresh guest cookie)`: one mobile run per page; feed: failing audits ['is-crawlable', 'robots-txt']
- **S7** `scripts/scorecard_cdp.py walkthrough (1440x900, 375x812) + parse evals/QA.md`: steps desktop ['landing', 'upload', 'feed', 'job_detail', 'save', 'tracker'], mobile ['landing', 'upload', 'feed', 'job_detail', 'save', 'tracker']; console errors: none; QA open high/medium: ['QA-05']
- **S8** `.venv/bin/pip-audit -f json; .venv/bin/bandit -ll -r joblens -f json; parse evals/SECURITY.md`: bandit -ll by test id {'B608': 56}; pip-audit audited 82 packages, vulns []
- **S9** `parse logs/uptime.jsonl (public.ok, trailing 24 h)`: window 2026-10-30T01:05:25+00:00 .. 2026-10-30T11:59:14+00:00 (10.9 h covered); failed checks at ['2026-10-30T11:48:54+00:00']
- **S10** `joblens sources --json; journalctl -u joblens-ingest@{feeds,ats,workday} -o json`: failed/total targets per source: himalayas 0/1, themuse 0/1, arbeitnow 0/1, jobicy 0/1, remoteok 0/1, greenhouse 3/4407, lever 0/342, ashby 1/2599, workable 76/4266, recruitee 1/984, smartrecruiters 0/34, workday 240/3262; live but unscheduled (on-demand, not judged): linkedin_guest; runs: feeds 2026-10-30T10:10 (success), ats 2026-10-30T07:22 (success), workday 2026-10-30T03:40 (success)
- **S11** `parse_alert_email over tests/fixtures/alerts/holdout_p9_*.eml vs .json`: holdout_p9_cutshort_at_company_b64.eml 15/17, holdout_p9_foundit_tracked_qp.eml 0/17, holdout_p9_glassdoor_single_qp.eml 9/9, holdout_p9_hirist_multipart_qp.eml 17/17, holdout_p9_indeed_outlook_fwd.eml 17/17, holdout_p9_instahyre_labels_8bit.eml 17/17, holdout_p9_linkedin_newtemplate_b64.eml 25/25, holdout_p9_naukri_nonalert_profileviews.eml 1/1, holdout_p9_naukri_plaintext_qp.eml 13/17, holdout_p9_wellfound_tagline_qp.eml 17/17
- **S12** `HTTP checks against https://getjoblens.vercel.app`: og_meta: ok; demo_link: ok; og_image_1200x630_png: ok; privacy: ok; terms: ok; favicon: ok; not_found_page: ok; robots_sitemap_line: ok; sitemap_xml: ok; demo_feed: ok
- **S13** `GET https://getjoblens.vercel.app/api/auth/providers; identities table (live DB, read-only); GET https://getjoblens.vercel.app/auth/login/{p}`: google: enabled=True identities=0 handshake={'status': 302, 'location_host': 'accounts.google.com', 'provider_status': 200, 'provider_final': 'accounts.google.com/v3/signin/identifier', 'ok': True}; github: enabled=True identities=0 handshake={'status': 302, 'location_host': 'github.com', 'provider_status': 200, 'provider_final': 'github.com/login', 'ok': True}; linkedin: enabled=False identities=0 handshake=None

## How rows are judged

Each row is measured in a child process with a timeout; a timeout or error is a FAIL with the error in the details. Judges are pure functions (`judge_sN` in `scripts/scorecard.py`); `tests/test_scorecard.py` checks that each one fails on a known-bad input. Notes on definitions:

- S1: `make check` exit 0, lint and format clean, 0 failed/errored tests, passed count >= the previous scorecard's S1 count (baseline 612).
- S2: held-out half (odd pids) of evals/match; violations = hard-constraint violations in the top 20 plus hard-negative leaks. Stale pairs are excluded by the eval itself and reported.
- S3: band accuracy accepts any label in a JD's band list (the eval's `band_ok`). The eval's own results.json/REPORT.md are restored afterwards; the fresh copy is kept in .cache/scorecard/.
- S4: automated, deterministic rule (no human labels): a fresh, date-seeded sample of 25 cross-source + 25 same-source merged public jobs (excluding the frozen evals/dedupe sample). A job is a false merge when two of its badges' stored snapshots differ in: requisition id (unless the same listing: same source, same text head and length), country, region (same country), city (same country, neither remote), non-Latin title words, or seniority/level words in the title. Jobs with < 2 snapshots are not judgeable; >= 40 must be.
- S5: wall-clock time of GET /p/{id}/feed (full HTML page) through the public URL; p95 is nearest-rank over 20 warm requests (offsets 0-80, as when scrolling); first feed = upload start until the feed page has a job card. The guest is deleted.
- S7: console errors = console.error, uncaught exceptions and Log errors (incl. failed network loads).
- S8: bandit -ll medium/high issues and pip-audit vulnerabilities with a fix version must each be 0 or named (test id / vuln id) in a Fixed or Accepted row of SECURITY.md.
- S9: ok = `public.ok` of each joblens-uptime check; a gap > 15 min between checks (or since the last one) adds its missed 5-minute slots as failures. If the log covers < 24 h, the value says so.
- S10: live sources = `joblens sources --json` live and in a scheduled ingest group (feeds/ats/workday); last run = the group unit's last completed invocation in the journal; fetched = its summary line has ok_targets > 0, not blocked, no error; stale = started more than 2 timer periods ago; failed targets = sum(error_targets)/sum(targets) over those runs.
- S11: fields = per expected job: external_id, title, company, location, url, salary, posted_text, posted_at, plus the platform per email; jobs matched by external_id; missing and extra jobs count as wrong.
- S13: an enabled provider passes with >= 1 row in `identities` (a real completed sign-in) and a working login redirect (302 to the provider, provider sign-in page 200). No provider enabled = fail.
