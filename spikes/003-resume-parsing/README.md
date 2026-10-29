# Spike S3: resume parsing into profile JSON

Question: can JobLens turn an uploaded resume (PDF/DOCX/TXT) into profile JSON (titles, years, seniority, skills,
industries, education, locations, links, email) accurately enough, and does it still work with no LLM (P3
acceptance: title, years and skills F1 >= 0.8 on 10 labelled synthetic resumes, LLM disabled)?

All resumes are **FICTIONAL — synthetic test resumes**; every file carries that banner. Names are invented, emails
use `example.com`.

## Run

```bash
.venv/bin/python spikes/003-resume-parsing/eval.py        # offline: LLM rows come from cache/, works with no network
.venv/bin/python spikes/003-resume-parsing/eval.py -v     # + per-resume failure list
.venv/bin/python spikes/003-resume-parsing/eval.py --live # call free LLMs for cache misses
.venv/bin/python spikes/003-resume-parsing/make_fixtures.py   # regenerate resumes/ and gold/ from fixtures_*.py
```

If `cache/` is empty and you run offline, the `llm` rows say "no data" and `hybrid` falls back to rules. Both cases
were checked.

## Method

- **Fixtures** (`fixtures_src.py`, `fixtures_holdout.py` → `resumes/`, `gold/`). There are 10 resumes in 10
  industries.
  - **Dev set (8).** Software engineer (UPPERCASE headers, `Jan 2019 – Present`, PDF). Product manager (year-only
    ranges, `March 2020 to present`, DOCX). Registered nurse (`09/2019 – Present`, PDF). Chartered accountant in
    India (CTC, notice period, articleship listed under education, DOCX). Mechanical engineer (two-column layout,
    with a real two-column PDF). Digital marketing manager (`Mar'18-Jun'21`, inline `Skills:` headers). Data
    scientist in the EU (CV style, `2020-10 – 2022-08`, overlapping roles, PDF). High-school teacher (student
    teaching listed under education).
  - **Hold-out set (2).** I wrote these *after* freezing the rules parser. A junior UX designer in Singapore
    (DOCX whose experience is a Word table) and a supply-chain lead in the UAE (`Since April 2022`, `(2016 – 2018)`,
    ` / ` separated skills, PDF).
  - **Gold years.** Computed by hand: inclusive months, overlapping ranges merged, "Present" = Oct 2026
    (`AS_OF`), education-section ranges excluded.
- **Rules parser** (`parse_rules.py`, `skills.txt`). The steps run in this order:
  1. Extract text with pypdf or python-docx (DOCX in body order, so tables stay in place), or read TXT directly.
  2. Split two-column text, using a consistent wide-gap column.
  3. Detect sections from a header alias table, including inline `Skills:` headers.
  4. Parse date ranges with one regex. It handles month names, `Mar'18`, `MM/YYYY`, `YYYY-MM`, year-only,
     `Present/current/heute` and `Since X`. Only experience-section ranges count, and overlapping ranges are merged.
  5. Take the title from the date line or the 2 lines above it: the first segment containing a title noun that is
     not an org word.
  6. Match skills against a curated dictionary (354 entries with aliases, across industries), keeping the longest
     match and making short tokens case-sensitive. SKILLS-section items are added too.
  7. Pull email, links and locations with regexes. Assign seniority from title keywords, else by years
     (<2 junior, <7 mid, else senior).
- **LLM parser** (`parse_llm.py`). Sends one prompt containing the JSON schema and rules, at temperature 0, with
  `responseMimeType: application/json`.
  - Provider chain: Gemini `gemini-3-flash-preview` → `gemini-flash-lite-latest` → `gemini-3.1-flash-lite` →
    OpenRouter `:free` → OmniRoute `auto/best-free`. A 429, 5xx or timeout rotates to the next one.
  - **Used: Gemini only.** 7 calls went to gemini-3-flash-preview and 3 to gemini-flash-lite-latest after rotation.
  - The planned `gemini-2.5-flash`, `2.5-flash-lite` and `2.0-flash` return **404 ("no longer available")** for
    this key, so the chain uses current model names.
  - OmniRoute `/v1/models` answered 200 and the OpenRouter free list was reachable, but neither was needed.
  - Keys are read from `~/.hermes/.env` and never printed or cached.
  - Responses are cached in `cache/<sha256(prompt_version|as_of|text)[:16]>.json`, which holds provider, model,
    latency and profile, and no secrets.
- **Hybrid** (`eval.py:hybrid`). Titles, seniority, education and industries come from the LLM. Years come from the
  rules' date arithmetic, unless the LLM differs by more than 1.5 years (rules most likely missed a date format),
  in which case the LLM value is used. Skills are the union of LLM and dictionary skills. Email and links come
  from the regexes. If the LLM fails, the whole profile falls back to rules.
- **Metrics** (`eval.py`):
  - **Title F1:** micro, with greedy 1:1 fuzzy matching. Titles are normalised; seniority words must agree, so
    "Software Engineer" ≠ "Senior Software Engineer". Top-1 title accuracy is reported too.
  - **Years:** within-1-year rate (used as the "years F1" for acceptance) and MAE.
  - **Skills:** micro P/R/F1 after canonicalisation through the `skills.txt` alias map, applied to both sides.
  - **Seniority:** accuracy. **Email:** exact match.
  - **Latency:** ms per resume. For the LLM rows this is the original call latency stored in the cache.

## Results (10 resumes, final code)

Main view (all 10 resumes, `rules` = parsing the binary PDF/DOCX where one exists):

| parser | title F1 | top-1 title | years within 1y (MAE) | skills P / R / F1 | seniority acc | email | ms / resume |
|---|---|---|---|---|---|---|---|
| **rules** (LLM disabled) | **0.96** | 1.00 | **1.00** (0.12) | 0.92 / 0.99 / **0.95** | 0.90 | 1.00 | **56** (18 on .txt) |
| **llm** (Gemini) | 1.00 | 1.00 | 1.00 (0.16) | 0.97 / 0.93 / 0.95 | 0.90 | 1.00 | 9,341 |
| **hybrid** | 1.00 | 1.00 | 1.00 (0.12) | 0.89 / 0.99 / 0.94 | 0.90 | 1.00 | 9,397 |

**Honesty check: the hold-out *before* any fixes** (`results_frozen_before_holdout_fixes.json`):

| parser on 2 hold-outs | title F1 | years within 1y (MAE) | skills F1 | seniority |
|---|---|---|---|---|
| rules, frozen | **0.57** | **0.00** (4.15) | **0.69** | 0.50 |
| llm, untuned | 1.00 | 1.00 (0.15) | 0.92 | 1.00 |
| hybrid (old merge: always rules years) | 1.00 | 0.50 (2.90) | 0.86 | 1.00 |
| rules, all 10, frozen | 0.89 | 0.80 (0.86) | 0.92 | 0.90 |

After the hold-out I made 4 generic, format-level fixes and no dictionary additions:

- DOCX body order, so Word tables stay in place.
- `Since <date>` open-ended ranges.
- ` / ` as a SKILLS-list delimiter, with parentheticals stripped.
- The hybrid years guard (switch to the LLM value when it differs by more than 1.5 years).

The rules then score 1.00 / 1.00 / 0.91 on the hold-outs, but those two are no longer clean hold-outs.

## Failure examples

Rules:

- **DOCX table resume** (r09, frozen). python-docx appended the experience table after Education, so it got
  0 titles and 0.0 years against 2.8. Fixed by iterating the body in document order.
- **`Since April 2022`** (r10, frozen). The current role was missed: years came out at 5.3 against 10.8, the top
  title was lost, and seniority came out senior instead of lead. Fixed with the `since|from` pattern.
- **` / `-delimited skills** (r10, frozen). The list became one giant item, so recall fell to 0.65. Fixed.
- **Still open:** year-only `2016 – 2018` is counted as Jan 2016 to Jan 2018 (25 months against a gold 36). Gold
  is ambiguous here, but this is a systematic under-count.
- **Still open, dictionary false positives:** "audit" and "compliance" in r04, "roadmapping" from "roadmap" in
  r06, "clinical documentation" from "charting" in r03, generic "digital marketing" / "paid media" / "logistics".
  These cost about 8 points of precision.
- **Still open, title truncation:** "Senior Associate – Audit & Assurance" comes out as "Senior Associate" because
  the parser splits on ` – `.
- **Still open, seniority by years:** r09 has 2.8 years with a plain title. Rules say mid; gold says junior.

LLM:

- **Misses implicit skills that only appear in bullets:** "requirements gathering", PRDs, "monthly close", "tax
  audit", "tolerance stack-ups", "mentoring", "curriculum development".
- **Adds non-skills:** "Massachusetts Educator License", "Google Ads Search Certification", "Registered Nurse".
- **Seniority judgement:** Charge Nurse came out as lead (gold says senior). Defensible.
- **Latency:** 6–9 s on gemini-3-flash-preview, and up to 24 s after rotating to flash-lite. A 429 forced rotation
  on 3 of 10 calls.

## Verdict

- **The deterministic fallback is viable for the P3 acceptance bar.** With the LLM disabled it reaches title F1
  0.96, years within 1 year 1.00 and skills F1 0.95 on 10 resumes, all above 0.8, in about 20–60 ms with no
  network.
- **Those numbers are optimistic.** The same author wrote the fixtures, the gold labels and the dictionary.
- **The frozen hold-out is the real signal.** Two unseen layouts dropped the rules to title 0.57, years 0.00 and
  skills 0.69. Every failure was a format the code had never seen. Each was cheap to fix, but there is a long tail
  of them.
- **What the LLM adds:** robustness to unseen layouts and date formats with no tuning (1.00 / 1.00 / 0.92 on the
  hold-out), complete title strings, and better judgement on seniority, industry and education.
- **What the LLM costs:** it is about 150× slower, it is rate-limited (model rotation and 404s on retired names
  happened in this spike), and it under-extracts skills that are only implied in bullets.
- **Taken together:** the LLM and the rules fail in different places, which is the argument for a hybrid.

## Recommended design for P3

1. **Extract text.**
   - PDF: pypdf. Flag empty or near-empty text as a probable scan, ask for DOCX/TXT, and leave OCR out of scope.
   - DOCX: python-docx, walking the body in order so tables stay in place.
   - TXT: read directly.
   - Store the text, plus a sha256 of the text, against the upload.
2. **Run the rules parser synchronously.** It answers in under 100 ms, so the user sees a profile straight away.
   It is also the full fallback when no LLM key or quota is available, which meets the "works with LLM disabled"
   acceptance.
3. **Run the LLM parser asynchronously** with the schema and the explicit `as_of` date.
   - Provider chain: Gemini (current model names, discovered via `ListModels` rather than hard-coded), then
     OpenRouter `:free`, then OmniRoute.
   - Cache by `(text sha256, prompt version)`.
4. **Merge field by field:**
   - Titles, seniority, education and industries from the LLM.
   - Years from the rules' date arithmetic, unless the LLM differs by more than 1.5 years.
   - Skills as the union, canonicalised through the alias map, with a **fabrication guard**: drop any LLM skill
     whose text, or any alias of it, does not appear in the resume.
   - Email and links from the regexes.
5. **Let the user confirm and edit** the profile before matching. Ask for their preferences separately.
6. **Before calling P3 done:**
   - Grow the golden set to at least 10, with fresh hold-outs written by someone other than the dictionary author
     (for example a different model) and never tuned on.
   - Add a scanned PDF, a non-English CV and a resume with a career gap or contract roles.
   - Fix the year-only range rule so that `2016 – 2018` is read as Jan 2016 to Dec 2018.

## Files

- `fixtures_src.py` and `fixtures_holdout.py`: resume texts and gold labels (source of truth).
- `make_fixtures.py`: writes `resumes/*.txt|pdf|docx` and `gold/*.json`.
- `resumes/`: 10 `.txt` files, 5 `.pdf` (r01, r03, r05 two-column, r07, r10) and 3 `.docx` (r02, r04,
  r09 table).
- `gold/`: 10 JSON labels. The `split` field is `dev` or `holdout`.
- `parse_rules.py` and `skills.txt`: the deterministic parser and its 354-entry skill and alias dictionary.
- `parse_llm.py`: the free-LLM parser with provider rotation and on-disk cache. `cache/` holds 10 cached
  responses, with no secrets.
- `eval.py`: the metrics. `results.json` holds the latest run and `results_frozen_before_holdout_fixes.json` the
  pre-fix run.
- `requirements.txt`: pypdf 6.21.4, python-docx 1.2.0 and fpdf2 2.8.9, installed into `.venv`.
