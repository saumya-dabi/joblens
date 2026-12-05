# JD Fit eval report (P4 stage 3)

Ported from the JD Fit Engine (github.com/saumya-dabi, ai-portfolio/jdfit).

Run: 2026-12-05 13:42 UTC | prompt jdfit-v3 | chain: nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b, nvidia:nvidia/nemotron-3-ultra-550b-a55b, nvidia:nvidia/nemotron-3.5-lightning-30b-a3b
Resume: Fictional persona: Priya Raman, AI product manager (synthetic test resume, not a real person). 10 synthetic JDs adapted from the original engine's labelled set; labels in
`evals/jdfit/data.py` were set by hand before any run. Command: `.venv/bin/python -m evals.jdfit.eval`.

## Summary

- jds: 10
- llm_results: 10
- fallbacks: 0
- band_accuracy: 10/10
- band_accuracy_strict_primary_label: 9/10
- spearman_vs_labels: 0.843
- credit_without_evidence: 0
- credit_revoked_by_validation: 2
- revoked_no_valid_id: 0
- revoked_no_overlap: 2
- must_gap_detection_non_fit: 4/4
- tailor_fallbacks: 0
- tailored_bullets_with_invented_numbers: 0/20
- tailored_bullets_with_invented_numbers_all_8_jds: 0/40
- tailored_bullets_shown_with_invented_numbers: 0/40
- tailored_rewrites_rejected_by_guard: 0
- gap_points: 23 for 23 gaps
- gap_points_from_llm: 22
- gap_points_replaced_by_guard: 1
- gap_points_not_for_a_gap: 0
- drift_run1_vs_run2_cached: {"pairs": 10, "mean_abs_score_diff": 0, "max_abs_score_diff": 0, "band_changes": 0}
- drift_run1_vs_run3_uncached: skipped
- run_seconds: {"run1": 14.3, "run2": 0.0, "run3": null}
- models_used: ["nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b"]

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
| ai-pm-genai | High | 86, 86 | High | yes | - | 9 (5) | 1 | - |
| technical-pm-platform | High/Medium | 100, 100 | High | yes | - | 7 (5) | 0 | - |
| fintech-lending-pm | Medium/High | 88, 88 | High | yes | - | 7 (5) | 0 | - |
| marketplace-pm | High/Medium | 100, 100 | High | yes | - | 5 (4) | 0 | - |
| sr-ai-pm-10y | Low/Medium | 8, 8 | Low | yes | - | 7 (5) | 0 | 10+ years of product management; experience managing a team of PMs; track record of products with $50M+ ARR; deep enterp |
| ml-scientist | Low | 0, 0 | Low | yes | - | 5 (4) | 0 | PhD or MS in Computer Science/ML; 4+ years training and fine-tuning deep learning models in PyTorch; publications at top |
| hardware-pm | Low | 0, 0 | Low | yes | - | 5 (4) | 0 | 5+ years in semiconductor or hardware product management; Experience with chip tape-out cycles and silicon validation; E |
| product-strategy-consult | High/Medium | 92, 92 | High | yes | - | 7 (5) | 1 | - |
| ios-engineer | Low | 0, 0 | Low | yes | - | 5 (5) | 0 | 5+ years building iOS apps in Swift and SwiftUI; Published apps on the App Store; Deep knowledge of Core Data; Deep know |
| growth-pm-d2c | Medium | 69, 69 | Medium | yes | yes | 6 (5) | 0 | performance marketing collaboration |

## Tailoring (tailor-v1): top-5 bullets and gap talking points

Run on the 4 best-scoring JDs of run 1 (group top; the primary bullet metric, as in the original engine's
eval: 4 x 5 bullets = 20) and the 4 lowest-scoring ones (group low: the most gaps, for the gap points).
'Invented' counts the model's raw rewrites with a number that is not in their source line
(engine.fabrication_check); the guard rejects those and the report shows the original line, so 'shown'
must be 0. Gap points: one per gap requirement; the guard replaces points with numbers found in neither
the requirement nor the resume, or first-person experience claims, by a template.

| JD | Group | Source | Rewrites | Invented (rejected) | Shown with invented | Gaps | Gap points (LLM, replaced) |
|---|---|---|---|---|---|---|---|
| technical-pm-platform | top | llm | 5/5 | 0 | 0 | 0 | 0 (0, 0) |
| marketplace-pm | top | llm | 5/5 | 0 | 0 | 0 | 0 (0, 0) |
| product-strategy-consult | top | llm | 5/5 | 0 | 0 | 1 | 1 (1, 0) |
| fintech-lending-pm | top | llm | 5/5 | 0 | 0 | 1 | 1 (1, 0) |
| ios-engineer | low | llm | 5/5 | 0 | 0 | 5 | 5 (5, 0) |
| hardware-pm | low | llm | 5/5 | 0 | 0 | 5 | 5 (4, 1) |
| ml-scientist | low | llm | 5/5 | 0 | 0 | 5 | 5 (5, 0) |
| sr-ai-pm-10y | low | llm | 5/5 | 0 | 0 | 6 | 6 (6, 0) |

Accepted rewrites, verbatim:

- `Owned migration of 1.2M invoice records from legacy billing to new ledger service on AWS with zero reconciliation breaks, defining test strategy and release checklist.` (source: `Owned the migration of 1.2M invoice records from the legacy billing system to the new ledger service on AWS with zero reconciliation breaks, defining the test strategy and release checklist.`)
- `Shipped RAG-based support copilot using OpenAI API and pgvector to 2,300 SME customers, deflecting 31% of support tickets in first quarter.` (source: `Shipped a RAG-based support copilot (OpenAI API, pgvector, 18K help-centre chunks) to 2,300 SME customers, deflecting 31% of support tickets in its first quarter.`)

Gap talking points, verbatim:

- hands-on prototyping: Say plainly that you have not built prototypes, then point to your work shipping an LLM support copilot to production and owning its evaluation programme. Suggest building a low-fidelity prototype in your next project to validate ideas before development. (llm)
- knowledge of credit underwriting, bureau data, GST data: Say plainly that you have not worked directly with credit underwriting, bureau data, or GST data. Point to L13, where you built market-sizing and competitive analyses for retail-banking clients' digital lending roadmaps, and L12, where you partnered with risk and operations on partner KYC and background-verification checks. Suggest completing a short course on credit underwriting and reviewing public bureau and GST documentation to close the gap. (llm)
- 5+ years building iOS apps in Swift and SwiftUI: Say plainly that your resume shows product management and backend work, not iOS development in Swift or SwiftUI. Point to your computer engineering degree and experience shipping production software. Suggest building and shipping a personal SwiftUI app to close the gap. (llm)
- Published apps on the App Store: Say plainly that you have not published an app on the App Store. Point to shipping an LLM support copilot to 2,300 SME customers. Suggest submitting a simple SwiftUI app to the App Store to gain direct experience. (llm)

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

**Tailoring (`tailor-v1`, added 2026-10-30, INBOX item A).** The eval now also runs the report's tailoring stage
(`joblens/match/jdfit/tailor.py`): the 5 resume lines most relevant to the must-haves (chosen by a rule, not the
model) rewritten in the JD's words, plus one talking point per gap. Before this change the eval had no tailoring
metric; band accuracy (10/10), credit without evidence (0) and gap detection (4/4) are unchanged from the `jdfit-v3`
run above (extraction and match prompts were not touched, so `PROMPT_VERSION` stays `jdfit-v3`). Two consecutive
`--fresh` runs on 2026-10-30 both had 0 fallbacks, 10/10 bands, 0 credit without evidence and 0/20 invented numbers
in tailored bullets; the first run's top 4 had a single gap, whose model-written point the guard replaced because
"0 to 1" (the product idiom) counted as numbers. The guard now ignores that idiom and line ids and allows numbers
that appear in the requirement or the resume, and the eval also tailors the 4 lowest-scoring JDs so gap points are
actually exercised (21 gaps in the run reported above). OpenRouter answered HTTP 401 for both runs and
`gemini-3-flash-preview` was out of daily quota, so every call used `gemini-flash-lite-latest`; a stronger or weaker
model may invent numbers more often, which the guard rejects (the report then shows the original line).

**Nemotron with reasoning off (2026-12-05, DR-036).** The report above is a `--fresh --no-uncached` run on the
NVIDIA chain with `chat_template_kwargs.enable_thinking = false` (now the default in `joblens/llm.py`). Against the
same chain with reasoning on (2026-12-04: 10/10 bands, Spearman 0.85, about 130 s for run 1) it gives 10/10 bands,
Spearman 0.843 and 14.3 s for run 1. A single-call probe on the first JD measured 12.4 s to 2.4 s (extract) and
34.0 s to 4.7 s (match) on `nemotron-3.5-super-vl-120b`. One run each, so treat the accuracy as "no visible loss on
10 JDs", not as proven equal.
