# Known-item match eval (P4)

Does the feed find the job a resume was written for? Each pair is a **real visible job** from the live index
plus a **synthetic, clearly fictional resume** written for a candidate who would be a strong fit for it. The
target job must rank in the top 10 (PLAN P4 acceptance: Recall@10 >= 0.85, MRR >= 0.6, zero hard-constraint
violations in the top 20).

## Files
| file | what |
|---|---|
| `known_items.jsonl` | one pair per line: `pid`, `industry`, target `job_id`/`fingerprint`/`canonical_url`/`sources` (the (source, external id) pairs at build time), title, company, country, workplace, seniority, the persona's `prefs` (Preferences JSON), `resume` path, `hard_negatives`, `persona_name`, build-time `parsed` summary and `leak_max_overlap_words` |
| `resumes/NNN_<industry>.txt` | the resume text fed to the real rules parser (`joblens.profile.rules.parse_text`); `.json` next to it is the raw LLM answer it was rendered from |
| `build_known_items.py` | `select`, `resumes`, `negatives`, `check` (see its docstring) |
| `constraints.py` | the hard-constraint definition shared by the harness, the builder, the stub and the tests |
| `eval.py` | the harness (`--split dev|held` runs one half; every run reports both halves in `summary.by_split`) |
| `diagnose.py` | per-miss diagnosis (parsed profile, prefs, target, hard filters, uncapped BM25/dense ranks, Stage 2 components vs the top 10); DEV half by default |
| `DIAGNOSIS.md` | the DEV-miss diagnosis, root causes and fixes of 2026-10-29 |
| `stub_ranker.py` | a lexical baseline with the feed's contract (FTS5 BM25 over title + description, then the hard filters) for smoke-testing the harness |
| `results.json` / `results_stub.json` | the last feed / stub run, per pair (rank, latency, violations, top 5) |

## Run
```
unset JOBLENS_DB_PATH
.venv/bin/python evals/match/eval.py                     # joblens.match.feed.rank, all pairs
.venv/bin/python evals/match/eval.py --ranker stub --out evals/match/results_stub.json
.venv/bin/python evals/match/eval.py --limit 10 --no-readme   # quick look, nothing appended
```
The live DB is opened read-only. `JOBLENS_LLM_ENABLED=0` is set unless `--llm`, so the profile is what a user
gets from the rules parser alone. A ranker exception is a reported miss (`errors`), not a crash. If
`joblens.match.feed` can't be imported the harness exits with a message pointing at `--ranker stub`.

## Definitions
- **Profile**: the real rules parser on the resume text. **Preferences**: the persona's stated preferences from
  `known_items.jsonl` (countries, remote_ok, a two-level seniority band, job types, optional dealbreakers).
- **Hit**: the target job ranks <= 10. The target set is the job id plus any job that is the same posting: same
  fingerprint, same canonical_url, or now holding one of the recorded (source, external id) pairs (merged or
  re-ingested). Only visible members count (`moved` when only an alias is visible). A result whose
  `evidence["also_ids"]` contains a target also counts (`hit_via_also_ids`): the feed collapses the same company's
  same-title postings in several cities into one entry. A hard negative inside `also_ids` counts as a leak.
- **DEV / HELD-OUT**: even pair numbers are DEV (used for diagnosis and tuning), odd ones HELD-OUT (the honest
  number; not inspected while tuning).
- **Stale**: nothing in the target set is visible any more (closed, or older than 45 days). Stale pairs are
  excluded from Recall and MRR and reported as a count; 70 pairs were built so >= 60 stay live for weeks.
- **MRR**: mean of 1/rank of the first hit within the `--depth` results requested (default 50), 0 if absent.
- **Hard negatives** (`hard_negatives`): jobs that look like the target (title overlap >= 0.5, BM25 neighbours)
  but break exactly one hard constraint of that persona: `wrong_country` (onsite/hybrid elsewhere while
  remote_ok is false), `internship` (intern-level for a senior+ persona), `dealbreaker` (a similar job at a
  company the persona listed as a dealbreaker). Any of them in the top 20 is a leak.
- **Hard-constraint violations** (`constraints.py`, every top-20 result): `not_visible` (closed, private, or
  > 45 days), `country` (onsite/hybrid outside countries + work_authorization; remote elsewhere when remote_ok
  is false), `job_type` (known employment type outside job_types), `seniority` (more than one level from every
  preferred level, or intern-level when not wanted), `dealbreaker` (whole-word, case-insensitive, in title,
  company or description), `salary` (stated max below the floor in the same currency, annualised). Unknown
  values never violate. Soft warnings, reported but not counted: `remote_other_country` (remote job pinned to
  another country while remote_ok is true) and `country_unknown`.

## How the set was built (2026-10-29)
- `select`: visible public jobs posted 1-20 days ago, description >= 1,200 chars and English, listed only by ATS
  sources (greenhouse, ashby, lever, workable, smartrecruiters, workday, recruitee), not staffing reposters, a
  known country or remote, not internships. Title regexes assign 16 job families; a per-family plan of country
  slots and a seniority cycle picks one job per slot (seeded), one per company. Seven picks were dropped on
  manual review (off-family titles; `REVIEW_EXCLUDE`), and p063's city was corrected (ingest put the department
  in `city`).
- `resumes`: one free-pool LLM call per pair (`joblens.llm.LLMClient`, no DB cache, temperature 0.7) with a
  strict prompt: generic title of the same family and level, 6-10 requirements paraphrased (no run of more than
  6 posting words), no company/product names, invented employers and schools, dated roles adding up to the
  seniority's years, 170-300 words. Names are a fixed list of 70 invented names from many cultures (none occurs
  in the index text). The text is rendered by a fixed template under the header
  `FICTIONAL PERSONA — synthetic test data`, so the parser always sees EXPERIENCE/SKILLS/EDUCATION sections.
- `negatives`: BM25 title neighbours filtered by `constraints.check_job` so each negative breaks only its one
  constraint. Dealbreaker companies are mentioned by fewer than 50 other companies' jobs (no common words) and
  never in the target's text.
- `check`: header, 150-350 words, longest verbatim word run shared with the job description, company name in the
  resume, a decorated posting title (team/location/codes) copied into one line, parser output (title + >= 3
  skills), and the target passing its own persona's constraints.

**Set (check output, 2026-10-29):** 70 pairs, 16 industries (4-6 each), 13 countries (US 20, GB 15, DE 8, CA 5,
IN 4, AU 4, SG 2, NL 2, FR 2, remote 8 incl. SE/PH/CO/SG/IN/US), seniority mid 29 / senior 21 / junior 11 /
lead 9, workplace onsite 50 / hybrid 12 / remote 8. 43 personas carry 85 hard negatives (56 wrong_country, 9
internship, 20 dealbreaker). Leakage: longest verbatim run shared with the target description is 6 words (mean
3.9; the limit is 12), no company names, no decorated titles; 0 problems.

## Known limits
- One resume per job; a ranker can still be right to put a near-identical posting from another company above
  the target (same title, same city). Recall@10 is the target metric, so such ties count as misses.
- Resumes are LLM-written, so they read cleaner than real CVs; the parser sees well-formed sections.
- The stub ranker filters with the eval's own constraint code, so its zero violations prove nothing about the
  feed; it is a lexical recall baseline only.

## Run log

| when | ranker | pairs | evaluated | stale | R@10 | R@20 | MRR | viol@20 | neg leaks | ms p50 / p95 | errors | weakest industries | results |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|
| 2026-10-29 21:08 UTC | stub | 70 | 70 | 0 | 0.6571 | 0.7286 | 0.4961 | 0 | 0 | 1492.3 / 1840.7 | 0 | design 0.25, healthcare_nursing 0.25, hospitality_retail 0.50 | `evals/match/results_stub.json` |
| 2026-10-29 21:09 UTC | feed | 70 | 70 | 0 | 0.7857 | 0.8571 | 0.6103 | 1 | 0 | 606.4 / 990.2 | 0 | finance_accounting 0.50, healthcare_nursing 0.50, government_public_sector 0.67 | `evals/match/results.json` |
| 2026-10-29 21:48 UTC | feed | 70 | 70 | 0 | 0.8714 | 0.9 | 0.6661 | 0 | 0 | 886.2 / 1434.6 | 0 | government_public_sector 0.67, customer_support 0.75, education 0.75 | `evals/match/results.json` |
| 2026-10-29 21:53 UTC | stub | 70 | 70 | 0 | 0.6714 | 0.7286 | 0.5094 | 0 | 0 | 1525.6 / 2021.2 | 0 | design 0.25, healthcare_nursing 0.50, hospitality_retail 0.50 | `evals/match/results_stub.json` |
| 2026-10-29 22:43 UTC | feed | 70 | 70 | 0 | 0.8714 | 0.9 | 0.6664 | 0 | 0 | 997.9 / 1318.3 | 0 | government_public_sector 0.67, customer_support 0.75, education 0.75 | `/home/opc/.hermes/cache/scratch/results_check.json` |
| 2026-10-30 01:16 UTC | feed | 70 | 70 | 0 | 0.8714 | 0.9 | 0.6658 | 0 | 0 | 608.7 / 1088.0 | 0 | government_public_sector 0.67, customer_support 0.75, education 0.75 | `evals/match/results.json` |
| 2026-10-30 12:54 UTC | feed | 70 | 70 | 0 | 0.9 | 0.9286 | 0.7343 | 0 | 0 | 1177.6 / 2750.6 | 0 | legal 0.50, government_public_sector 0.67, customer_support 0.75 | `evals/match/results.json` |
