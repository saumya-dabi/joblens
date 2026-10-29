# Spike 002: local text embeddings on the ARM VM

**Question (feeds DR-005):** can JobLens embed 20k–100k jobs and match resumes against them locally on the
Oracle Ampere A1 VM (4 Neoverse-N1 cores, aarch64, 22 GB RAM shared with other services)? Which model should
it use, and does it need an ANN index?

**Short answer:** yes. Use **fastembed + `BAAI/bge-small-en-v1.5`** (384-d). Search with **brute-force
numpy** (4 ms per query at 100k). **Do not** embed title plus a long description as a single vector. Embed the
**title** and a **short body** as separate vectors and fuse the scores. On this CPU a long body runs at about
5 jobs/s, and company "about us" boilerplate takes over the match.

## Method

- Env: Python 3.12.15 venv (`.venv`, gitignored). fastembed 0.9.1, onnxruntime 1.31.1 and numpy 2.5.4
  installed cleanly from aarch64 wheels, so no fallback was needed. Models are cached in
  `/home/opc/projects/joblens/models/` (392 MB for all three). All runs used `nice -n 10`. Other services were
  live on the VM, so treat these numbers as "realistic shared box" figures, not a clean-room peak.
- Corpus: `fetch_corpus.py` pulled **2,118 real postings** (UA `JobLensBot/0.1`, 1 req/s, HTML stripped,
  deduped, max 600 per source). Sources: Greenhouse stripe 600 / gitlab 217 / airbnb 167 / oscar 147, Lever
  palantir 156 / spotify 83 / includedhealth 37, RemoteOK 99, Remotive 12 (the API now returns only 12), and
  Arbeitnow 600 (EU, mixed German and English). DoorDash Greenhouse returned 404. `corpus.jsonl` is 5.7 MB
  and gitignored, so re-create it with `fetch_corpus.py`. The corpus leans heavily to tech, with about 10
  nursing-type roles.
- Embedded text: `title + ". " + description[:1500]`. Mean length is 1,531 chars, median 287 bge tokens
  (max 512). The cheaper variant uses `[:500]` (median 103 tokens).
- `bench.py` runs each model in a fresh subprocess, measuring load time, throughput and peak RSS
  (`/proc/self/status` VmHWM) per model. It also covers the threads × batch sweep on 160 jobs, single-text
  (resume) latency, and brute-force top-10 cosine search with `matmul + argpartition` over the real 2k matrix
  and synthetic 20k and 100k unit-norm matrices.
- Sanity check: 6 **fictional** resume summaries (backend engineer, PM, RN, accountant, UX/graphic
  designer, sales AE). For each, bench.py takes the top 5 jobs by cosine. Relevance comes from a per-persona
  title rule (`bench.RELEVANT`) that I spot-checked by hand. After that review I tightened the nurse rule so
  physician, therapist and health-admin roles no longer count, then re-applied it with `bench.py --rescore`.
  Nurse Practitioner counts as relevant for an RN (same field, next career step).
- `extra.py` (follow-up) tests title-only vectors, title/body score fusion, and peak RSS by batch size in a
  fresh process.

Re-run: `.venv/bin/python fetch_corpus.py && nice -n 10 .venv/bin/python bench.py && nice -n 10 .venv/bin/python extra.py`
(about 17 min in total. Add `bench.py --reuse` to skip the 7-min bge 1,500-char pass when vectors exist).

## Results (this run, 2026-10-29)

### Model comparison (threads=4, batch=64, full 2,118-job corpus)

| model (fastembed ONNX) | max tok | load (warm cache) | jobs/s | 1 resume embed | RSS after load | peak RSS | mean p@5 |
|---|---|---|---|---|---|---|---|
| **bge-small-en-v1.5** (int8-quantised `-onnx-Q`), 1,500 chars | 512 | 0.18 s | **~5.0** ¹ (sweep: 4.8) | 29 ms | 217 MB | 1,458 MB ² | 0.73 |
| bge-small-en-v1.5, 500 chars | 512 | – | **17.7** | – | – | – | 0.70 |
| **bge-small, title only** | – | – | **131** | – | – | – | **0.93** |
| **bge-small, fusion 0.7·title + 0.3·body(1,500c)** | – | – | – | – | – | – | **0.97** |
| all-MiniLM-L6-v2 (fp32) | 256 | 0.17 s | 19.4 | 13 ms | 250 MB | 1,253 MB | 0.60 |
| paraphrase-multilingual-MiniLM-L12-v2 (-Q) | 128 | 0.91 s | 21.0 | 31 ms | 638 MB | 1,098 MB | 0.40 |

¹ The full bge 1,500-char pass took about 425 s for 2,118 jobs. It ran in an earlier invocation of the same
script, which I killed once its vectors were saved; the time comes from file timestamps. The t4/b64 sweep
measured 4.8 jobs/s in this run. ² Fresh-process peak while embedding the 64 longest texts at batch 64 (747 MB
at batch 16). The bge worker's own VmHWM reached **4,138 MB**: one long-lived process ran several batch-64
passes on up-to-512-token inputs, and the ORT arena never shrinks.
First-run download plus load was 17 s (bge), 17 s (MiniLM) and 48 s (multilingual).

### Threads × batch (bge-small, 1,500 chars, 160 jobs)

| threads | batch | length-sorted | jobs/s | 50k re-embed |
|---|---|---|---|---|
| 4 | 16 | no | 5.9 | 141 min |
| 4 | 16 | **yes** | **6.3** | **132 min** |
| 4 | 64 | no | 4.8 | 174 min |
| 2 | 16 | no | 3.4 | 245 min |
| 2 | 64 | no | 2.1 | 397 min |

Batch 16 beats 64. Bigger batches pad more up to 512 tokens and use 2× the RAM. Going from 4 to 2 threads
costs about 1.75×. Other 50k estimates: bge at 500 chars (t4/b64) **47 min**; bge title-only **6.4 min**;
MiniLM-L6 43 min; multilingual 40 min.

### Search latency (brute-force numpy, float32, top-10, 200 queries)

| matrix | memory | median | p95 |
|---|---|---|---|
| 2,118 real (bge) | 3.1 MB | 0.06 ms | 0.07 ms |
| 20,000 synthetic | 29 MB | 0.55 ms | 0.64 ms |
| 100,000 synthetic | 146 MB | **4.0 ms** | 4.4 ms |
| 100k, 32 queries batched | – | 1.5 ms/query | – |

Vector memory for 100k × 384: **146 MB float32**, 73 MB float16, 37 MB int8. A two-vector design (title plus
body) doubles that to about 293 MB float32 or 146 MB float16.

### p@5 per persona

| persona | bge 1,500c | bge 500c | MiniLM-L6 | multi-L12 | bge title-only | bge fusion 0.7/0.3 |
|---|---|---|---|---|---|---|
| backend engineer | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| product manager | 0.8 | 0.6 | 0.2 | 0.0 | 0.8 | 0.8 |
| registered nurse | 0.6 | 0.6 | 0.6 | 0.4 | 0.8 | 1.0 |
| accountant | 1.0 | 1.0 | 1.0 | 0.6 | 1.0 | 1.0 |
| UX / graphic designer | **0.0** | **0.0** | **0.0** | **0.0** | 1.0 | 1.0 |
| sales AE | 1.0 | 1.0 | 0.8 | 0.4 | 1.0 | 1.0 |
| **mean** | 0.73 | 0.70 | 0.60 | 0.40 | 0.93 | **0.97** |

The bge query-instruction prefix ("Represent this sentence for searching relevant passages: ") made no
difference (0.73 either way), so leave it out.

### Top-5 examples (bge-small; full lists for every variant are in `results.json`)

- **Backend (body 1,500c):** Software Engineer Backend / KI · Senior SWE – Distributed Systems · Senior/Staff
  Backend Engineer · Senior Back-end Developer · Senior back-end Engineer. Result: 5/5.
- **PM (body):** Product Manager, API Platform · ✗ Product *Program* Manager, Roadmap Planning · Product
  Manager, Trips · Product Owner Cloud · Growth Product Manager. Result: 4/5.
- **Nurse (body):** Remote Nurse Practitioner · ✗ Remote Physician · Urgent Care NP · ✗ Remote Mental Health
  Therapist · Nurse Care Manager. Result: 3/5. With fusion 0.7/0.3: Remote NP · Nurse Care Manager · Bilingual
  NP · Urgent Care NP · Bilingual Medical Assistant. Result: 5/5.
- **Accountant (body):** Senior Accountant · International Accountant · Corporate Accounting Analyst · Bridge
  Product Accountant · Senior Revenue Accountant. Result: 5/5.
- **UX designer (body):** ✗ Account Executive SMB London · ✗ Director Strategic Sales · ✗ AE SMB Berlin · ✗ AE
  Mid-Market · ✗ AE Enterprise. Result: **0/5**. All five are **Figma** sales jobs, whose first 1,500 chars are
  Figma's "make design accessible… prototype… designs into code" boilerplate. **With fusion 0.7/0.3:**
  Illustrator / Designer intern · Product Designer New Grad · UX Designer · Product Designer, Design Systems ·
  UI/UX Designer B2B SaaS. Result: 5/5.
- **Sales AE (body):** Global Account Executive · Account Executive (RemoteOK) · AE Enterprise EMEA · AE
  Full-Cycle · AE Mid-Market. Result: 5/5.

## Verdict / recommendation for DR-005

1. **Model: `BAAI/bge-small-en-v1.5` via fastembed (ONNX, int8).** It installs cleanly on aarch64/py3.12,
   loads in 0.2 s and embeds a resume in about 30 ms. It gave the best body-text relevance (0.73 against 0.60
   for MiniLM-L6 and 0.40 for multilingual-MiniLM-L12) and has the same 384-d footprint. MiniLM-L6 is about
   4× faster on bodies only because it truncates at 256 tokens, and it was clearly worse for PM (0.2).
   Multilingual-L12 truncates at 128 tokens and was worst on every non-tech persona. For non-English jobs,
   rely on title vectors plus later re-ranking, or reopen this spike with `multilingual-e5-small` (fastembed
   0.9.1 doesn't ship it) if non-English becomes a real share of the index.
2. **Representation: two vectors per job, score = 0.7·cos(resume, title) + 0.3·cos(resume, body).** The body
   should be about 500 chars with company boilerplate stripped (e.g. drop sentences repeated across a
   company's postings). A single title-plus-description vector fails badly when the description opens with
   company marketing (UX persona 0/5 with every model). Fusion fixed it (0.97 mean p@5). Caveat: fusion was
   measured with the 1,500-char body, and the 500-char-body fusion is untested. Six personas on a tech-heavy
   2k corpus is only a sanity check, not an eval. The real resume-ranking eval belongs in `evals/`.
3. **Index: brute-force numpy is enough up to 100k.** Search takes 4.0 ms median (4.4 ms p95) for 100k × 384
   float32 in 146 MB, or 1.5 ms per query when batched. No ANN (hnswlib or sqlite-vec) is needed at this scale.
   Store vectors as float16 or float32 `.npy` (or BLOBs in SQLite) and load them into one matrix per process.
   Revisit ANN only if the index goes past about 500k or needs per-query SQL filtering pushdown.
4. **Re-embed feasibility:** a full 50k re-embed is a **background job measured in tens of minutes, not
   seconds.** Titles take 6.4 min. Bodies at 500 chars take about 47 min (t4/b64; batch 16 plus length-sorting
   should help, as it gave 1.2–1.3× at 1,500 chars). Bodies at 1,500 chars take 2.2–2.9 h. So: embed
   incrementally on ingest (new or changed jobs only, keyed by a content hash). Run a nightly background worker
   with `nice`, `threads=2–3` and `batch_size=16`, which caps peak RSS under 1 GB. Never run batch 64 on long
   texts in a long-lived web process, because the ORT arena reached 4.1 GB. Embed the resume online (~30 ms).

## Files

- `fetch_corpus.py`: polite corpus fetcher, writes `corpus.jsonl` (gitignored, 5.7 MB).
- `bench.py`: the benchmark (`--reuse` reuses saved vectors, `--rescore` re-applies relevance rules).
- `extra.py`: title-only and fusion variants, plus peak RSS by batch size.
- `results.json`: every number above, the env, and the full top-5 lists. `bench.log` and `vectors_*.npy`
  are local only (gitignored).
