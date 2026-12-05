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

