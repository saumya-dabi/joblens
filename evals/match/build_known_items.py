"""Build the P4 known-item retrieval set: real visible jobs, one synthetic fictional resume each, hard negatives.

    .venv/bin/python evals/match/build_known_items.py select      # pick target jobs -> known_items.jsonl
    .venv/bin/python evals/match/build_known_items.py resumes     # write resumes/<pid>.txt (free LLM pool)
    .venv/bin/python evals/match/build_known_items.py negatives   # add hard negatives + dealbreakers
    .venv/bin/python evals/match/build_known_items.py check       # leakage, parser and constraint checks

The live DB is opened read-only. `select` is deterministic for a given DB state (seeded); re-running it
overwrites known_items.jsonl, so it refuses when the file exists unless --force. `resumes` only fills missing
resumes (pass --redo pid,pid to regenerate). LLM answers are kept in resumes/<pid>.json so the text can be
re-rendered offline; the LLM is never given a DB connection (no cache writes to the live DB).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from constraints import SENIORITY_ORDER, check_job, dealbreaker_hits, load_jobs  # noqa: E402

ITEMS = HERE / "known_items.jsonl"
RESUMES = HERE / "resumes"
HEADER = "FICTIONAL PERSONA — synthetic test data"
ATS = ("greenhouse", "ashby", "lever", "workable", "smartrecruiters", "workday", "recruitee")

FAMILIES: dict[str, str] = {
    "software_engineering": r"\b(software|backend|back-end|frontend|front-end|full[- ]?stack|ios|android|devops|site reliability|platform) (engineer|developer)\b",
    "data_ml": r"\b(data scientist|data engineer|machine learning engineer|ml engineer|data analyst|analytics engineer)\b",
    "product_management": r"\bproduct manager\b|\bproduct owner\b",
    "design": r"\b(ux|ui|product|visual|graphic|interaction|ux/ui|ui/ux) designer\b",
    "marketing": r"\b(marketing manager|content marketing|growth marketing|seo|brand manager|marketing specialist|performance marketing|product marketing)\b",
    "sales": r"\b(account executive|sales manager|business development|sales representative|account manager)\b",
    "finance_accounting": r"\b(accountant|financial analyst|financial controller|fp&a|accounts payable|tax manager|auditor)\b",
    "healthcare_nursing": r"\b(registered nurse|nurse practitioner|pharmacist|physical therapist|medical assistant|occupational therapist|nurse)\b",
    "education": r"\b(teacher|instructor|lecturer|professor|tutor)\b",
    "legal": r"\b(counsel|attorney|lawyer|paralegal|legal operations|solicitor)\b",
    "operations_supply_chain": r"\b(supply chain|logistics|procurement|buyer|warehouse|operations manager|demand planner|supply planner)\b",
    "customer_support": r"\b(customer support|customer success manager|support specialist|customer service|technical support)\b",
    "hr_recruiting": r"\b(recruiter|talent acquisition|hr business partner|people partner|human resources|hr generalist)\b",
    "hospitality_retail": r"\b(store manager|restaurant|chef|barista|hotel|retail|sales associate|front desk|guest)\b",
    "manufacturing_engineering": r"\b(mechanical engineer|manufacturing engineer|process engineer|quality engineer|electrical engineer|maintenance technician|controls engineer)\b",
    "government_public_sector": r"\b(policy|public sector|government|civil service|public affairs|program analyst)\b",
}
# (country or REMOTE) slots per family; ~70 pairs so stale targets still leave >= 60.
PLAN: dict[str, list[str]] = {
    "software_engineering": ["US", "GB", "IN", "DE", "REMOTE", "CA"],
    "data_ml": ["US", "GB", "DE", "IN", "REMOTE"],
    "product_management": ["US", "GB", "DE", "SG", "REMOTE"],
    "design": ["US", "GB", "NL", "REMOTE"],
    "marketing": ["US", "DE", "GB", "AU", "REMOTE"],
    "sales": ["US", "GB", "DE", "FR", "SG", "AU"],
    "finance_accounting": ["US", "GB", "IN", "NL"],
    "healthcare_nursing": ["US", "US", "US", "GB"],
    "education": ["US", "US", "AU", "REMOTE"],
    "legal": ["US", "GB", "CA", "REMOTE"],
    "operations_supply_chain": ["US", "DE", "GB", "CA"],
    "customer_support": ["US", "IN", "GB", "AU"],
    "hr_recruiting": ["US", "DE", "GB", "CA"],
    "hospitality_retail": ["US", "GB", "CA", "FR"],
    "manufacturing_engineering": ["US", "US", "GB", "DE"],
    "government_public_sector": ["US", "REMOTE", "GB"],
}
# Staffing marketplaces / reposters: their postings are re-listed copies, not good known items.
COMPANY_BLOCK = re.compile(
    r"jobgether|crossing hurdles|mercor|turing|alignerr|dataannotation|outlier|braintrust|toptal|"
    r"recruit|staffing|talent|jobs via|hiring|careers|anywhere|remote ?(ok|co)|lensa|dice|ivc|evidensia",
    re.I,
)
# Job ids dropped on manual review of the 2026-10-29 selection (off-family titles: gap-year scheme, fractional
# designer, teacher/driver, facilities support, FX sales, AI-training freelance).
REVIEW_EXCLUDE = (279894, 140560, 65290, 153154, 63600, 108923, 136596)
SENIORITY_CYCLE = ("mid", "senior", "junior", "lead", "senior", "mid")
NEIGHBOUR = {
    "intern": ["intern", "junior"],
    "junior": ["junior", "mid"],
    "mid": ["mid", "senior"],
    "senior": ["senior", "lead"],
    "lead": ["senior", "lead"],
    "executive": ["lead", "executive"],
}
COUNTRY_NAME = {
    "US": "USA", "GB": "United Kingdom", "DE": "Germany", "IN": "India", "CA": "Canada", "FR": "France",
    "NL": "Netherlands", "SG": "Singapore", "AU": "Australia", "IE": "Ireland", "ES": "Spain", "PL": "Poland",
    "CH": "Switzerland", "SE": "Sweden", "AT": "Austria", "BE": "Belgium", "PT": "Portugal", "IT": "Italy",
    "MX": "Mexico", "BR": "Brazil", "JP": "Japan", "NZ": "New Zealand", "AE": "UAE",
}  # fmt: skip
CAPITAL = {
    "US": "Chicago, IL", "GB": "London", "DE": "Berlin", "IN": "Bengaluru", "CA": "Toronto, ON", "FR": "Paris",
    "NL": "Amsterdam", "SG": "Singapore", "AU": "Sydney", "IE": "Dublin", "ES": "Madrid", "SE": "Stockholm",
    "PH": "Manila", "CO": "Bogota", "PL": "Warsaw", "PT": "Lisbon", "MX": "Mexico City", "BR": "Sao Paulo",
}  # fmt: skip
COUNTRY_NAME.update({"PH": "Philippines", "CO": "Colombia", "SE": "Sweden"})
_EN = re.compile(r"\b(the|and|you|with|our|for|will|your|are|we|to|of)\b", re.I)


def ro_conn() -> sqlite3.Connection:
    os.environ.pop("JOBLENS_DB_PATH", None)
    return sqlite3.connect(f"file:{ROOT / 'data' / 'joblens.db'}?mode=ro", uri=True)


def load_items(path: Path = ITEMS) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]


def save_items(items: list[dict], path: Path = ITEMS) -> None:
    path.write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))


def english(text: str) -> bool:
    words = re.findall(r"[A-Za-z]+", text[:3000])
    return len(words) > 100 and len(_EN.findall(text[:3000])) / len(words) > 0.08


# --------------------------------------------------------------------------- select


def candidates(conn: sqlite3.Connection) -> list[dict]:
    q = """
    SELECT v.id, v.fingerprint, v.canonical_url, v.title, v.company_name, v.location_raw, v.city, v.region,
           v.country_code, v.workplace, v.employment_type, v.seniority, v.posted_at, v.description_text,
           (SELECT group_concat(js.source_id || '|' || js.external_id, '\n') FROM job_sources js
             WHERE js.job_id = v.id AND js.gone_at IS NULL) AS srcs
    FROM visible_jobs v
    WHERE v.posted_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-20 days')
      AND v.posted_at <= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 days')
      AND length(v.description_text) >= 1200 AND v.owner_user_id IS NULL
    """
    cur = conn.execute(q)
    cols = [d[0] for d in cur.description]
    out = []
    for row in cur:
        d = dict(zip(cols, row, strict=True))
        srcs = [s.split("|", 1) for s in (d.pop("srcs") or "").split("\n") if "|" in s]
        if not srcs or not all(s[0] in ATS for s in srcs):
            continue
        d["sources"] = srcs
        out.append(d)
    return out


# Titles that match a family regex but belong elsewhere (veterinary nurse, fitness instructor, ERP consultant...).
FAMILY_EXCLUDE: dict[str, str] = {
    "healthcare_nursing": r"veterinar|animal",
    "education": r"fitness|swim|yoga|driving|exercise|leisure|gym",
    "operations_supply_chain": r"revenue|sales op|customer success|marketing|strategy|fitness",
    "marketing": r"administrative|assistant",
    "hospitality_retail": r"erp|finance|engineer|analyst|software|consultant|marketing|surgery|medical|clinic|dental",
    "government_public_sector": r"solutions architect|account|sales|engineer",
    "manufacturing_engineering": r"housing|property|residential|apartment",
    "product_management": r"assistant|bilingual",
}


def family_of(title: str) -> str | None:
    t = title.lower()
    for fam, rx in FAMILIES.items():
        if re.search(rx, t):
            if fam in FAMILY_EXCLUDE and re.search(FAMILY_EXCLUDE[fam], t):
                return None
            return fam
    return None


def usable(d: dict) -> bool:
    t = d["title"]
    if len(t) > 80 or t.isupper() or COMPANY_BLOCK.search(d["company_name"] or ""):
        return False
    if d["employment_type"] in ("internship", "temporary") or d["seniority"] in (None, "unknown", "intern"):
        return False
    if d["workplace"] not in ("onsite", "hybrid", "remote"):
        return False
    if d["workplace"] != "remote" and not d["country_code"]:
        return False
    if re.search(r"\b(m/w/d|w/m/d|f/m/d|h/f|f/h)\b|[|#]|\d{4,}|freelance|ai training|ai tutor", t, re.I):
        return False
    return english(d["description_text"] or "")


def cmd_select(args: argparse.Namespace) -> None:
    if ITEMS.exists() and not args.force:
        sys.exit(f"{ITEMS} exists; pass --force to overwrite (this drops resumes' pairing)")
    conn = ro_conn()
    rng = random.Random(args.seed)
    pool: dict[str, list[dict]] = {f: [] for f in FAMILIES}
    for d in candidates(conn):
        fam = family_of(d["title"])
        if fam and usable(d):
            pool[fam].append(d)
    for f in pool:
        pool[f].sort(key=lambda d: d["id"])
        rng.shuffle(pool[f])
    exclude = set(REVIEW_EXCLUDE) | {int(x) for x in (args.exclude or "").split(",") if x}
    used_companies: set[str] = set()
    items: list[dict] = []
    k = 0
    for fi, (fam, slots) in enumerate(PLAN.items()):
        for si, slot in enumerate(slots):
            want = SENIORITY_CYCLE[(fi + si) % len(SENIORITY_CYCLE)]
            best = None
            for d in pool[fam]:
                if d["id"] in exclude or (d["company_name"] or "").lower() in used_companies:
                    continue
                ok = (
                    d["workplace"] == "remote"
                    if slot == "REMOTE"
                    else (d["country_code"] == slot and d["workplace"] != "remote")
                )
                if not ok:
                    continue
                if d["seniority"] == want:
                    best = d
                    break
                best = best or d
            if best is None:
                print(f"!! no candidate for {fam}/{slot}")
                continue
            used_companies.add((best["company_name"] or "").lower())
            k += 1
            items.append(make_item(k, fam, best, remote_strict=(k % 2 == 0)))
    save_items(items)
    print(f"selected {len(items)} items -> {ITEMS}")
    for it in items:
        print(f"{it['pid']} {it['industry']:<26} {it['country'] or '-':<3} {it['workplace']:<7} "
              f"{it['seniority']:<9} {it['title'][:60]} @ {it['company']}")  # fmt: skip


def make_item(k: int, fam: str, d: dict, remote_strict: bool) -> dict:
    remote = d["workplace"] == "remote"
    home = d["country_code"] or "US"
    jt = ["full_time"]
    if d["employment_type"] in ("part_time", "contract"):
        jt.append(d["employment_type"])
    prefs = {
        "countries": [home],
        "remote_ok": True if remote else not remote_strict,
        "seniority": NEIGHBOUR[d["seniority"]],
        "job_types": jt,
        "dealbreakers": [],
    }
    city = d["city"] if d["city"] and d["country_code"] and not remote else None
    return {
        "pid": f"p{k:03d}",
        "industry": fam,
        "job_id": d["id"],
        "fingerprint": d["fingerprint"],
        "canonical_url": d["canonical_url"],
        "sources": d["sources"],
        "title": d["title"],
        "company": d["company_name"],
        "location_raw": d["location_raw"],
        "city": city,
        "region": d["region"],
        "country": d["country_code"],
        "workplace": d["workplace"],
        "seniority": d["seniority"],
        "employment_type": d["employment_type"],
        "posted_at": d["posted_at"],
        "prefs": prefs,
        "resume": f"resumes/{k:03d}_{fam}.txt",
        "hard_negatives": [],
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# --------------------------------------------------------------------------- resumes

NAMES = [
    "Amara Okonkwo", "Liang Wei", "Sofia Marquez", "Rohan Iyer", "Freya Lindqvist", "Tomasz Wierzbicki",
    "Aaliyah Brooks", "Kenji Matsuda", "Leila Haddad", "Mateus Carvalho", "Ingrid Solberg", "Dev Malhotra",
    "Nia Mensah", "Yusuf Demir", "Chloe Fontaine", "Arjun Raghavan", "Elena Petrova", "Kwame Asante",
    "Hana Kobayashi", "Diego Castellanos", "Maya Goldfarb", "Oluwaseun Adeyemi", "Priyanka Deshpande",
    "Lukas Brandt", "Siobhan Keane", "Tariq Al-Mansouri", "Mei-Ling Chao", "Rafael Ortega", "Ayesha Siddiqui",
    "Jonas Vermeulen", "Zanele Dlamini", "Hamish Fraser", "Camille Laurent", "Vikram Chandra", "Anya Kowalczyk",
    "Emeka Nwosu", "Lucia Bianchi", "Sung-min Park", "Fatima Zahra Idrissi", "Callum Whitlock", "Nadia Rahman",
    "Matthias Huber", "Imani Clarke", "Haruto Sato", "Gabriela Nunes", "Aditya Kulkarni", "Signe Andersen",
    "Omar Farouk", "Talia Rosen", "Bao Tran", "Esperanza Ruiz", "Niamh Gallagher", "Kofi Boateng",
    "Ishaan Mehta", "Astrid Nyberg", "Mariam Tadesse", "Pierre Duval", "Ravi Subramanian", "Yara Khoury",
    "Felix Hoffmann", "Adaeze Eze", "Thandiwe Moyo", "Marcus Lindgren", "Shreya Banerjee", "Javier Molina",
    "Akosua Owusu", "Chen Jiahui", "Laila Noori", "Benedikt Graf", "Rosa Delgado", "Wiremu Parata",
]  # fmt: skip
YEARS = {"junior": (1, 2), "mid": (3, 6), "senior": (6, 11), "lead": (9, 14), "executive": (13, 20)}

PROMPT = """You write synthetic, clearly fictional test resumes for evaluating a job-matching engine.

Write ONE resume for an invented candidate who would be a STRONG fit for the job posting below.
Candidate name: {name}. Home location: {loc}. Seniority: {seniority}; about {years} years of relevant experience.
{remote_line}

Rules:
- The candidate's most recent job title must be in the same job family and seniority as the posting, written
  as a GENERIC title a candidate would use (e.g. "Senior Software Engineer", "Registered Nurse", "Product
  Designer"). Do NOT reuse the posting's full title, team name, product area, codes, locations or brackets.
- The headline is a short job title only (no name).
- Cover 6-10 skills, tools, certifications or domains that the posting asks for, PARAPHRASED the way a real
  candidate writes them. Never copy a sentence or a run of more than 6 consecutive words from the posting.
- NEVER mention the hiring company ({company}), its products or its customers. All employers are clearly
  invented organisations (not real companies, not real hospitals or schools). Universities are invented too.
- 2-3 roles, most recent first, with dates as "Mon YYYY" (most recent end is "Present"; as of {as_of}); the
  dates must add up to roughly {years} years. 2-3 short bullets per role with concrete, invented numbers.
- Total length 170-300 words. English.

Return ONLY JSON:
{{"headline": "...", "summary": "1-2 sentences",
  "roles": [{{"title": "...", "employer": "...", "city": "...", "start": "Mon YYYY", "end": "Present|Mon YYYY",
             "bullets": ["...", "..."]}}],
  "skills": ["...", "..."],
  "education": {{"degree": "...", "institution": "...", "year": 2015}},
  "certifications": ["..."]}}

JOB POSTING
Title: {title}
Location: {job_loc}
Description:
{desc}
"""


def persona_location(it: dict) -> str:
    cc = it["country"] or "US"
    if it["city"]:
        if cc == "US" and it.get("region"):
            return f"{it['city']}, {it['region']}, USA"
        if cc == "CA" and it.get("region") in ("ON", "BC", "QC", "AB"):
            return f"{it['city']}, {it['region']}, Canada"
        return f"{it['city']}, {COUNTRY_NAME.get(cc, cc)}"
    if cc == "US":
        return f"{CAPITAL['US']}, USA"
    name = COUNTRY_NAME.get(cc) or cc
    return f"{CAPITAL[cc]}, {name}" if cc in CAPITAL else name


def valid_resume(d: object) -> bool:
    return (
        isinstance(d, dict)
        and isinstance(d.get("roles"), list)
        and 1 <= len(d["roles"]) <= 4
        and all(isinstance(r, dict) and r.get("title") and r.get("start") for r in d["roles"])
        and isinstance(d.get("skills"), list)
        and len(d["skills"]) >= 5
    )


def render(it: dict, d: dict, name: str) -> str:
    loc = persona_location(it)
    slug = re.sub(r"[^a-z]+", ".", name.lower()).strip(".")
    pref = "Open to remote work" if it["prefs"]["remote_ok"] else "Not open to relocation or remote roles"
    lines = [
        HEADER,
        "",
        name.upper(),
        (d.get("headline") or d["roles"][0]["title"]).replace(name, "").strip(" -–|,"),
        f"{loc} | {slug}@example.com | {pref}",
        "",
        "SUMMARY",
        d.get("summary", "").strip(),
        "",
        "EXPERIENCE",
    ]
    for r in d["roles"]:
        lines.append(f"{r['title']} | {r.get('employer', '')} | {r.get('city', '')}".rstrip(" |"))
        lines.append(f"{r['start']} – {r.get('end') or 'Present'}")
        lines += [f"- {b.strip()}" for b in r.get("bullets", [])[:3]]
        lines.append("")
    lines += ["SKILLS", ", ".join(str(s).strip() for s in d["skills"][:14]), ""]
    edu = d.get("education") or {}
    if isinstance(edu, dict) and edu.get("degree"):
        lines += [
            "EDUCATION",
            f"{edu['degree']}, {edu.get('institution', '')}, {edu.get('year', '')}".rstrip(", "),
        ]
    certs = [c for c in d.get("certifications") or [] if isinstance(c, str) and c.strip()]
    if certs:
        lines += ["", "CERTIFICATIONS", ", ".join(certs[:4])]
    return "\n".join(lines).strip() + "\n"


def cmd_resumes(args: argparse.Namespace) -> None:
    from joblens.llm import LLMClient

    items = load_items()
    conn = ro_conn()
    jobs = load_jobs(conn, [it["job_id"] for it in items])
    client = LLMClient(os.environ.get("JOBLENS_LLM_MODELS"), enabled=True)
    redo = set((args.redo or "").split(","))
    as_of = datetime.now(UTC).strftime("%b %Y")
    RESUMES.mkdir(exist_ok=True)
    done = 0
    for i, it in enumerate(items):
        if args.only and it["pid"] not in args.only.split(","):
            continue
        txt = HERE / it["resume"]
        raw = txt.with_suffix(".json")
        name = it.get("persona_name") or NAMES[i % len(NAMES)]
        it["persona_name"] = name
        if txt.exists() and it["pid"] not in redo:
            continue
        if raw.exists() and it["pid"] not in redo:
            data = json.loads(raw.read_text())
        else:
            lo, hi = YEARS[it["seniority"]]
            years = lo + (i % (hi - lo + 1))
            remote_line = (
                "The candidate prefers remote work."
                if it["workplace"] == "remote"
                else ("The candidate is open to remote work." if it["prefs"]["remote_ok"] else "")
            )
            job = jobs[it["job_id"]]
            prompt = PROMPT.format(
                name=name, loc=persona_location(it), seniority=it["seniority"], years=years,
                remote_line=remote_line, title=it["title"], company=it["company"], as_of=as_of,
                job_loc=it["location_raw"], desc=(job["description_text"] or "")[:4500],
            )  # fmt: skip
            res = None
            for attempt in range(args.retries + 1):
                res = client.complete_json(prompt, kind="eval_resume", validate=valid_resume, temperature=0.7)
                if res is not None:
                    break
                print(f".. {it['pid']}: chain exhausted, retry {attempt + 1} in {args.backoff}s", flush=True)
                time.sleep(args.backoff)
            time.sleep(args.pace)
            if res is None:
                print(f"!! {it['pid']}: LLM failed")
                continue
            data = res.data
            data["_model"] = res.model
            raw.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        txt.write_text(render(it, data, name))
        done += 1
        print(f"{it['pid']} ok ({data.get('_model')}) {len(txt.read_text().split())} words", flush=True)
    save_items(items)
    print(f"wrote {done} resumes")


# --------------------------------------------------------------------------- negatives

_STOP = {"and", "the", "of", "for", "to", "in", "a", "an", "with", "at", "on", "ii", "iii", "i", "sr", "jr"}


def title_query(title: str) -> str:
    toks = [t for t in re.findall(r"[a-z]+", title.lower()) if t not in _STOP and len(t) > 1][:5]
    return " OR ".join(f'"{t}"' for t in toks)


def similar_jobs(conn: sqlite3.Connection, title: str, where: str, params: tuple, n: int = 40) -> list[dict]:
    q = f"""
    SELECT v.id, v.title, v.company_name, v.country_code, v.workplace, v.employment_type, v.seniority
    FROM jobs_fts f JOIN visible_jobs v ON v.id = f.rowid
    WHERE jobs_fts MATCH ? AND v.owner_user_id IS NULL AND {where}
    ORDER BY bm25(jobs_fts, 10.0, 0.0, 0.0, 0.5) LIMIT ?
    """
    cur = conn.execute(q, (f"title : ({title_query(title)})", *params, n))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _title_overlap(a: str, b: str) -> float:
    ta = {t for t in re.findall(r"[a-z]+", a.lower()) if t not in _STOP}
    tb = {t for t in re.findall(r"[a-z]+", b.lower()) if t not in _STOP}
    return len(ta & tb) / max(1, len(ta))


def _add_negatives(
    conn: sqlite3.Connection, it: dict, negs: list[dict], cands: list[dict], reason: str, k: int, prefs: dict
) -> None:
    """Append up to k candidates whose ONLY hard violation is the one `reason` is about."""
    rows = load_jobs(conn, [c["id"] for c in cands])
    for c in cands:
        if len([n for n in negs if n["reason"] == reason]) >= k:
            return
        if _title_overlap(it["title"], c["title"]) < 0.5 or any(n["job_id"] == c["id"] for n in negs):
            continue
        hard, _ = check_job(rows[c["id"]], prefs)
        if hard and set(hard) <= {reason_code(reason)}:
            negs.append({"job_id": c["id"], "fingerprint": rows[c["id"]]["fingerprint"],
                         "title": c["title"], "company": c["company_name"],
                         "country": c["country_code"], "reason": reason})  # fmt: skip


def mentions(conn: sqlite3.Connection, name: str) -> int:
    """How many other companies' jobs mention `name` anywhere in their text."""
    phrase = '"' + name.replace('"', " ") + '"'
    return conn.execute(
        "SELECT count(*) FROM jobs_fts f JOIN jobs j ON j.id = f.rowid WHERE jobs_fts MATCH ? "
        "AND j.company_name != ?",
        (phrase, name),
    ).fetchone()[0]


def cmd_negatives(args: argparse.Namespace) -> None:
    items = load_items()
    conn = ro_conn()
    targets = load_jobs(conn, [it["job_id"] for it in items])
    for i, it in enumerate(items):
        prefs = it["prefs"]
        prefs["dealbreakers"] = []
        negs: list[dict] = []
        target = targets[it["job_id"]]
        base = "v.id != ? AND v.fingerprint != ?"
        bp = (it["job_id"], it["fingerprint"])

        if not prefs["remote_ok"] and it["country"]:
            cands = similar_jobs(
                conn, it["title"], base + " AND v.country_code IS NOT NULL AND v.country_code != ? "
                "AND v.workplace IN ('onsite','hybrid')", (*bp, it["country"]),
            )  # fmt: skip
            _add_negatives(conn, it, negs, cands, "wrong_country", 2, prefs)
        if set(prefs["seniority"]) & {"senior", "lead", "executive"}:
            cands = similar_jobs(
                conn,
                it["title"],
                base + " AND (v.employment_type = 'internship' OR v.seniority = 'intern')",
                bp,
            )
            _add_negatives(conn, it, negs, cands, "internship", 1, prefs)
        if i % 3 == 0 and it["country"]:
            cands = similar_jobs(
                conn, it["title"], base + " AND v.country_code = ? AND v.company_name != ?",
                (*bp, it["country"], it["company"]),
            )  # fmt: skip
            for c in cands:
                comp = (c["company_name"] or "").strip()
                if (
                    len(comp) < 4
                    or comp.lower() in it["company"].lower()
                    or dealbreaker_hits(target, [comp])
                    or _title_overlap(it["title"], c["title"]) < 0.5
                    or not re.fullmatch(r"[\w&.' -]+", comp)
                    or re.search(r"job board|careers|\bjobs\b|recruit|staffing", comp, re.I)
                    or mentions(conn, comp)
                    > 50  # a common word ("Searchable") would be an unfair dealbreaker
                ):
                    continue
                trial = dict(prefs, dealbreakers=[comp])
                if check_job(target, trial)[0]:
                    continue
                prefs["dealbreakers"] = [comp]
                _add_negatives(conn, it, negs, [c], "dealbreaker", 1, trial)
                break
        it["hard_negatives"] = negs
    save_items(items)
    n = sum(1 for it in items if it["hard_negatives"])
    reasons = Counter(x["reason"] for it in items for x in it["hard_negatives"])
    print(f"personas with hard negatives: {n}; total {sum(reasons.values())}; {dict(reasons)}")


def reason_code(reason: str) -> str:
    return {"wrong_country": "country", "internship": "seniority", "dealbreaker": "dealbreaker"}[reason]


# --------------------------------------------------------------------------- check


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", s.lower())


def max_overlap(a: str, b: str) -> int:
    """Longest run of consecutive identical words shared by a and b."""
    wa, wb = words(a), words(b)
    best = 0
    prev = [0] * (len(wb) + 1)
    for x in wa:
        cur = [0] * (len(wb) + 1)
        for j, y in enumerate(wb, 1):
            if x == y:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def cmd_check(args: argparse.Namespace) -> int:
    from joblens.profile.rules import parse_text

    items = load_items()
    conn = ro_conn()
    jobs = load_jobs(conn, [it["job_id"] for it in items])
    problems = 0
    rows = []
    for it in items:
        p = HERE / it["resume"]
        job = jobs.get(it["job_id"])
        issues = []
        if not p.exists():
            issues.append("missing resume")
            rows.append((it["pid"], issues))
            problems += 1
            continue
        text = p.read_text()
        n_words = len(text.split())
        if not text.startswith(HEADER):
            issues.append("no header")
        if not 150 <= n_words <= 350:
            issues.append(f"{n_words} words")
        ov = max_overlap(text, (job or {}).get("description_text") or "")
        it["leak_max_overlap_words"] = ov
        if ov >= 12:
            issues.append(f"verbatim overlap {ov} words")
        comp = re.sub(r"\s+(inc|ltd|llc|gmbh|plc|corp)\.?$", "", it["company"].strip(), flags=re.I)
        if len(comp) >= 3 and re.search(rf"(?<!\w){re.escape(comp)}(?!\w)", text, re.I):
            issues.append(f"company name {comp!r} in resume")
        # A plain title ("Senior Accountant") is what a real candidate writes; a decorated one (team, product,
        # location, codes) copied whole into one resume line is leakage.
        tw = " ".join(words(it["title"]))
        decorated = bool(re.search(r"[,(\[\-–—|/:]|\d", it["title"]))
        if decorated and any(tw in " ".join(words(ln)) for ln in text.splitlines()):
            issues.append("decorated posting title verbatim")
        prof = parse_text(text)
        it["parsed"] = {
            "titles": prof.titles[:2], "seniority": prof.seniority, "years": prof.total_years,
            "skills": len(prof.skills), "locations": prof.locations[:2],
        }  # fmt: skip
        if not prof.titles or len(prof.skills) < 3:
            issues.append(f"weak parse titles={prof.titles[:1]} skills={len(prof.skills)}")
        hard, soft = check_job(job, it["prefs"])
        if hard:
            issues.append(f"target violates own prefs: {hard}")
        if issues:
            problems += 1
        rows.append((it["pid"], issues))
    save_items(items)
    for pid, iss in rows:
        if iss:
            print(pid, "; ".join(iss))
    fams = Counter(it["industry"] for it in items)
    ctry = Counter(
        it["country"] if it["workplace"] != "remote" else f"remote:{it['country']}" for it in items
    )
    ov = [it.get("leak_max_overlap_words", 0) for it in items]
    print(f"items={len(items)} industries={len(fams)} countries={len({it['country'] for it in items})}")
    print(
        f"workplace={dict(Counter(it['workplace'] for it in items))} seniority={dict(Counter(it['seniority'] for it in items))}"
    )
    print(f"by country: {dict(ctry)}")
    print(f"max verbatim overlap with the job description: max={max(ov)} mean={sum(ov) / len(ov):.1f}")
    print(f"personas with hard negatives: {sum(1 for it in items if it['hard_negatives'])}")
    print(f"items with problems: {problems}")
    return 1 if problems else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["select", "resumes", "negatives", "check"])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--seed", type=int, default=20261029)
    ap.add_argument("--exclude", help="comma-separated job ids to skip in select")
    ap.add_argument("--redo", help="comma-separated pids to regenerate")
    ap.add_argument("--only", help="comma-separated pids")
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--backoff", type=float, default=75.0)
    ap.add_argument("--pace", type=float, default=4.0, help="seconds between LLM calls")
    args = ap.parse_args()
    if args.cmd == "select":
        cmd_select(args)
    elif args.cmd == "resumes":
        cmd_resumes(args)
    elif args.cmd == "negatives":
        cmd_negatives(args)
    else:
        sys.exit(cmd_check(args))


if __name__ == "__main__":
    assert SENIORITY_ORDER
    main()
