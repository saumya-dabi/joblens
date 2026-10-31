# JobLens scorecard (P9)

Generated 2026-10-31T16:08:01Z by `scripts/scorecard.py` against https://getjoblens.vercel.app, git HEAD `f8ccb8e (+uncommitted changes)`.
**11/13 rows pass.** Targets are fixed by docs/PLAN.md P9; `evals/scorecard.json` has the raw measurements.

| # | Metric | Target | Value | Pass | Measured at |
|---|---|---|---|---|---|
| S1 | `make check` | green; test count never below the previous run's | exit 2; 1093 passed, lint/format FAILED, prev 1092 | **FAIL** | 2026-10-31T16:02:07Z |
| S2 | Known-item match eval, HELD-OUT split | R@10 >= 0.90, MRR >= 0.70, 0 constraint violations | R@10 0.9118, MRR 0.7638, violations 0, neg leaks 0 (held n=34, stale 1) | PASS | 2026-10-31T16:03:46Z |
| S3 | JD Fit eval (`--fresh`) | >= 9/10 band accuracy, 0 credit without evidence, fallbacks 0 | band 10/10, credit w/o evidence 0, fallbacks 0 | PASS | 2026-10-31T16:06:30Z |
| S4 | Dedupe production spot-check (fresh 50-job sample) | <= 1 false merge in 50 | 1 false merges in 50 (50 judged) | PASS | 2026-10-31T16:06:34Z |
| S5 | Feed latency via the public URL | p95 < 1.0 s; first feed after resume upload < 10 s | p95 0.310 s (n=20), first feed 1.97 s | PASS | 2026-10-31T16:06:39Z |
| S6 | Lighthouse on the public URL (mobile: landing, public sample feed, private feed) | Perf >= 90, A11y >= 95, Best Practices >= 95, SEO >= 95 (private feed SEO: noindex-only waiver, DR-017) | landing: P 93 A11y 100 BP 100 SEO 100; sample_feed: P 100 A11y 100 BP 100 SEO 100; feed: P 99 A11y 100 BP 100 SEO 66 (noindex by design, waived) | PASS | 2026-10-31T16:07:24Z |
| S7 | Browser QA (desktop + mobile, guest flow upload/feed/detail/save/track) | 0 console errors, 0 open high/medium findings in `evals/QA.md` | desktop: flow ok, 0 console errors; mobile: flow ok, 0 console errors; QA.md 0 open high/medium of 33 | PASS | 2026-10-31T16:07:44Z |
| S8 | Security review (`pip-audit`, `bandit -ll`, `evals/SECURITY.md`) | 0 open high/medium findings in `evals/SECURITY.md` | SECURITY.md 0 open high/medium of 72; bandit -ll 58 issues (B608; unlisted: none); pip-audit 0 vulns, 0 fixable (unlisted: none) | PASS | 2026-10-31T16:07:49Z |
| S9 | Uptime from `joblens-uptime` logs, trailing 24 h | >= 99.5% | 100.00% (285/285 ok, 0 missed slots) | PASS | 2026-10-31T16:07:49Z |
| S10 | Ingest health | every live source fetched in its last scheduled run; failed targets < 5% | 12 live sources, failed targets 201/15767 = 1.27% | PASS | 2026-10-31T16:07:53Z |
| S11 | Alert-parser hold-out accuracy (new hand-labelled holdouts) | >= 90% of fields | 100.0% fields (154/154) over 10 holdouts | PASS | 2026-10-31T16:07:54Z |
| S12 | Launch readiness | OG/Twitter meta + 1200x630 image, demo with no upload, privacy, terms, favicon, 404, robots.txt, sitemap.xml | 10/10 ok | PASS | 2026-10-31T16:07:59Z |
| S13 | OAuth | every provider whose keys exist completes a real sign-in end to end | google: 0 identities, handshake ok; github: 0 identities, handshake ok; disabled: linkedin | **FAIL** | 2026-10-31T16:08:01Z |

## Details and commands

- **S1** `make lint && make test (= make check)`: lint: 6 files would be reformatted, 250 files already formatted / make[1]: Leaving directory '/home/opc/projects/joblens' / make[1]: *** [Makefile:16: lint] Error 1 \|\| pytest:     from starlette.testclient import TestClient as TestClient  # noqa / -- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html / 1093 passed, 1 warning in 44.99s / make[1]: Leaving directory '/home/opc/projects/joblens'
- **S2** `.venv/bin/python evals/match/eval.py --split held --no-readme --out .cache/scorecard/match_held.json`: held-out pairs 35, stale 1, ranker errors 0; results in .cache/scorecard/match_held.json
- **S3** `.venv/bin/python -m evals.jdfit.eval --fresh`: run 2026-10-31 16:06 UTC, strict band 9/10, models ['gemini:gemini-3-flash-preview', 'gemini:gemini-flash-lite-latest']; fresh results in .cache/scorecard/jdfit_results.json (evals/jdfit files restored)
- **S4** `scorecard_measure.measure_s4 (live DB read-only; deterministic false-merge rule)`: seed 20261031; false merges: job 152376: different countries (CN vs CA). Automated rule over stored badge snapshots, not a human label (see SCORECARD.md S4).
- **S5** `POST https://getjoblens.vercel.app/start (fictional resume) -> poll GET /p/{id}/feed -> 20x GET /p/{id}/feed?offset=0..80 -> DELETE /api/me`: profile 52; full feed page GETs at offsets 0-80, timings (s) [0.0679, 0.3297, 0.2236, 0.2489, 0.3097, 0.0607, 0.2931, 0.0641, 0.2175, 0.0664, 0.0397, 0.0575, 0.2261, 0.0862, 0.0728, 0.2055, 0.0611, 0.0463, 0.0671, 0.2911]
- **S6** `npx -y lighthouse {url} --form-factor=mobile (landing; /jobs/sample; feed with a fresh guest cookie)`: one mobile run per page; feed: failing audits ['is-crawlable']
- **S7** `scripts/scorecard_cdp.py walkthrough (1440x900, 375x812) + parse evals/QA.md`: steps desktop ['landing', 'upload', 'feed', 'job_detail', 'save', 'tracker'], mobile ['landing', 'upload', 'feed', 'job_detail', 'save', 'tracker']; console errors: none
- **S8** `.venv/bin/pip-audit -f json; .venv/bin/bandit -ll -r joblens -f json; parse evals/SECURITY.md`: bandit -ll by test id {'B608': 58}; pip-audit audited 83 packages, vulns []
- **S9** `parse logs/uptime.jsonl (public.ok, trailing 24 h)`: window 2026-10-30T16:11:44+00:00 .. 2026-10-31T16:04:04+00:00 (23.93 h covered); failed checks at []
- **S10** `joblens sources --json; journalctl -u joblens-ingest@{feeds,ats,workday} -o json`: failed/total targets per source: himalayas 0/1, themuse 0/1, arbeitnow 0/1, jobicy 0/1, remoteok 0/1, greenhouse 3/4401, lever 0/342, ashby 1/2593, workable 0/4190, recruitee 1/984, smartrecruiters 0/34, workday 196/3218; live but unscheduled (on-demand, not judged): linkedin_guest; runs: feeds 2026-10-31T14:14 (success), ats 2026-10-31T13:20 (success), workday 2026-10-31T10:20 (success)
- **S11** `parse_alert_email over tests/fixtures/alerts/holdout_p9_*.eml vs .json`: holdout_p9_cutshort_at_company_b64.eml 17/17, holdout_p9_foundit_tracked_qp.eml 17/17, holdout_p9_glassdoor_single_qp.eml 9/9, holdout_p9_hirist_multipart_qp.eml 17/17, holdout_p9_indeed_outlook_fwd.eml 17/17, holdout_p9_instahyre_labels_8bit.eml 17/17, holdout_p9_linkedin_newtemplate_b64.eml 25/25, holdout_p9_naukri_nonalert_profileviews.eml 1/1, holdout_p9_naukri_plaintext_qp.eml 17/17, holdout_p9_wellfound_tagline_qp.eml 17/17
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
