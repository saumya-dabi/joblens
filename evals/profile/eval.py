"""P3 resume-parsing eval: rules-only (LLM disabled) and hybrid (rules + LLM, DR-011 merge) against gold labels.

Golden set: r01..r10 (the spike S3 resumes, labels unchanged). P3 hold-outs: r11 (German CV, DOCX) and r12
(timeline layout with a career break, PDF), reported separately. Every resume is FICTIONAL.

Usage:
  .venv/bin/python evals/profile/eval.py            # offline: LLM answers come only from evals/profile/cache/
  .venv/bin/python evals/profile/eval.py --live     # call the free LLM chain for cache misses, then save them
  .venv/bin/python evals/profile/eval.py -v         # also print per-resume differences
  .venv/bin/python evals/profile/eval.py --markdown # print the REPORT.md tables
Writes evals/profile/results.json.
"""

from __future__ import annotations

import difflib
import io
import json
import re
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from joblens.db import connect, migrate  # noqa: E402
from joblens.llm import LLMClient  # noqa: E402
from joblens.profile.extract import UnsupportedScan, extract_text  # noqa: E402
from joblens.profile.llm_parse import parse_with_llm  # noqa: E402
from joblens.profile.merge import merge  # noqa: E402
from joblens.profile.rules import canon_skill, parse_text  # noqa: E402

AS_OF = (2026, 10)  # gold years were computed with "Present" = Oct 2026
CACHE_DIR = HERE / "cache"
SEN_WORDS = {"senior", "junior", "lead", "head", "principal", "staff", "chief", "intern", "associate"}
GOLDEN = "golden10"
HOLDOUT = "p3_holdout"


# --------------------------------------------------------------------------- matching (ported from the spike)


def norm_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = t.replace("&", " and ")
    t = re.sub(r"\bsr\b\.?", "senior", t)
    t = re.sub(r"\bjr\b\.?", "junior", t)
    t = re.sub(r"\bmgr\b", "manager", t)
    t = re.sub(r"[^\w ]+", " ", t)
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
    c = canon_skill(re.sub(r"\s*\([^)]*\)", "", s))
    return re.sub(r"[^\w+#/&]+", " ", c.lower()).strip()


def loc_key(loc: str) -> str:
    """A location's city, folded and alias-resolved ("Bangalore, India" = "Bengaluru"; "Montréal" = "Montreal")."""
    from joblens.ingest.geo_data import CITY_ALIASES, fold

    key = fold(loc.split(",")[0])
    return fold(CITY_ALIASES[key][1]) if key in CITY_ALIASES else key


def prf(tp: int, np_: int, ng: int) -> tuple[float, float, float]:
    p = tp / np_ if np_ else 0.0
    r = tp / ng if ng else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def metrics(preds: dict[str, dict | None], golds: dict[str, dict], lat: dict[str, float]) -> dict:
    tt = tp_ = tg = top = within = sk_tp = sk_p = sk_g = sen = n = lc_tp = lc_p = lc_g = 0
    yerr: list[float] = []
    for rid, g in golds.items():
        p = preds.get(rid)
        if p is None:
            continue
        n += 1
        pt, gt = p.get("titles") or [], g["titles"]
        m = greedy_matches(pt, gt, title_match)
        tt, tp_, tg = tt + m, tp_ + len(pt), tg + len(gt)
        top += bool(pt) and title_match(pt[0], gt[0])
        py = float(p.get("total_years") or 0)
        err = abs(py - g["total_years_experience"])
        yerr.append(err)
        within += err <= 1.0 + 1e-9
        ps = {norm_skill(s) for s in p.get("skills") or []}
        gs = {norm_skill(s) for s in g["skills"]}
        sk_tp, sk_p, sk_g = sk_tp + len(ps & gs), sk_p + len(ps), sk_g + len(gs)
        sen += p.get("seniority") == g["seniority"]
        pl = {loc_key(x) for x in p.get("locations") or []} - {""}
        gl = {loc_key(x) for x in g.get("locations") or []} - {""}
        lc_tp, lc_p, lc_g = lc_tp + len(pl & gl), lc_p + len(pl), lc_g + len(gl)
    if n == 0:
        return {"n": 0}
    _, _, tf = prf(tt, tp_, tg)
    sp, sr, sf = prf(sk_tp, sk_p, sk_g)
    lp, lr, lf = prf(lc_tp, lc_p, lc_g)
    ms = [lat[k] for k in golds if k in lat]
    return {
        "n": n,
        "title_f1": round(tf, 3),
        "top_title_acc": round(top / n, 3),
        "years_within_1y": round(within / n, 3),
        "years_mae": round(statistics.mean(yerr), 2),
        "skills_p": round(sp, 3),
        "skills_r": round(sr, 3),
        "skills_f1": round(sf, 3),
        "seniority_acc": round(sen / n, 3),
        "locations_p": round(lp, 3),
        "locations_r": round(lr, 3),
        "locations_f1": round(lf, 3),
        "ms_per_resume": round(statistics.mean(ms), 1) if ms else None,
    }


def differences(rid: str, p: dict, g: dict) -> list[str]:
    out = []
    pt, gt = p.get("titles") or [], g["titles"]
    if greedy_matches(pt, gt, title_match) < max(len(pt), len(gt)):
        out.append(f"{rid} titles: pred={pt} gold={gt}")
    if abs(float(p.get("total_years") or 0) - g["total_years_experience"]) > 0.5:
        out.append(f"{rid} years: pred={p.get('total_years')} gold={g['total_years_experience']}")
    if p.get("seniority") != g["seniority"]:
        out.append(f"{rid} seniority: pred={p.get('seniority')} gold={g['seniority']}")
    ps = {norm_skill(s) for s in p.get("skills") or []}
    gs = {norm_skill(s) for s in g["skills"]}
    if ps != gs:
        out.append(f"{rid} skills: extra={sorted(ps - gs)} missed={sorted(gs - ps)}")
    pl = {loc_key(x) for x in p.get("locations") or []}
    gl = {loc_key(x) for x in g.get("locations") or []}
    if pl != gl:
        out.append(f"{rid} locations: extra={sorted(pl - gl)} missed={sorted(gl - pl)}")
    return out


# --------------------------------------------------------------------------- LLM cache <-> files


def load_cache(conn) -> dict[str, int | None]:
    """Load committed LLM answers into the in-memory llm_cache. Returns key -> original call latency (ms)."""
    latency: dict[str, int | None] = {}
    for f in sorted(CACHE_DIR.glob("*.json")):
        c = json.loads(f.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR REPLACE INTO llm_cache(key, model, response, kind) VALUES (?, ?, ?, ?)",
            (c["key"], c["model"], c["response"], c.get("kind", "profile")),
        )
        latency[c["key"]] = c.get("latency_ms")
    return latency


def save_cache(conn, latency: dict[str, int]) -> int:
    CACHE_DIR.mkdir(exist_ok=True)
    n = 0
    for key, model, response, kind in conn.execute("SELECT key, model, response, kind FROM llm_cache"):
        f = CACHE_DIR / f"{key[:16]}.json"
        if not f.exists():
            rec = {
                "key": key,
                "model": model,
                "kind": kind,
                "latency_ms": latency.get(key),
                "response": response,
            }
            f.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            n += 1
    return n


# --------------------------------------------------------------------------- run


def primary_file(rid: str) -> Path:
    for ext in ("pdf", "docx", "txt"):
        p = HERE / "resumes" / f"{rid}.{ext}"
        if p.exists():
            return p
    raise FileNotFoundError(rid)


def scanned_pdf_bytes() -> bytes:
    """An image-only PDF (a 'scan'), generated in memory: it must be rejected with UnsupportedScan."""
    from fpdf import FPDF
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (600, 800), "white")
    ImageDraw.Draw(img).text((40, 40), "FICTIONAL scanned resume - Jane Example - Nurse", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.image(io.BytesIO(buf.getvalue()), x=10, y=10, w=180)
    return bytes(pdf.output())


def run(live: bool) -> dict:
    golds = {}
    for gf in sorted((HERE / "gold").glob("*.json")):
        g = json.loads(gf.read_text(encoding="utf-8"))
        golds[g["id"]] = g
    conn = connect(":memory:")
    migrate(conn)
    cached_latency = load_cache(conn)
    new_latency: dict[str, int] = {}
    client = LLMClient(offline=not live)
    preds: dict[str, dict[str, dict | None]] = {"rules": {}, "rules_txt": {}, "llm": {}, "hybrid": {}}
    lat: dict[str, dict[str, float]] = {k: {} for k in preds}
    meta: dict[str, dict] = {}
    for rid in golds:
        pf = primary_file(rid)
        t0 = time.perf_counter()
        text = extract_text(pf.read_bytes()).text
        rules = parse_text(text, AS_OF)
        lat["rules"][rid] = (time.perf_counter() - t0) * 1000
        preds["rules"][rid] = rules.model_dump()
        t0 = time.perf_counter()
        txt = (HERE / "resumes" / f"{rid}.txt").read_bytes()
        preds["rules_txt"][rid] = parse_text(extract_text(txt).text, AS_OF).model_dump()
        lat["rules_txt"][rid] = (time.perf_counter() - t0) * 1000
        llm_profile, m = parse_with_llm(text, client, conn=conn, as_of=AS_OF)
        if m.get("cached"):  # report the original call latency recorded with the cached answer
            m["latency_ms"] = cached_latency.get(m["cache_key"])
        elif m.get("cache_key"):
            new_latency[m["cache_key"]] = m["latency_ms"]
        meta[rid] = {k: v for k, v in m.items() if k != "cache_key"} | {"file": pf.name}
        if llm_profile is not None:
            preds["llm"][rid] = llm_profile.model_dump()
            if m.get("latency_ms") is not None:
                lat["llm"][rid] = float(m["latency_ms"])
                lat["hybrid"][rid] = lat["rules"][rid] + float(m["latency_ms"])
        else:
            lat["hybrid"][rid] = lat["rules"][rid]
        preds["hybrid"][rid] = merge(rules, llm_profile, text).model_dump()
    saved = save_cache(conn, new_latency) if live else 0

    try:
        extract_text(scanned_pdf_bytes())
        scan = "NOT rejected"
    except UnsupportedScan:
        scan = "rejected with UnsupportedScan (asks for DOCX/TXT)"

    splits = {
        GOLDEN: {k: g for k, g in golds.items() if g.get("split") in ("dev", "holdout")},
        HOLDOUT: {k: g for k, g in golds.items() if g.get("split") == HOLDOUT},
    }
    results = {}
    for split, gs in splits.items():
        for name in preds:
            results[f"{name}[{split}]"] = metrics(preds[name], gs, lat[name])
    diffs = {
        name: [
            d
            for rid, g in golds.items()
            if preds[name].get(rid)
            for d in differences(rid, preds[name][rid], g)
        ]
        for name in ("rules", "hybrid", "llm")
    }
    return {
        "as_of": AS_OF,
        "n_resumes": len(golds),
        "llm_cache_entries_loaded": len(cached_latency),
        "llm_cache_entries_saved": saved,
        "scanned_pdf": scan,
        "results": results,
        "llm_meta": meta,
        "differences": diffs,
        "predictions": preds,
    }


def print_table(out: dict) -> None:
    hdr = (
        f"{'parser[split]':<24} {'n':>2} {'titleF1':>8} {'top1':>5} {'yrs<=1y':>8} {'yrsMAE':>7} {'skillP':>7} "
        f"{'skillR':>7} {'skillF1':>8} {'senAcc':>7} {'locF1':>6} {'ms/res':>9}"
    )
    print(hdr)
    print("-" * len(hdr))
    for name, r in out["results"].items():
        if not r.get("n"):
            print(f"{name:<24}  0  (no data: LLM cache empty; run with --live)")
            continue
        ms = f"{r['ms_per_resume']:.1f}" if r["ms_per_resume"] is not None else "-"
        print(
            f"{name:<24} {r['n']:>2} {r['title_f1']:>8.2f} {r['top_title_acc']:>5.2f} {r['years_within_1y']:>8.2f} "
            f"{r['years_mae']:>7.2f} {r['skills_p']:>7.2f} {r['skills_r']:>7.2f} {r['skills_f1']:>8.2f} "
            f"{r['seniority_acc']:>7.2f} {r.get('locations_f1', 0):>6.2f} {ms:>9}"
        )
    models = sorted({m["model"] for m in out["llm_meta"].values() if m.get("model")})
    print(f"\nLLM model(s): {', '.join(models) or 'none'}; scanned PDF: {out['scanned_pdf']}")


def print_markdown(out: dict) -> None:
    print(
        "| parser | set | n | title F1 | top-1 title | years within 1y (MAE) | skills P / R / F1 | seniority |"
        " locations P / R / F1 | ms |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    for name, r in out["results"].items():
        if not r.get("n"):
            continue
        parser, split = name.split("[")
        ms = f"{r['ms_per_resume']:,.0f}" if r["ms_per_resume"] is not None else "-"
        print(
            f"| {parser} | {split.rstrip(']')} | {r['n']} | {r['title_f1']:.2f} | {r['top_title_acc']:.2f} | "
            f"{r['years_within_1y']:.2f} ({r['years_mae']:.2f}) | {r['skills_p']:.2f} / {r['skills_r']:.2f} / "
            f"{r['skills_f1']:.2f} | {r['seniority_acc']:.2f} | {r['locations_p']:.2f} / {r['locations_r']:.2f} / "
            f"{r['locations_f1']:.2f} | {ms} |"
        )


if __name__ == "__main__":
    result = run(live="--live" in sys.argv)
    print_table(result)
    if "--markdown" in sys.argv:
        print()
        print_markdown(result)
    if "-v" in sys.argv:
        for name, ds in result["differences"].items():
            print(f"\nDifferences [{name}]:")
            for d in ds:
                print("  " + d)
    out_path = HERE / ("results_frozen.json" if "--frozen" in sys.argv else "results.json")
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
