"""Spike 002: local text-embedding benchmark for JobLens on the Ampere A1 (aarch64) VM.

Re-runnable:
    .venv/bin/python fetch_corpus.py          # once; writes corpus.jsonl (~2.1k real postings)
    nice -n 10 .venv/bin/python bench.py      # writes results.json (+ vectors_*.npy, gitignored)

Each model runs in its own subprocess (`bench.py --worker <model>`) so that load time and peak RSS
(VmHWM) are measured cleanly per model. The parent aggregates everything into results.json.
"""
import json
import os
import platform
import re
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS_DIR = HERE.parent.parent / "models"
os.environ.setdefault("FASTEMBED_CACHE_PATH", str(MODELS_DIR))
os.environ.setdefault("HF_HOME", str(MODELS_DIR / "hf"))
os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", str(MODELS_DIR / "st"))
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

import numpy as np  # noqa: E402

PRIMARY = "BAAI/bge-small-en-v1.5"
MODELS = [PRIMARY, "sentence-transformers/all-MiniLM-L6-v2",
          "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"]
DESC_CHARS = 1500
SUBSET = 160  # jobs used for the batch/thread sweep (full corpus is embedded once per model at t4/b64)
SHORT_CHARS = 500  # cheaper variant: title + first 500 chars
REUSE = "--reuse" in sys.argv
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

# Clearly fictional resume summaries (synthetic test data, no real people).
PERSONAS = {
    "backend_engineer": "FICTIONAL RESUME. Backend software engineer with 6 years building REST and gRPC APIs "
        "in Python and Go. PostgreSQL, Redis, Kafka, Docker and Kubernetes on AWS. Designed payment "
        "microservices handling 2k requests/s, owned on-call, CI/CD pipelines and observability.",
    "product_manager": "FICTIONAL RESUME. Product manager with 5 years owning the roadmap for a B2B SaaS "
        "product. User research, PRDs, prioritisation, A/B experiments, worked daily with engineering and "
        "design; launched a new onboarding flow that lifted activation 18%. Comfortable with SQL and analytics.",
    "registered_nurse": "FICTIONAL RESUME. Registered nurse (RN, BSN) with 7 years in med-surg and telehealth "
        "triage. Care coordination, patient education, chronic disease management, Epic EHR documentation. "
        "BLS/ACLS certified, licensed in California.",
    "accountant": "FICTIONAL RESUME. CPA accountant with 5 years in general ledger accounting, month-end close, "
        "account reconciliations, accruals, revenue recognition (ASC 606), audit support and sales tax "
        "filings. NetSuite, advanced Excel, US GAAP.",
    "ux_designer": "FICTIONAL RESUME. UX/UI and graphic designer with 6 years designing mobile and web "
        "interfaces in Figma. Design systems, wireframes, interactive prototypes, usability testing, brand "
        "identity, illustration and marketing visuals.",
    "sales_ae": "FICTIONAL RESUME. Account executive with 5 years of B2B SaaS sales: full-cycle closing of "
        "mid-market deals, outbound prospecting, pipeline management in Salesforce, consistently 110% of "
        "quota, negotiation and product demos to C-level buyers.",
}
# Relevance rule applied to the job TITLE (then spot-checked by hand, see README). A hit = a job this
# person could plausibly apply to.
RELEVANT = {
    "backend_engineer": r"back-?end|software (development )?engineer|software developer|developer|entwickler|"
                        r"platform engineer|infrastructure engineer|reliability engineer|\bSRE\b|full[- ]?stack|"
                        r"api engineer|systems engineer|data engineer|engineer, (payments|backend|platform|api)",
    "product_manager": r"product manager|product owner|product lead|head of product|product management|"
                       r"director.{0,20}product(?! design)|\bPM\b",
    # Not counted: physician, therapist, "health" admin/contracting, clinical-data roles.
    "registered_nurse": r"nurs|\bRN\b|pflege|care manager|clinical (?!data)|patient care|medical assistant",
    "accountant": r"accountant|accounting|buchhalt|controller|controlling|\btax\b|steuer|audit|"
                  r"bookkeep|payroll|treasury|revenue (accounting|operations)|FP&A|finanz|financial (reporting|operations)",
    "ux_designer": r"design|\bUX\b|\bUI\b|user experience|visual|grafik|creative|brand",
    "sales_ae": r"account executive|sales|vertrieb|business development|account manager|\bSDR\b|\bBDR\b|"
                r"account director|partnerships? manager",
}


def vm(key):
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(key + ":"):
            return int(line.split()[1]) / 1024  # MB
    return None


def load_corpus(chars=DESC_CHARS):
    rows = [json.loads(line) for line in (HERE / "corpus.jsonl").open()]
    texts = [f"{r['title']}. {r['desc'][:chars]}" for r in rows]
    return rows, texts


def slug(m):
    return re.sub(r"[^a-z0-9]+", "-", m.lower()).strip("-")


def personas_eval(emb, model, rows, vecs, with_prefix):
    """Top-5 jobs per fictional persona; relevance by title rule (spot-checked by hand)."""
    m = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
    variants = {"plain": list(PERSONAS.values())}
    if with_prefix:
        variants["bge_query_prefix"] = [BGE_QUERY_PREFIX + p for p in PERSONAS.values()]
    out = {}
    for vname, qs in variants.items():
        q = np.array(list(emb.embed(qs, batch_size=8)), dtype=np.float32)
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        sims = q @ m.T
        res = {}
        for (pname, _), srow in zip(PERSONAS.items(), sims):
            top = np.argsort(-srow)[:5]
            hits = [bool(re.search(RELEVANT[pname], rows[i]["title"], re.I)) for i in top]
            res[pname] = {
                "p_at_5": sum(hits) / 5,
                "top5": [{"title": rows[i]["title"], "company": rows[i]["company"], "src": rows[i]["src"],
                          "score": round(float(srow[i]), 3), "relevant": h} for i, h in zip(top, hits)],
            }
        res["_mean_p_at_5"] = round(statistics.mean(v["p_at_5"] for k, v in res.items() if not k.startswith("_")), 3)
        out[vname] = res
    return out


# --------------------------------------------------------------------------------------------- worker
def worker(model):
    from fastembed import TextEmbedding

    rows, texts = load_corpus()
    out = {"model": model, "n_corpus": len(texts), "rss_baseline_mb": round(vm("VmRSS"), 1)}

    def make(threads):
        t = time.perf_counter()
        emb = TextEmbedding(model, threads=threads)
        return emb, time.perf_counter() - t

    def run(emb, txts, bs):
        list(emb.embed(txts[:bs], batch_size=bs))  # warm-up (ORT first-run allocations)
        t = time.perf_counter()
        v = np.array(list(emb.embed(txts, batch_size=bs)), dtype=np.float32)
        dt = time.perf_counter() - t
        return v, dt

    # 1) main pass: full corpus, threads=4, batch=64 -> vectors for retrieval + personas
    emb4, load4 = make(4)
    out["load_s"] = round(load4, 2)
    out["rss_after_load_mb"] = round(vm("VmRSS"), 1)
    out["max_tokens"] = emb4.model.tokenizer.truncation["max_length"]
    vpath = HERE / f"vectors_{slug(model)}.npy"
    if REUSE and vpath.exists():
        # The full 1,500-char pass for bge takes ~6-7 min; --reuse loads the vectors from an earlier run.
        vecs = np.load(vpath)
        out["full_t4_b64"] = {"n": len(texts), "reused_vectors": True}
    else:
        vecs, dt = run(emb4, texts, 64)
        out["full_t4_b64"] = {"n": len(texts), "s": round(dt, 2), "jobs_per_s": round(len(texts) / dt, 1)}
        np.save(vpath, vecs)
    out["dim"] = int(vecs.shape[1])
    out["rss_peak_after_full_mb"] = round(vm("VmHWM"), 1)

    # 2) single-query latency (resume embedding as at request time)
    lat = []
    for i in range(20):
        t = time.perf_counter()
        list(emb4.embed([PERSONAS["accountant"] + f" {i}"], batch_size=1))
        lat.append((time.perf_counter() - t) * 1000)
    out["single_text_embed_ms_median"] = round(statistics.median(lat[2:]), 1)

    # 3) persona retrieval
    out["personas"] = personas_eval(emb4, model, rows, vecs, "bge" in model)
    if model == PRIMARY:
        _, short = load_corpus(SHORT_CHARS)
        svecs, dt = run(emb4, short, 64)
        out["short_t4_b64"] = {"n": len(short), "chars": SHORT_CHARS, "s": round(dt, 2),
                               "jobs_per_s": round(len(short) / dt, 1)}
        out["personas_short_text"] = personas_eval(emb4, model, rows, svecs, False)


    # 4) thread / batch sweep on a subset (primary model only, to stay inside the time budget)
    if model == PRIMARY:
        sub = texts[:SUBSET]
        sweep = []
        by_len = sorted(sub, key=len)  # length-bucketing: less padding per batch
        for threads in (4, 2):
            emb, ld = (emb4, load4) if threads == 4 else make(threads)
            for bs in (16, 64):
                for sort in ((False, True) if (threads, bs) == (4, 16) else (False,)):
                    _, dt = run(emb, by_len if sort else sub, bs)
                    sweep.append({"threads": threads, "batch": bs, "length_sorted": sort, "n": len(sub),
                                  "s": round(dt, 2), "jobs_per_s": round(len(sub) / dt, 1), "load_s": round(ld, 2)})
        out["sweep"] = sweep
    out["rss_peak_mb"] = round(vm("VmHWM"), 1)
    out["ru_maxrss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    (HERE / f"worker_{slug(model)}.json").write_text(json.dumps(out, indent=2))
    print(json.dumps({k: v for k, v in out.items() if not k.startswith("personas")}, indent=1), flush=True)


# --------------------------------------------------------------------------------------------- search
def bench_search(vecs_2k, dim=384, n_big=100_000, k=10, n_q=200):
    rng = np.random.default_rng(0)

    def norm(a):
        return a / np.linalg.norm(a, axis=1, keepdims=True)

    def topk(mat, q):
        s = mat @ q
        idx = np.argpartition(-s, k)[:k]
        return idx[np.argsort(-s[idx])]

    out = {}
    m2k = norm(vecs_2k.astype(np.float32))
    big = norm(rng.standard_normal((n_big, dim), dtype=np.float32))
    for name, mat in (("2k_f32", m2k), ("20k_f32", big[:20_000]), ("100k_f32", big)):
        qs = norm(rng.standard_normal((n_q, dim), dtype=np.float32))
        lat = []
        for q in qs:
            t = time.perf_counter()
            topk(mat, q)
            lat.append((time.perf_counter() - t) * 1000)
        lat.sort()
        out[name] = {"rows": int(mat.shape[0]), "median_ms": round(statistics.median(lat), 3),
                     "p95_ms": round(lat[int(0.95 * len(lat))], 3), "matrix_mb": round(mat.nbytes / 2**20, 1)}
    # batched: 32 queries at once over 100k
    qs = norm(rng.standard_normal((32, dim), dtype=np.float32))
    t = time.perf_counter()
    for _ in range(10):
        s = qs @ big.T
        np.argpartition(-s, k, axis=1)[:, :k]
    out["100k_f32_batch32_per_query_ms"] = round((time.perf_counter() - t) * 1000 / 320, 3)
    out["numpy_threads_note"] = "numpy BLAS default threads (OpenBLAS), 4 cores"
    return out


def main():
    t0 = time.time()
    rows, texts = load_corpus()
    import fastembed
    import onnxruntime

    res = {
        "env": {"python": platform.python_version(), "machine": platform.machine(),
                "cpu_count": os.cpu_count(), "fastembed": fastembed.__version__,
                "onnxruntime": onnxruntime.__version__, "numpy": np.__version__,
                "nice": os.nice(0)},
        "corpus": {"n": len(rows), "desc_chars_embedded": DESC_CHARS,
                   "per_source": {}, "mean_text_chars": round(statistics.mean(len(t) for t in texts))},
        "models": {},
    }
    for r in rows:
        res["corpus"]["per_source"][r["src"]] = res["corpus"]["per_source"].get(r["src"], 0) + 1

    for model in MODELS:
        print(f"=== {model}", flush=True)
        subprocess.run([sys.executable, __file__, "--worker", model] + (["--reuse"] if REUSE else []), check=True)
        res["models"][model] = json.loads((HERE / f"worker_{slug(model)}.json").read_text())

    vecs = np.load(HERE / f"vectors_{slug(PRIMARY)}.npy")
    res["search"] = bench_search(vecs)
    res["memory_100k"] = {
        "float32_mb": round(100_000 * 384 * 4 / 2**20, 1),
        "float16_mb": round(100_000 * 384 * 2 / 2**20, 1),
        "int8_mb": round(100_000 * 384 / 2**20, 1),
    }
    p = res["models"][PRIMARY]
    est = {}
    for sw in p["sweep"]:
        key = f"bge_1500c_t{sw['threads']}_b{sw['batch']}" + ("_sorted" if sw["length_sorted"] else "")
        est[key] = round(50_000 / sw["jobs_per_s"] / 60, 1)
    est["bge_500c_t4_b64"] = round(50_000 / p["short_t4_b64"]["jobs_per_s"] / 60, 1)
    for mname, m in res["models"].items():
        if m["full_t4_b64"].get("jobs_per_s"):
            est[f"{slug(mname)}_full_t4_b64"] = round(50_000 / m["full_t4_b64"]["jobs_per_s"] / 60, 1)
    res["reembed_50k_estimate_min"] = est
    res["wall_s"] = round(time.time() - t0, 1)
    (HERE / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))

    # human-readable summary
    print("\n=== SUMMARY")
    for mname, m in res["models"].items():
        print(f"{mname}: load {m['load_s']}s, {m['full_t4_b64'].get('jobs_per_s', 'reused')} jobs/s (t4,b64), "
              f"peak RSS {m['rss_peak_mb']} MB, 1-text {m['single_text_embed_ms_median']} ms")
        pv = dict(m["personas"])
        if "personas_short_text" in m:
            pv["short_text_500c"] = m["personas_short_text"]["plain"]
        for v, pr in pv.items():
            print(f"  [{v}] mean p@5 {pr['_mean_p_at_5']}: " +
                  ", ".join(f"{k}={x['p_at_5']}" for k, x in pr.items() if not k.startswith("_")))
    if "sweep" in p:
        for s in p["sweep"]:
            print(f"  sweep t{s['threads']} b{s['batch']} sorted={s['length_sorted']}: {s['jobs_per_s']} jobs/s")
        print(f"  short 500c t4 b64: {p['short_t4_b64']['jobs_per_s']} jobs/s")
    print(json.dumps(res["search"], indent=1))
    print(json.dumps(res["reembed_50k_estimate_min"]), "wall", res["wall_s"], "s")


def rescore():
    """Re-apply RELEVANT to every stored top-5 in results.json (no re-embedding)."""
    path = HERE / "results.json"
    res = json.loads(path.read_text())

    def walk(node):
        if isinstance(node, dict):
            per = {k: v for k, v in node.items() if k in PERSONAS and isinstance(v, dict) and "top5" in v}
            for k, v in per.items():
                for t in v["top5"]:
                    t["relevant"] = bool(re.search(RELEVANT[k], t["title"], re.I))
                v["p_at_5"] = sum(t["relevant"] for t in v["top5"]) / 5
            if per:
                node["_mean_p_at_5"] = round(statistics.mean(v["p_at_5"] for v in per.values()), 3)
            for v in node.values():
                walk(v)

    walk(res)
    path.write_text(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    if "--rescore" in sys.argv:
        rescore()
    elif "--worker" in sys.argv:
        worker(sys.argv[sys.argv.index("--worker") + 1])
    else:
        main()
