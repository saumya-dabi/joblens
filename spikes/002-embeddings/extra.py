"""Spike 002 follow-up (re-runnable after bench.py): fixes for the 'company boilerplate' failure and
peak-RSS per batch size. Merges its output into results.json under "followup".

    nice -n 10 .venv/bin/python extra.py

1. title-only vectors and title/body score fusion (bge-small), evaluated on the same 6 personas.
2. peak RSS (VmHWM) of a fresh process embedding the 64 longest texts at batch 16 vs 64.
"""
import json
import re
import statistics
import subprocess
import sys
import time

from bench import HERE, PERSONAS, PRIMARY, RELEVANT, load_corpus, slug, vm  # sets cache env vars

import numpy as np


def rss_probe(bs):
    from fastembed import TextEmbedding
    _, texts = load_corpus()
    longest = sorted(texts, key=len)[-64:]
    emb = TextEmbedding(PRIMARY, threads=4)
    t = time.perf_counter()
    list(emb.embed(longest, batch_size=bs))
    print(json.dumps({"batch": bs, "n": 64, "s": round(time.perf_counter() - t, 2), "peak_rss_mb": round(vm("VmHWM"), 1)}))


def evaluate(rows, sims):
    res = {}
    for (pname, _), srow in zip(PERSONAS.items(), sims):
        top = np.argsort(-srow)[:5]
        hits = [bool(re.search(RELEVANT[pname], rows[i]["title"], re.I)) for i in top]
        res[pname] = {"p_at_5": sum(hits) / 5,
                      "top5": [{"title": rows[i]["title"], "company": rows[i]["company"],
                                "score": round(float(srow[i]), 3), "relevant": h} for i, h in zip(top, hits)]}
    res["_mean_p_at_5"] = round(statistics.mean(v["p_at_5"] for k, v in res.items() if not k.startswith("_")), 3)
    return res


def main():
    from fastembed import TextEmbedding
    rows, _ = load_corpus()
    emb = TextEmbedding(PRIMARY, threads=4)
    titles = [r["title"] for r in rows]
    t = time.perf_counter()
    tv = np.array(list(emb.embed(titles, batch_size=64)), dtype=np.float32)
    title_s = time.perf_counter() - t
    body = np.load(HERE / f"vectors_{slug(PRIMARY)}.npy")
    q = np.array(list(emb.embed(list(PERSONAS.values()), batch_size=8)), dtype=np.float32)

    def n(a):
        return a / np.linalg.norm(a, axis=1, keepdims=True)

    q, tv, body = n(q), n(tv), n(body)
    s_title, s_body = q @ tv.T, q @ body.T
    out = {"title_embed_jobs_per_s": round(len(titles) / title_s, 1),
           "title_only": evaluate(rows, s_title)}
    for w in (0.3, 0.5, 0.7):
        out[f"fusion_title{w}_body{round(1 - w, 1)}"] = evaluate(rows, w * s_title + (1 - w) * s_body)

    probes = []
    for bs in (16, 64):
        r = subprocess.run([sys.executable, __file__, "--rss", str(bs)], capture_output=True, text=True, check=True)
        probes.append(json.loads(r.stdout.strip().splitlines()[-1]))
    out["rss_by_batch_64_longest_texts"] = probes

    res = json.loads((HERE / "results.json").read_text())
    res["followup"] = out
    (HERE / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    print("title-only embed:", out["title_embed_jobs_per_s"], "jobs/s")
    for k, v in out.items():
        if isinstance(v, dict) and "_mean_p_at_5" in v:
            print(f"{k}: mean {v['_mean_p_at_5']} | " + ", ".join(f"{p}={x['p_at_5']}" for p, x in v.items() if not p.startswith("_")))
    print(json.dumps(probes))
    for p in ("ux_designer", "product_manager", "registered_nurse"):
        print(p, [t["title"][:50] for t in out["fusion_title0.5_body0.5"][p]["top5"]])


if __name__ == "__main__":
    if "--rss" in sys.argv:
        rss_probe(int(sys.argv[sys.argv.index("--rss") + 1]))
    else:
        main()
