"""Production dedupe spot-check: sample merged jobs (>= 2 source badges) from the live index and show every badge
side by side, so a human can count false merges. Read-only on the database.

    .venv/bin/python evals/dedupe/prod_check.py [--db data/joblens.db] [--n 50] [--seed 11] [--offline] [--resample]

The index keeps one merged row per job, so each badge's own title/location/text is re-fetched from its source
(one request per posting or per board, 1 request/second per host, cached under evals/dedupe/.cache/prod_check/)
unless the badge already carries a `_badge` snapshot in job_sources.raw_json (stored since the P2 quality pass).
Half the sample is cross-source merges and half same-source merges (two postings on one board folded together),
because same-source merges dominate by count but cross-source ones are what the merge is for.
Writes evals/dedupe/prod_sample.jsonl (badges, is_duplicate re-run against the first badge with full text, and the
store's merge_veto verdict) and prints a report. An existing prod_sample.jsonl fixes the job ids (labels refer to
them); pass --resample for a fresh draw.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from joblens.ingest.base import get_connector  # noqa: E402
from joblens.ingest.dedupe import description_similarity, is_duplicate  # noqa: E402
from joblens.ingest.geo import parse_location  # noqa: E402
from joblens.ingest.http import PoliteClient  # noqa: E402
from joblens.ingest.normalize import clean_text, normalize  # noqa: E402
from joblens.ingest.store import _STRONG as STRONG  # noqa: E402
from joblens.ingest.store import _req_id, veto_reason  # noqa: E402

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache" / "prod_check"
NO_TEXT_AT_INGEST = {"smartrecruiters", "workday"}  # list APIs without descriptions
BOARD_SOURCES = {
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "recruitee",
}  # one request returns the whole board
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_OG = re.compile(r'<meta[^>]+property="og:(title|description)"[^>]+content="([^"]*)"', re.I)


def _cache_get(key: str):
    p = CACHE / (hashlib.sha1(key.encode()).hexdigest() + ".json")
    return json.loads(p.read_text()) if p.exists() else None


def _cache_put(key: str, value) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / (hashlib.sha1(key.encode()).hexdigest() + ".json")).write_text(json.dumps(value))


def _job_dict(job) -> dict:
    return {
        "title": job.title,
        "company_name": job.company_name,
        "location_raw": job.location_raw,
        "city": job.city,
        "region": job.region,
        "country_code": job.country_code,
        "requisition_id": (job.raw or {}).get("requisition_id") or (job.raw or {}).get("req_id"),
        "workplace": job.workplace,
        "canonical_url": job.canonical_url,
        "description_text": job.description_text,
        "how": "refetched (board)",
    }


def fetch_board(client: PoliteClient, source_id: str, target: str) -> dict:
    key = f"board:{source_id}:{target}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    res = get_connector(source_id).fetch(client, target)
    out = {}
    for raw in res.jobs:
        try:
            out[raw.external_id] = _job_dict(normalize(raw))
        except Exception:
            continue
    _cache_put(key, out)
    return out


def fetch_page(client: PoliteClient, url: str) -> dict:
    """Fallback for feeds and boards without a cheap per-posting API: the posting page's title/og tags."""
    key = f"page:{url}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    try:
        r = client.get(url)
    except Exception as exc:
        return {"title": None, "how": f"page fetch failed: {exc!r}"[:120]}
    if r.status_code != 200:
        out = {"title": None, "how": f"page HTTP {r.status_code}"}
    else:
        og = {k.lower(): html.unescape(v) for k, v in _OG.findall(r.text)}
        m = _TITLE.search(r.text)
        out = {
            "title": og.get("title") or (html.unescape(m.group(1)).strip() if m else None),
            "description_text": clean_text(og.get("description") or "") or None,
            "how": "page title",
        }
    _cache_put(key, out)
    return out


def fetch_smartrecruiters(client: PoliteClient, company: str, pid: str) -> dict:
    key = f"sr:{company}:{pid}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    r = client.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{pid}")
    if r.status_code != 200:
        out = {"title": None, "how": f"posting HTTP {r.status_code}"}
    else:
        p = r.json()
        loc = p.get("location") or {}
        secs = ((p.get("jobAd") or {}).get("sections")) or {}
        text = "\n".join(clean_text((s or {}).get("text")) for s in secs.values() if isinstance(s, dict))
        out = {
            "title": p.get("name"),
            "company_name": (p.get("company") or {}).get("name"),
            "location_raw": loc.get("fullLocation")
            or ", ".join(x for x in (loc.get("address"), loc.get("city"), loc.get("country")) if x),
            "address": loc.get("address"),
            "postal_code": loc.get("postalCode"),
            "ref_number": p.get("refNumber"),
            "description_text": text,
            "how": "refetched (posting)",
        }
    _cache_put(key, out)
    return out


def fetch_workday(client: PoliteClient, target: str, path: str) -> dict:
    key = f"wd:{target}:{path}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    tenant_wd, site = target.split("/", 1)
    tenant = tenant_wd.split(".")[0]
    url = f"https://{tenant_wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{path}"
    r = client.get(url, headers={"Accept": "application/json"})
    if r.status_code != 200:
        out = {"title": None, "how": f"cxs HTTP {r.status_code}"}
    else:
        info = (r.json() or {}).get("jobPostingInfo") or {}
        out = {
            "title": info.get("title"),
            "location_raw": " / ".join(
                x for x in [info.get("location"), *(info.get("additionalLocations") or [])] if x
            ),
            "req_id": info.get("jobReqId"),
            "description_text": clean_text(info.get("jobDescription")),
            "how": "refetched (cxs detail)",
        }
    _cache_put(key, out)
    return out


def with_location(v: dict, company: str) -> dict:
    """Badge view plus the parsed city/region/country and requisition id the store would have."""
    out = {**v, "company_name": v.get("company_name") or company}
    if v.get("source_id") in NO_TEXT_AT_INGEST:  # the store never sees these descriptions
        out["description_text"] = None
    if not out.get("region") and out.get("location_raw"):
        loc = parse_location(out["location_raw"])
        out.setdefault("city", loc.city)
        out["region"] = loc.region
        if not out.get("country_code"):
            out["country_code"] = loc.country_code
    out.setdefault("region", None)
    out.setdefault("country_code", None)
    req = v.get("ref_number") or v.get("req_id") or v.get("requisition_id")
    out["raw"] = {"req_id": req} if req else {}
    return out


def badge_view(client: PoliteClient | None, b: sqlite3.Row) -> dict:
    raw = {}
    if b["raw_json"]:
        try:
            raw = json.loads(b["raw_json"])
        except ValueError:
            raw = {}
    if isinstance(raw.get("_badge"), dict):
        return {**raw["_badge"], "how": "stored snapshot"}
    if client is None:
        return {"title": None, "how": "offline, no snapshot"}
    sid, ext = b["source_id"], b["external_id"]
    try:
        if sid in BOARD_SOURCES and ":" in ext:
            board = fetch_board(client, sid, ext.split(":", 1)[0])
            return board.get(ext) or {"title": None, "how": "gone from board"}
        if sid == "smartrecruiters" and ":" in ext:
            return fetch_smartrecruiters(client, *ext.split(":", 1))
        if sid == "workday" and ":" in ext:
            target, path = ext.split(":", 1)
            return fetch_workday(client, target, path)
        if b["source_url"]:
            return fetch_page(client, b["source_url"])
    except Exception as exc:
        return {"title": None, "how": f"fetch failed: {exc!r}"[:160]}
    return {"title": None, "how": "no url"}


def sample(conn: sqlite3.Connection, n: int, seed: int) -> list[int]:
    rows = conn.execute(
        "SELECT js.job_id, COUNT(*) AS badges, COUNT(DISTINCT js.source_id) AS sources FROM job_sources js"
        " JOIN jobs j ON j.id = js.job_id WHERE j.owner_user_id IS NULL GROUP BY js.job_id HAVING COUNT(*) >= 2"
    ).fetchall()
    cross = sorted(r["job_id"] for r in rows if r["sources"] >= 2)
    same = sorted(r["job_id"] for r in rows if r["sources"] == 1)
    rng = random.Random(seed)
    k_cross = min(len(cross), n // 2)
    picked = rng.sample(cross, k_cross) + rng.sample(same, min(len(same), n - k_cross))
    print(
        f"merged jobs: {len(rows)} ({len(cross)} cross-source, {len(same)} same-source); sampled {len(picked)}"
    )
    return picked


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "joblens.db"))
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--offline", action="store_true", help="use stored snapshots and the cache only")
    ap.add_argument("--resample", action="store_true", help="draw a new sample instead of re-using --out")
    ap.add_argument("--out", type=Path, default=HERE / "prod_sample.jsonl")
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    client = None if args.offline else PoliteClient(min_interval=1.0)
    records = []
    if args.out.exists() and not args.resample:  # the sample is frozen once labelled (PROD_CHECK.md)
        ids = [
            json.loads(line)["job_id"] for line in args.out.read_text(encoding="utf-8").splitlines() if line
        ]
        print(f"re-using the {len(ids)} job ids in {args.out.name} (--resample draws a new sample)")
    else:
        ids = sample(conn, args.n, args.seed)
    for i, job_id in enumerate(ids, 1):
        job = conn.execute(
            "SELECT id, title, company_name, location_raw, city, country_code, workplace, posted_at, closed_at"
            " FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        badges = conn.execute(
            "SELECT source_id, external_id, source_url, raw_json, first_seen_at, gone_at FROM job_sources"
            " WHERE job_id = ? ORDER BY first_seen_at, source_id, external_id",
            (job_id,),
        ).fetchall()
        views = []
        for b in badges:
            v = badge_view(client, b)
            v.update(source_id=b["source_id"], external_id=b["external_id"], source_url=b["source_url"])
            views.append(v)
        verdicts = []
        # Compare every badge with the first one that has its own full text (feeds often only have a page title).
        bi = next((k for k, v in enumerate(views) if len(v.get("description_text") or "") >= 500), 0)
        base = views[bi]
        for k, v in enumerate(views):
            if k == bi:
                continue
            if v.get("title") and base.get("title"):
                a, c = with_location(base, job["company_name"]), with_location(v, job["company_name"])
                dup, why = is_duplicate(c, a)
                sim = description_similarity(c, a)
                veto = None
                if dup and why not in STRONG:
                    same_board = c["source_id"] == a["source_id"]
                    veto = veto_reason(SimpleNamespace(**c), a, same_board, _req_id(a.get("raw")))
                verdicts.append(
                    {
                        "badge": k,
                        "dup": dup,
                        "why": why,
                        "text_sim": [round(x, 2) for x in sim] if sim else None,
                        "store_veto": veto,
                    }
                )
            else:
                verdicts.append({"badge": k, "dup": None, "why": "badge not re-fetchable"})
        kind = "cross" if len({b["source_id"] for b in badges}) >= 2 else "same"
        rec = {
            "n": i,
            "job_id": job_id,
            "kind": kind,
            "job": dict(job),
            "badges": views,
            "verdicts": verdicts,
        }
        records.append(rec)
        print(
            f"\n#{i} job {job_id} [{kind}] {job['title']!r} @ {job['company_name']} | {job['location_raw']}"
        )
        for v in views:
            desc = (v.get("description_text") or "").replace("\n", " ")
            extra = " ".join(
                f"{k}={v[k]}" for k in ("address", "postal_code", "ref_number", "req_id") if v.get(k)
            )
            print(
                f"   - {v['source_id']}:{v['external_id'][:70]} [{v.get('how')}]\n"
                f"       title={v.get('title')!r} loc={v.get('location_raw')!r} {extra}\n"
                f"       text[{len(desc)}]={desc[:140]!r}"
            )
        for vd in verdicts:
            print(f"   re-run is_duplicate: {vd}")
    if client:
        client.close()
    with args.out.open("w", encoding="utf-8") as f:
        for r in records:
            for v in r["badges"]:
                v["description_text"] = (v.get("description_text") or "")[:300]
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
