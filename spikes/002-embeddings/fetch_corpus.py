"""Fetch ~2,000 real public job postings from keyless APIs into corpus.jsonl.

Polite: UA 'JobLensBot/0.1', >=1 s between requests. Re-runnable; overwrites corpus.jsonl.
Usage: .venv/bin/python fetch_corpus.py [--target 2200]
"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "corpus.jsonl"
UA = "JobLensBot/0.1 (+https://getjoblens.vercel.app; spike 002-embeddings)"
TARGET = int(sys.argv[sys.argv.index("--target") + 1]) if "--target" in sys.argv else 2200
PER_SOURCE_CAP = 600
_last = [0.0]


def get(url):
    wait = 1.0 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        print(f"  ! {url}: {e}", flush=True)
        return None
    finally:
        _last[0] = time.time()


TAG = re.compile(r"<[^>]+>")
WS = re.compile(r"\s+")


def strip_html(s):
    if not s:
        return ""
    s = html.unescape(s)  # greenhouse double-escapes
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", " \n ", s)
    s = TAG.sub(" ", s)
    s = html.unescape(s)
    return WS.sub(" ", s).strip()


def remotive():
    d = get("https://remotive.com/api/remote-jobs")
    for j in (d or {}).get("jobs", []):
        yield dict(src="remotive", id=j.get("id"), title=j.get("title"), company=j.get("company_name"),
                   location=j.get("candidate_required_location"), category=j.get("category"),
                   desc=strip_html(j.get("description")))


def arbeitnow(pages=12):
    for p in range(1, pages + 1):
        d = get(f"https://www.arbeitnow.com/api/job-board-api?page={p}")
        rows = (d or {}).get("data", [])
        if not rows:
            break
        for j in rows:
            yield dict(src="arbeitnow", id=j.get("slug"), title=j.get("title"), company=j.get("company_name"),
                       location=j.get("location"), category=",".join(j.get("tags") or []),
                       desc=strip_html(j.get("description")))


def remoteok():
    d = get("https://remoteok.com/api")
    for j in (d or [])[1:]:
        yield dict(src="remoteok", id=j.get("id"), title=j.get("position"), company=j.get("company"),
                   location=j.get("location"), category=",".join(j.get("tags") or []),
                   desc=strip_html(j.get("description")))


def greenhouse(board):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
    for j in (d or {}).get("jobs", []):
        yield dict(src=f"greenhouse:{board}", id=j.get("id"), title=j.get("title"), company=board,
                   location=(j.get("location") or {}).get("name"),
                   category=",".join(x.get("name", "") for x in (j.get("departments") or [])),
                   desc=strip_html(j.get("content")))


def lever(company):
    d = get(f"https://api.lever.co/v0/postings/{company}?mode=json")
    for j in d or []:
        desc = (j.get("descriptionPlain") or strip_html(j.get("description"))) + " " + " ".join(
            (x.get("text", "") + " " + strip_html(x.get("content"))) for x in (j.get("lists") or []))
        yield dict(src=f"lever:{company}", id=j.get("id"), title=j.get("text"), company=company,
                   location=(j.get("categories") or {}).get("location"),
                   category=(j.get("categories") or {}).get("team"), desc=WS.sub(" ", desc).strip())


def main():
    # Mix of sources so the corpus spans tech, nursing, finance, sales, design, ops.
    # arbeitnow (EU, much of it German) goes last and only fills up to TARGET; each source capped
    # at PER_SOURCE_CAP so no single board dominates the nearest-neighbour results.
    sources = [remotive, remoteok,
               lambda: greenhouse("stripe"), lambda: greenhouse("airbnb"), lambda: lever("spotify"),
               lambda: greenhouse("gitlab"), lambda: greenhouse("doordash"), lambda: greenhouse("oscar"),
               lambda: lever("includedhealth"), lambda: lever("palantir"), arbeitnow]
    seen, rows, per = set(), [], {}
    for fn in sources:
        if len(rows) >= TARGET:
            break
        n0 = len(rows)
        for r in fn():
            if len(rows) - n0 >= PER_SOURCE_CAP or len(rows) >= TARGET:
                break
            r["desc"] = r["desc"][:2500]  # bench only embeds the first ~1,500 chars
            if not r["title"] or len(r["desc"]) < 200:
                continue
            key = (r["title"].strip().lower(), (r["company"] or "").strip().lower(), r["desc"][:200])
            if key in seen:
                continue
            seen.add(key)
            rows.append(r)
        name = rows[-1]["src"] if len(rows) > n0 else getattr(fn, "__name__", "?")
        per[name] = len(rows) - n0
        print(f"{name}: +{len(rows) - n0} (total {len(rows)})", flush=True)
    with OUT.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps({"total": len(rows), "per_source": per, "bytes": OUT.stat().st_size}))


if __name__ == "__main__":
    main()
