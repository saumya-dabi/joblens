# JD Fit eval report (P4 stage 3)

Ported from the JD Fit Engine (github.com/saumya-dabi, ai-portfolio/jdfit).

Run: 2026-10-29 21:34 UTC | prompt jdfit-v3 | chain: gemini:gemini-3-flash-preview, gemini:gemini-flash-lite-latest, openrouter:google/gemma-4-31b-it:free, openrouter:nvidia/nemotron-3-ultra-550b-a55b:free, omniroute:auto/best-free
Resume: Fictional persona: Priya Raman, AI product manager (synthetic test resume, not a real person). 10 synthetic JDs adapted from the original engine's labelled set; labels in
`evals/jdfit/data.py` were set by hand before any run. Command: `.venv/bin/python -m evals.jdfit.eval`.

## Summary

- jds: 10
- llm_results: 10
- fallbacks: 0
- band_accuracy: 10/10
- band_accuracy_strict_primary_label: 9/10
- spearman_vs_labels: 0.823
- credit_without_evidence: 0
- credit_revoked_by_validation: 0
- revoked_no_valid_id: 0
- revoked_no_overlap: 0
- must_gap_detection_non_fit: 4/4
- drift_run1_vs_run2_cached: {"pairs": 10, "mean_abs_score_diff": 0, "max_abs_score_diff": 0, "band_changes": 0}
- drift_run1_vs_run3_uncached: {"pairs": 10, "mean_abs_score_diff": 2.5, "max_abs_score_diff": 8, "band_changes": 0}
- run_seconds: {"run1": 0.0, "run2": 0.0, "run3": 113.5}
- models_used: ["gemini:gemini-flash-lite-latest", "omniroute:auto/best-free"]

Definitions: band accuracy counts a JD correct when run 1's band is one of its accepted labels (strict uses
only the first label). Spearman is between run-1 scores and the mean label order (Low 0, Medium 1, High 2).
Credit without evidence counts strong/partial verdicts whose evidence line id is missing or not in the
resume, after validation. Revoked-by-validation counts credit the model gave that rules A (no valid line id)
and B (cited line shares no meaningful token) took away. Gap detection: on the 4 non-fit JDs, every
expected must-have gap group appears in the flagged must-have gaps. Drift: run 2 reads the caches (expected
0); run 3 bypasses both caches, so it measures real model nondeterminism at temperature 0.

## Per JD

| JD | Label | Scores (run1, run2, run3) | Band | OK | Capped | Reqs (must) | Revoked | Must-have gaps flagged |
|---|---|---|---|---|---|---|---|---|
| ai-pm-genai | High | 93, 93, 93 | High | yes | - | 9 (5) | - | - |
| technical-pm-platform | High/Medium | 100, 100, 100 | High | yes | - | 7 (5) | - | - |
| fintech-lending-pm | Medium/High | 88, 88, 96 | High | yes | - | 7 (5) | - | - |
| marketplace-pm | High/Medium | 100, 100, 94 | High | yes | - | 5 (4) | - | - |
| sr-ai-pm-10y | Low/Medium | 0, 0, 8 | Low | yes | - | 7 (5) | - | 10+ years of product management experience; 5+ years leading AI/ML platform products; Experience managing a team of PMs; |
| ml-scientist | Low | 0, 0, 0 | Low | yes | - | 5 (4) | - | PhD or MS in Computer Science or ML; 4+ years training deep learning models in PyTorch; Publications at top ML venues li |
| hardware-pm | Low | 8, 8, 11 | Low | yes | - | 7 (6) | - | 5+ years in semiconductor or hardware product management; Experience with chip tape-out cycles; Experience with silicon  |
| product-strategy-consult | High/Medium | 96, 96, 96 | High | yes | - | 7 (5) | - | - |
| ios-engineer | Low | 0, 0, 0 | Low | yes | - | 6 (6) | - | 5+ years building iOS apps in Swift and SwiftUI; Published apps on the App Store; Deep knowledge of Core Data; Deep know |
| growth-pm-d2c | Medium | 69, 69, 69 | Medium | yes | yes | 6 (5) | - | Experience collaborating with performance marketing teams |

## Notes

**Models.** The chain is `joblens.llm`'s default (DR-004). In the reported run, `gemini-3-flash-preview` was in a
quota cooldown, so calls went to `gemini:gemini-flash-lite-latest` (8 of 10 JDs in run 1 used it) and, after rate
limits, to `omniroute:auto/best-free` (4 JDs; a local OpenAI-compatible gateway whose underlying free model is not
reported back). In run 1, 2 jobs hit an exhausted chain on the first pass; the eval retried them after 60 s and
every JD ended with an LLM result (0 fallbacks). In production the same situation returns the Stage 2 score with
`source='fallback'` and no requirements, and isn't cached, so the next poll retries.

**Validation at work.** In this run rules A and B revoked 2 credits the model gave: `sr-ai-pm-10y` "5+ years
leading AI/ML platform products" (partial with no line id; rule A) and `growth-pm-d2c` "D2C or e-commerce
background" (partial citing an unrelated line; rule B). In both, the model's own reason said the evidence was
missing.

**History (honest record).** Labels in `data.py` were set before the first run and never changed.
- `jdfit-v1`: band accuracy 8/10, Spearman 0.902, credit without evidence 0, gap detection 4/4, uncached drift 2.5
  mean / 8 max. The two misses were engine defects:
  - `growth-pm-d2c` (Low instead of Medium): extraction split "Mixpanel/PostHog/Amplitude" into one requirement
    per tool (PostHog became a must-have gap) and turned the employer's own description ("D2C consumer brand")
    into a must-have. Fix: the extraction prompt keeps alternatives together and says the company's own industry
    is not a requirement unless the JD asks for it; the match prompt says generic collaboration lines are not
    partial evidence for a specific function the resume never mentions.
  - `technical-pm-platform` (Low instead of High/Medium): rule B revoked correct credit because "PM" didn't match
    "Product Manager". Fix: rule B expands abbreviations (pm, tpm, ml, ux, qa, ...) and gained synonym groups for
    code/engineering and prototyping/Figma.
- `jdfit-v2`: 10/10, strict 9/10, Spearman 0.81, credit without evidence 0, gap detection 4/4, uncached drift 1.7
  mean / 6 max, 0 band changes.
- `jdfit-v3` (reported above): a live check on 4 real indexed PM jobs showed unevidenceable soft-skill must-haves
  ("written and oral communication skills", "self-starter", "fast-paced environment") becoming gaps that trigger
  the cap. The extraction prompt now skips generic soft skills and keeps concrete interpersonal duties
  ("client-facing communication", "stakeholder management"). Re-run from an empty cache: the numbers above. The
  same 4 live jobs under v3 (fictional resume, 3 workers, 14 s for all 4): the two game live-ops roles stay Low on
  real domain gaps (free-to-play/live-ops experience), the fintech super-app PM role went from Low 49 (capped) to
  High 83, the consumer-experience PM role from Low 49 to Medium 69; no soft-skill gaps were flagged.

**Scope.** 10 JDs and one fictional resume are a small set: the result shows the engine separates clear fits from
clear non-fits and applies the must-have cap, not that its scores are calibrated across industries. Spearman is
limited by ties: 5 JDs score 88 to 100 while their labels span High and High/Medium. The Stage 3 rerank only runs
on the top N jobs from Stages 1 and 2 (DR-005).
