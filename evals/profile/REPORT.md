# P3 resume parsing: eval report

All resumes are **FICTIONAL** synthetic test documents. `as_of` = Oct 2026 ("Present" in the gold labels).

Reproduce offline (no network; LLM answers come from `cache/`):

```bash
.venv/bin/python evals/profile/eval.py --markdown      # tables below; -v lists every per-resume difference
.venv/bin/python evals/profile/eval.py --live          # call the free chain for cache misses and save them
```

## Sets

- **golden10**: r01..r10 from spike S3 (`spikes/003-resume-parsing/`), labels unchanged. 10 industries, PDF / DOCX /
  TXT, a real two-column PDF (r05), a DOCX whose experience is a Word table (r09). This is the P3 acceptance set.
  The spike's rules were already tuned on all ten, so these numbers are a development score, not a generalisation
  estimate.
- **p3_holdout**: two new resumes written for P3 **before** the production parser was ported
  (`make_holdouts.py`):
  - r11: a German CV (Lebenslauf) as DOCX, with German headers and compound titles ("Teamleiterin
    Finanzbuchhaltung"), `seit 04/2021` and vocational training under AUSBILDUNG (excluded from years).
  - r12: an unusual timeline layout as PDF, with dates in a left column and arrows (`2021/06 → now`), letter-spaced
    headings (`▌ W O R K`), a career break that must not count, a contract role, two titles on one line and
    `▪`-separated skills.
- **Scanned PDF**: an image-only PDF generated in memory. It is rejected with `UnsupportedScan` (HTTP 422 with a
  message asking for DOCX, a text PDF or TXT). JobLens doesn't run OCR.

## Results (final code)

`rules` = LLM disabled, parsing the primary file (PDF > DOCX > TXT). `rules_txt` = the `.txt` twin.
`llm` = the LLM answer alone. `hybrid` = rules + LLM merged by the DR-011 rules (`joblens/profile/merge.py`).
Years "F1" for acceptance is the within-1-year rate (MAE in brackets). LLM ms is the original call latency.

| parser | set | n | title F1 | top-1 title | years within 1y (MAE) | skills P / R / F1 | seniority | locations P / R / F1 | ms |
|---|---|---|---|---|---|---|---|---|---|
| **rules** | **golden10** | 10 | **0.96** | 1.00 | **1.00** (0.03) | 0.92 / 0.99 / **0.95** | 0.90 | 1.00 / 0.89 / 0.94 | 158 |
| rules_txt | golden10 | 10 | 0.96 | 1.00 | 1.00 (0.03) | 0.92 / 0.99 / 0.95 | 0.90 | 1.00 / 0.89 / 0.94 | 21 |
| llm | golden10 | 10 | 1.00 | 1.00 | 0.90 (0.20) | 0.98 / 0.92 / 0.95 | 0.80 | 1.00 / 0.83 / 0.91 | 3,695 |
| hybrid | golden10 | 10 | 1.00 | 1.00 | 1.00 (0.03) | 0.90 / 0.99 / 0.94 | 0.80 | 1.00 / 0.83 / 0.91 | 3,853 |
| rules | p3_holdout | 2 | 0.92 | 1.00 | 1.00 (0.00) | 0.86 / 0.83 / 0.84 | 1.00 | 1.00 / 0.75 / 0.86 | 34 |
| rules_txt | p3_holdout | 2 | 0.92 | 1.00 | 1.00 (0.00) | 0.86 / 0.83 / 0.84 | 1.00 | 1.00 / 0.75 / 0.86 | 24 |
| llm | p3_holdout | 2 | 1.00 | 1.00 | 1.00 (0.15) | 1.00 / 0.79 / 0.89 | 1.00 | 0.80 / 1.00 / 0.89 | 2,424 |
| hybrid | p3_holdout | 2 | 1.00 | 1.00 | 1.00 (0.00) | 0.86 / 0.83 / 0.84 | 1.00 | 0.80 / 1.00 / 0.89 | 2,458 |

Locations (added in run 5) are compared by city: the first comma part, accent-folded and alias-resolved
("Bangalore" = "Bengaluru"). The rules `ms` on golden10 includes the one-time GeoNames gazetteer load (about 0.9 s,
once per process; see "Location follow-up" below); `rules_txt` runs after it.

**Acceptance (P3): met.** With the LLM disabled, golden10 scores title F1 0.96, years 1.00 and skills F1 0.95, all
at least 0.8.

## The hold-outs, honestly

First run of the ported parser, before any change prompted by the hold-outs (`results_frozen.json`):

| parser | set | title F1 | top-1 | years within 1y (MAE) | skills P / R / F1 | seniority |
|---|---|---|---|---|---|---|
| rules, frozen | p3_holdout | **0.60** | 0.50 | **0.50** (5.60) | 0.72 / 0.45 / **0.55** | 0.50 |
| llm (prompt p3-v1) | p3_holdout | 1.00 | 1.00 | 1.00 (0.15) | 1.00 / 0.79 / 0.89 | 1.00 |
| hybrid, frozen rules | p3_holdout | 1.00 | 1.00 | 1.00 (0.10) | 0.82 / 0.79 / 0.81 | 1.00 |
| rules, frozen | golden10 | 0.96 | 1.00 | 1.00 (0.03) | 0.92 / 0.99 / 0.95 | 0.90 |

- r11 (German) was parsed correctly by the frozen rules for titles, years (13.2) and seniority (lead). That's
  because German section words, title suffixes (`-leiter`, `-buchhalter(in)`), month names and `seit` were part
  of the port's planned multilingual support, written before the run. Skills missed two bullet-only German terms
  (Mahnwesen, Zahlungsverkehr). The dictionary has no German entries, on purpose.
- r12 (timeline) collapsed completely under the rules: 0 titles and 0.0 years, because the arrow separator and
  letter-spaced headings weren't recognised. Skill recall was 0.07. The LLM and the hybrid handled it.
- The hybrid on the hold-outs was 1.00 / 1.00 / 0.81 before any fix. This is the DR-011 argument again: the LLM
  covers the layouts the rules have never seen.

After that run I made these generic, format-level fixes. None of them is a dictionary addition taken from the gold
labels:
- `→`, `->`, `⟶` and `»` count as range separators.
- Letter-spaced words are collapsed in normalisation, and `work`, `toolkit` and `school` became header aliases.
- `▸ ▪ ► ■ ◦ ‣` are treated as bullets and list delimiters.
- `·` separates title segments.
- Career break, sabbatical and parental-leave lines don't count as experience.
- Skill patterns tolerate the doubled spaces that justified PDF text produces.

The golden10 scores didn't move. The hold-outs now score 0.92 / 1.00 / 0.84, but **they are no longer clean
hold-outs**. The next honest estimate needs new unseen resumes, ideally written by someone other than the parser's
author.

Remaining rules failures (`eval.py -v`):
- **Dictionary false positives:** audit and compliance (r04), roadmapping from "roadmap" (r06), clinical
  documentation from "charting" (r03), and generic logistics, SAP and supply chain management (r10).
- **Title truncation:** "Senior Associate – Audit & Assurance" comes out as "Senior Associate", because the parser
  splits on ` – `.
- **Two titles on one line:** for "Site Engineer, then Project Engineer" only the first is taken.
- **Seniority by years:** r09 has 2.8 years and a plain title, so the rules say mid while the gold says junior.
- **LLM errors:** it rates the Charge Nurse as lead (gold says senior). It adds licences and certifications as
  skills, and the fabrication guard keeps them because they really are in the text. It under-extracts skills
  that only appear in bullets. On r07 it got 5.4 years against a gold 6.6, and the merge kept the rules value
  because the gap was within 1.5 years.

## Decisions recorded here

- **Year-only ranges are inclusive.** "2016 – 2018" runs from Jan 2016 to Dec 2018, which is 3.0 years. The spike
  read it as 25 months and systematically under-counted against the hand-labelled gold (r10 gold: 36 months).
  - CVs that give years only usually list contiguous roles. Adjacent ranges overlap and merge, so the inclusive
    reading doesn't double count.
  - For an isolated range it is an upper bound, at most 11 months high.
  - Month-precise ranges are inclusive of both months.
- **Open ends:** Present, Current, Now, Today, Ongoing, To date, Till date and Till now, plus de/es/fr/pt
  equivalents. "Since/seit/desde/depuis/ab X" is an open range to `as_of`. "from X to Y" stays a closed range.
- **Merging and filtering ranges:** overlapping or adjacent ranges are merged before summing. Ranges past `as_of`
  are clipped. Only experience-section ranges count.
- **LLM chain:** the first live run used gemini-3-flash-preview for r01. It then returned 429, the client put it in
  a cooldown and rotated to gemini-flash-lite-latest for the other 11 resumes. OpenRouter and OmniRoute weren't
  needed.
- **Cache files:** the files in `cache/` hold `{key = sha256(model + prompt), model, kind, latency_ms, response}`
  and no keys.

## Location follow-up (run 5, 30 Oct 2026)

The P4 known-item eval found two parser bugs: "New York City" came out as "York City" and "Montréal" was dropped.
Root cause: the city pattern allowed only two ASCII words. `extract_locations` now
- matches up to four capitalised words in any Latin script, joined by particles ("Rio de Janeiro", "Frankfurt am
  Main"), with hyphens, apostrophes and abbreviations ("Winston-Salem", "St. Louis");
- takes the **longest trailing run that the GeoNames gazetteer knows as a city in that country**
  (`joblens.ingest.geo_data`, the table the ingest geo parser uses), so "New York City, NY" keeps all three words
  and "Jane Example Austin, TX" gives Austin. A town the gazetteer lacks keeps its last one or two words unless they
  read as a job title or an organisation ("Nurse Practitioner, MA" and "Example Corp, TX" are no longer places);
  MA / MS / MD / ME, which are also degrees, only accept gazetteer towns;
- reads "Washington, D.C." / "Washington DC", all 50 state names, Canadian province codes without ", Canada" and
  province names ("Montréal, Québec"), and countries through the gazetteer, local names included ("Hamburg,
  Deutschland" -> "Hamburg, Germany"); after "City, Country" the city must be a known place there, so "Fictional
  Studio, Singapore" (a company) is gone;
- deduplicates by folded, alias-resolved city, so "Bangalore" isn't added after "Bengaluru".

Before/after (`JOBLENS_LLM_ENABLED=0 .venv/bin/python evals/profile/eval.py --markdown -v`; "before" is HEAD's
rules.py run by the same eval script from a `git archive HEAD` copy):

| rules | set | title F1 | years within 1y | skills F1 | locations P / R / F1 |
|---|---|---|---|---|---|
| before | golden10 | 0.96 | 1.00 | 0.95 | 0.94 / 0.89 / 0.91 |
| **after** | golden10 | 0.96 | 1.00 | 0.95 | **1.00 / 0.89 / 0.94** |
| before | p3_holdout | 0.92 | 1.00 | 0.84 | 1.00 / 0.75 / 0.86 |
| after | p3_holdout | 0.92 | 1.00 | 0.84 | 1.00 / 0.75 / 0.86 |

Titles, years and skills don't move (the change only touches locations). On the 70 known-item resumes
(`evals/match/resumes/`) 11 location lists changed, all fixes: three "York City" -> "New York City", Montréal,
Manila, Bogota and "Toronto, ON" now found, "Nurse Practitioner, MA, USA" and "Team Leadership, MS, USA" gone.
Unit tests: `tests/test_profile_rules.py::test_locations` (25 cases, including São Paulo, Zürich,
Bengaluru/Bangalore and Washington, D.C.).

Still missed: places named without a country or state after a company ("Example Distribution LLC, Jebel Ali",
"Musterhandel AG, Bremen"); the rules don't guess bare city names outside a short list of big cities.
