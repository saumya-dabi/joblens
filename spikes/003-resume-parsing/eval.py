"""Evaluate rules / llm / hybrid resume parsers against gold labels (JobLens spike S3).

Usage:
  .venv/bin/python spikes/003-resume-parsing/eval.py           # offline: LLM answers come from cache/ only
  .venv/bin/python spikes/003-resume-parsing/eval.py --live    # call free LLMs for cache misses
  .venv/bin/python spikes/003-resume-parsing/eval.py -v        # also print per-resume failures
Writes results.json next to this file.
"""
from __future__ import annotations

import difflib
import json
import re
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from parse_llm import parse_text_llm
from parse_rules import canon_skill, extract_text, parse_text

AS_OF = (2026, 10)  # gold years were computed with "Present" = Oct 2026
SEN_WORDS = {"senior", "junior", "lead", "head", "principal", "staff", "chief", "intern", "associate"}


# --------------------------------------------------------------------------- normalisation / matching

def norm_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = t.replace("&", " and ")
    t = re.sub(r"\bsr\b\.?", "senior", t)
    t = re.sub(r"\bjr\b\.?", "junior", t)
    t = re.sub(r"\bmgr\b", "manager", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def title_match(a: str, b: str) -> bool:
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return False
    if na == nb or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9:
        return True
    ta, tb = set(na.split()), set(nb.split())
    if ta & SEN_WORDS != tb & SEN_WORDS:
        return False  # "Software Engineer" must not match "Senior Software Engineer"
    return (ta <= tb or tb <= ta) and len(ta & tb) / len(ta | tb) >= 0.5


def greedy_matches(pred: list[str], gold: list[str], eq) -> int:
    used, n = set(), 0
    for p in pred:
        for j, g in enumerate(gold):
            if j not in used and eq(p, g):
                used.add(j)
                n += 1
                break
    return n


def norm_skill(s: str) -> str:
    c = canon_skill(re.sub(r"\s*\([^)]*\)", "", s))  # "Accessibility (WCAG)" -> "Accessibility"
    return re.sub(r"[^a-z0-9+#/&]+", " ", c.lower()).strip()


def prf(tp: int, np_: int, ng: int) -> tuple[float, float, float]:
    p = tp / np_ if np_ else 0.0
    r = tp / ng if ng else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


# --------------------------------------------------------------------------- parsers under test

def primary_file(rid: str) -> Path:
    for ext in ("pdf", "docx", "txt"):
        p = HERE / "resumes" / f"{rid}.{ext}"
        if p.exists():
            return p
    raise FileNotFoundError(rid)


def hybrid(rules: dict, llm: dict | None) -> dict:
    """LLM first for semantic fields; deterministic for arithmetic/regex fields; rules if LLM missing."""
    if not llm:
        return dict(rules)
    out = dict(llm)
    out["titles"] = llm.get("titles") or rules["titles"]
    # date arithmetic: trust the deterministic merge when it found ranges, LLMs drift on month math
    # but if the LLM total is >1.5y away, the rules most likely missed an unsupported date format: take the LLM.
    ry, ly = float(rules["total_years_experience"] or 0), float(llm.get("total_years_experience") or 0)
    out["total_years_experience"] = ry if ry and abs(ry - ly) <= 1.5 else (ly or ry)
    seen, skills = set(), []
    for s in (llm.get("skills") or []) + rules["skills"]:
        k = norm_skill(s)
        if k not in seen:
            seen.add(k)
            skills.append(s)
    out["skills"] = skills
    out["email"] = rules["email"] or llm.get("email")
    out["links"] = rules["links"] or llm.get("links") or []
    return out


def metrics(name: str, pr: dict, golds: dict, lat: dict, failures: list | None) -> dict:
    tt = tp_ = tg = top = within = sk_tp = sk_p = sk_g = sen = em = n = 0
    yerr: list[float] = []
    ms: list[float] = []
    for rid, g in golds.items():
        p = pr.get(rid)
        if p is None:
            continue
        n += 1
        if rid in lat:
            ms.append(lat[rid])
        pt, gt = p.get("titles") or [], g["titles"]
        m = greedy_matches(pt, gt, title_match)
        tt, tp_, tg = tt + m, tp_ + len(pt), tg + len(gt)
        top += bool(pt) and title_match(pt[0], gt[0])
        py = float(p.get("total_years_experience") or 0)
        yerr.append(abs(py - g["total_years_experience"]))
        within += abs(py - g["total_years_experience"]) <= 1.0
        ps = {norm_skill(s) for s in p.get("skills") or []}
        gs = {norm_skill(s) for s in g["skills"]}
        sk_tp, sk_p, sk_g = sk_tp + len(ps & gs), sk_p + len(ps), sk_g + len(gs)
        sen += p.get("seniority") == g["seniority"]
        em += (p.get("email") or "").lower() == g["email"].lower()
        if failures is not None:
            tag = f"[{name}] {rid}"
            if m < max(len(pt), len(gt)):
                failures.append(f"{tag} titles: pred={pt} gold={gt}")
            if abs(py - g["total_years_experience"]) > 0.5:
                failures.append(f"{tag} years: pred={py} gold={g['total_years_experience']}")
            if p.get("seniority") != g["seniority"]:
                failures.append(f"{tag} seniority: pred={p.get('seniority')} gold={g['seniority']}")
            if ps - gs or gs - ps:
                failures.append(f"{tag} skills: extra={sorted(ps - gs)} missed={sorted(gs - ps)}")
    if n == 0:
        return {"n": 0}
    tp, tr, tf = prf(tt, tp_, tg)
    sp, sr, sf = prf(sk_tp, sk_p, sk_g)
    return {"n": n, "title_p": tp, "title_r": tr, "title_f1": tf, "top_title_acc": top / n,
            "years_mae": statistics.mean(yerr), "years_within_1y": within / n,
            "skills_p": sp, "skills_r": sr, "skills_f1": sf, "seniority_acc": sen / n, "email_exact": em / n,
            "ms_per_resume": statistics.mean(ms) if ms else None}


def run(live: bool, verbose: bool) -> dict:
    gold_files = sorted((HERE / "gold").glob("*.json"))
    preds: dict[str, dict[str, dict | None]] = {"rules": {}, "rules_txt": {}, "llm": {}, "hybrid": {}}
    lat: dict[str, list[float]] = {k: [] for k in preds}
    llm_meta = {}
    llm_lat: dict[str, float] = {}
    golds = {}
    for gf in gold_files:
        g = json.loads(gf.read_text(encoding="utf-8"))
        rid = g["id"]
        golds[rid] = g
        pf = primary_file(rid)
        t0 = time.perf_counter()
        text = extract_text(pf)
        r = parse_text(text, AS_OF)
        lat["rules"].append((time.perf_counter() - t0) * 1000)
        preds["rules"][rid] = r
        t0 = time.perf_counter()
        preds["rules_txt"][rid] = parse_text(extract_text(HERE / "resumes" / f"{rid}.txt"), AS_OF)
        lat["rules_txt"].append((time.perf_counter() - t0) * 1000)
        prof, meta = parse_text_llm(text, AS_OF, offline=not live)
        if prof is not None:
            llm_lat[rid] = float(meta["latency_ms"])
        llm_meta[rid] = {k: v for k, v in meta.items() if k != "errors"} | {"file": pf.name}
        preds["llm"][rid] = prof
        if prof is not None:
            lat["llm"].append(float(meta["latency_ms"]))
        preds["hybrid"][rid] = hybrid(r, prof)
        lat["hybrid"].append(lat["rules"][-1] + (float(meta["latency_ms"]) if prof is not None else 0.0))

    results = {}
    failures: list[str] = []
    splits = {"all": list(golds), "dev": [k for k, g in golds.items() if g.get("split", "dev") == "dev"],
              "holdout": [k for k, g in golds.items() if g.get("split") == "holdout"]}
    order = [(n, "all") for n in preds] + [(n, sp) for sp in ("dev", "holdout") for n in ("rules", "llm", "hybrid")]
    for name, split in order:
        r = metrics(name, preds[name], {k: golds[k] for k in splits[split]},
                    {k: v for k, v in zip(golds, lat[name])} if name != "llm" else llm_lat,
                    failures if split == "all" and name in ("rules", "llm") else None)
        results[name if split == "all" else f"{name}[{split}]"] = r
    return {"as_of": AS_OF, "n_resumes": len(golds), "results": results, "llm_meta": llm_meta,
            "failures": failures}


def print_table(out: dict) -> None:
    hdr = (f"{'parser':<17} {'n':>2} {'titleF1':>8} {'top1':>5} {'yrs<=1y':>8} {'yrsMAE':>7} {'skillP':>7} "
           f"{'skillR':>7} {'skillF1':>8} {'senAcc':>7} {'email':>6} {'ms/res':>9}")
    print(hdr)
    print("-" * len(hdr))
    for name, r in out["results"].items():
        if not r.get("n"):
            print(f"{name:<17}  0  (no data — LLM cache empty; run with --live)")
            continue
        ms = f"{r['ms_per_resume']:.1f}" if r["ms_per_resume"] is not None else "-"
        print(f"{name:<17} {r['n']:>2} {r['title_f1']:>8.2f} {r['top_title_acc']:>5.2f} {r['years_within_1y']:>8.2f} "
              f"{r['years_mae']:>7.2f} {r['skills_p']:>7.2f} {r['skills_r']:>7.2f} {r['skills_f1']:>8.2f} "
              f"{r['seniority_acc']:>7.2f} {r['email_exact']:>6.2f} {ms:>9}")
    provs = sorted({f"{m.get('provider')}/{m.get('model')}" for m in out["llm_meta"].values() if m.get("provider")})
    print(f"\nLLM provider(s): {', '.join(provs) or 'none (offline, no cache)'}; as_of={out['as_of']}; "
          f"rules=primary file (pdf>docx>txt), rules_txt=.txt twin; hybrid ms = rules + LLM call latency")


if __name__ == "__main__":
    out = run(live="--live" in sys.argv, verbose="-v" in sys.argv)
    print_table(out)
    if "-v" in sys.argv:
        print("\nFailures:")
        for f in out["failures"]:
            print("  " + f)
    (HERE / "results.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
