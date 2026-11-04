"""Measurement side of scripts/scorecard.py: one `measure_sN(base, prev) -> dict` per row.

Each function returns a plain dict for the matching pure judge in scorecard.py; an exception or an "error" key
fails the row. Network rows talk to the public URL; database rows open data/joblens.db read-only; nothing here
writes to the live DB except through the public app (guest uploads, which are deleted again via DELETE /api/me).
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scorecard import WORK, open_high_medium, parse_findings  # noqa: E402

PY = str(ROOT / ".venv" / "bin" / "python")
LIVE_DB = ROOT / "data" / "joblens.db"
RESUME = ROOT / "evals" / "match" / "resumes" / "001_software_engineering.txt"
FICTIONAL_MARK = "FICTIONAL PERSONA"
UA = "JobLens-scorecard/1.0 (+P9 judge)"


def _log(msg: str) -> None:
    print(f"  [{datetime.now(UTC).strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "JOBLENS_DB_PATH"}
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _ro_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _client(**kw: Any):
    import httpx

    return httpx.Client(timeout=kw.pop("timeout", 60.0), headers={"User-Agent": UA}, **kw)


def fictional_resume() -> tuple[str, bytes]:
    data = RESUME.read_bytes()
    if FICTIONAL_MARK.encode() not in data[:200]:
        raise RuntimeError(f"{RESUME.name} is not labelled {FICTIONAL_MARK!r}; refusing to upload it")
    return RESUME.name, data


# ------------------------------------------------------------------------------------------------ guest sessions


class Guest:
    """A public guest session created by uploading the fictional resume through POST /start (the no-JS form)."""

    def __init__(self, base: str):
        self.base = base
        self.c = _client(base_url=base, follow_redirects=False)
        self.pid: int | None = None
        self.upload_started = 0.0
        self.deleted: Any = None

    def upload(self) -> int:
        name, data = fictional_resume()
        self.upload_started = time.perf_counter()
        r = self.c.post("/start", files={"file": (name, data, "text/plain")}, data={"use_llm": "0"})
        loc = r.headers.get("location", "")
        m = re.search(r"/p/(\d+)", loc)
        if r.status_code not in (302, 303) or not m:
            raise RuntimeError(f"POST /start -> HTTP {r.status_code} location={loc!r} body={r.text[:200]!r}")
        if not self.c.cookies.get("jl_sid"):
            raise RuntimeError("POST /start set no jl_sid cookie")
        self.pid = int(m.group(1))
        return self.pid

    @property
    def sid(self) -> str:
        return self.c.cookies.get("jl_sid") or ""

    def wait_feed(self, timeout: float = 120.0) -> float:
        """Seconds from upload start until the feed page shows at least one job card."""
        while time.perf_counter() - self.upload_started < timeout:
            r = self.c.get(f"/p/{self.pid}/feed")
            if r.status_code == 200 and 'class="job-card"' in r.text:
                return time.perf_counter() - self.upload_started
            time.sleep(0.25)
        raise RuntimeError(f"no job card on /p/{self.pid}/feed within {timeout:.0f} s")

    def delete(self) -> Any:
        try:
            r = self.c.delete("/api/me")
            self.deleted = r.json().get("deleted") if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception as exc:
            self.deleted = f"delete failed: {exc!r}"
        self.c.close()
        return self.deleted


# ------------------------------------------------------------------------------------------------ S1


def measure_s1(base: str, prev: dict) -> dict:
    p = (prev.get("S1") or {}).get("data") or {}
    prev_passed = p.get("passed") if isinstance(p.get("passed"), int) else None
    from scorecard import S1_BASELINE_TESTS

    prev_count = max(S1_BASELINE_TESTS, prev_passed or 0)
    _log(f"make lint + make test (= make check; previous count {prev_count}) ...")
    WORK.mkdir(parents=True, exist_ok=True)
    lint = subprocess.run(["make", "lint"], cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=300)
    test = subprocess.run(["make", "test"], cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=800)
    out = "\n".join((lint.stdout, lint.stderr, test.stdout, test.stderr))
    (WORK / "make_check.log").write_text(out, encoding="utf-8")
    m = parse_pytest_summary(test.stdout + "\n" + test.stderr)
    lint_tail = [ln for ln in (lint.stdout + lint.stderr).splitlines() if ln.strip()][-3:]
    test_tail = [ln for ln in (test.stdout + test.stderr).splitlines() if ln.strip()][-4:]
    failing = re.findall(r"^(?:FAILED|ERROR) (\S+)", test.stdout + test.stderr, re.M)
    return {
        **m,
        "returncode": lint.returncode or test.returncode,
        "lint_ok": lint.returncode == 0,
        "prev_count": prev_count,
        "failing_tests": failing[:20],
        "notes": ("lint: " + " / ".join(lint_tail) + " || pytest: " + " / ".join(test_tail))[-700:],
    }


def parse_pytest_summary(out: str) -> dict:
    """Counts from pytest's last summary line ('612 passed, 3 skipped in 50.1s'); passed None without one."""
    summary = next(
        (
            ln
            for ln in reversed(out.splitlines())
            if re.search(r"\b\d+ (passed|failed|errors?)\b.* in [\d.]+s", ln)
        ),
        "",
    )

    def num(word: str) -> int:
        mm = re.search(rf"(\d+) {word}", summary)
        return int(mm.group(1)) if mm else 0

    return {
        "passed": num("passed") if summary else None,
        "failed": num("failed"),
        "errors": num("error"),
        "skipped": num("skipped"),
        "summary": summary.strip(" =")[:200],
    }


# ------------------------------------------------------------------------------------------------ S2


def measure_s2(base: str, prev: dict) -> dict:
    out = WORK / "match_held.json"
    WORK.mkdir(parents=True, exist_ok=True)
    _log("evals/match/eval.py --split held ...")
    proc = subprocess.run(
        [PY, "evals/match/eval.py", "--split", "held", "--no-readme", "--out", str(out)],
        cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=850,
    )  # fmt: skip
    (WORK / "match_held.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    if proc.returncode != 0 or not out.exists():
        return {"error": f"eval.py exit {proc.returncode}: {(proc.stderr or proc.stdout)[-300:]}"}
    s = json.loads(out.read_text())["summary"]
    held = (s.get("by_split") or {}).get("held")
    if not held:
        return {"error": "no held-out split in the eval summary"}
    return {
        "evaluated": held.get("evaluated"),
        "recall@10": held.get("recall@10"),
        "recall@20": held.get("recall@20"),
        "mrr": held.get("mrr"),
        "violations_top20": held.get("violations_top20"),
        "hard_negative_leaks": held.get("hard_negative_leaks"),
        "stale": s.get("stale"),
        "errors": s.get("errors"),
        "latency_ms": s.get("latency_ms"),
        "notes": f"held-out pairs {s.get('pairs')}, stale {s.get('stale')}, ranker errors {s.get('errors')};"
        f" results in {out.relative_to(ROOT)}",
    }


# ------------------------------------------------------------------------------------------------ S3


def measure_s3(base: str, prev: dict) -> dict:
    """Runs the eval as documented. It rewrites evals/jdfit/results.json and REPORT.md (files this script does not
    own), so those are restored afterwards; the fresh results are kept in .cache/scorecard/jdfit_results.json."""
    jd = ROOT / "evals" / "jdfit"
    keep = {n: (jd / n).read_bytes() for n in ("results.json", "REPORT.md") if (jd / n).exists()}
    WORK.mkdir(parents=True, exist_ok=True)
    _log("python -m evals.jdfit.eval --fresh (several minutes) ...")
    try:
        proc = subprocess.run(
            [PY, "-m", "evals.jdfit.eval", "--fresh"],
            cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=1150,
        )  # fmt: skip
        (WORK / "jdfit.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        res_path = jd / "results.json"
        if proc.returncode != 0 or not res_path.exists():
            return {"error": f"jdfit eval exit {proc.returncode}: {(proc.stderr or proc.stdout)[-300:]}"}
        fresh = res_path.read_bytes()
        if keep.get("results.json") == fresh:
            return {"error": "jdfit eval did not write a new results.json"}
        (WORK / "jdfit_results.json").write_bytes(fresh)
        res = json.loads(fresh)
    finally:
        for n, b in keep.items():
            (jd / n).write_bytes(b)
    s = res.get("summary", {})
    return {
        "band_accuracy": s.get("band_accuracy"),
        "credit_without_evidence": s.get("credit_without_evidence"),
        "fallbacks": s.get("fallbacks"),
        "jds": s.get("jds"),
        "spearman": s.get("spearman_vs_labels"),
        "ts": res.get("ts"),
        "notes": f"run {res.get('ts')}, strict band {s.get('band_accuracy_strict_primary_label')}, models"
        f" {s.get('models_used')}; fresh results in .cache/scorecard/jdfit_results.json (evals/jdfit files restored)",
    }


# ------------------------------------------------------------------------------------------------ S4

LEVEL_WORDS = {
    "intern": "intern", "internship": "intern", "trainee": "intern", "apprentice": "intern",
    "junior": "junior", "jr": "junior", "graduate": "junior", "entry": "junior",
    "senior": "senior", "sr": "senior", "staff": "staff", "principal": "principal", "lead": "lead",
    "head": "head", "director": "director", "vp": "vp", "chief": "chief",
    "i": "L1", "ii": "L2", "iii": "L3", "iv": "L4", "1": "L1", "2": "L2", "3": "L3",
}  # fmt: skip
REQ_KEYS = ("ref_number", "req_id", "requisition_id")
_NON_LATIN = re.compile(r"[^\W\d_a-zA-Z\u00C0-\u024F]+")


def _title_core(t: str | None) -> str:
    """Aggregator page titles look like 'Title – Company – City | Arbeitnow': keep the first segment."""
    t = t or ""
    return re.split(r"\s[–|—]\s|\s\|\s", t)[0]


def level_words(title: str | None) -> frozenset[str]:
    words = re.findall(r"[a-z0-9]+", _title_core(title).lower())
    return frozenset(LEVEL_WORDS[w] for w in words if w in LEVEL_WORDS)


def non_latin(title: str | None) -> frozenset[str]:
    import unicodedata

    return frozenset(_NON_LATIN.findall(unicodedata.normalize("NFKC", title or "")))


def badge_info(source_id: str, raw_json: str | None) -> dict | None:
    """The badge's stored `_badge` snapshot plus its requisition id and parsed region; None without a snapshot."""
    try:
        raw = json.loads(raw_json) if raw_json else {}
    except ValueError:
        return None
    snap = raw.get("_badge") if isinstance(raw, dict) else None
    if not isinstance(snap, dict) or not snap.get("title"):
        return None
    info = dict(snap)
    info["source_id"] = source_id
    req = next((str(raw[k]).strip().lower() for k in REQ_KEYS if raw.get(k)), None)
    info["req"] = req
    info["region"] = None
    if snap.get("location_raw"):
        with contextlib.suppress(Exception):
            from joblens.ingest.geo import parse_location

            loc = parse_location(snap["location_raw"])
            info["region"] = loc.region
            info["city"] = info.get("city") or loc.city
            info["country_code"] = info.get("country_code") or loc.country_code
    return info


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


def _remote_list_names(a: dict, b: dict, ca: str, cb: str) -> bool:
    """Labelling rule 3: a remote listing whose (multi-country) location list names the other's country ("Germany,
    Ireland, Sweden (Remote)" vs "Sweden") is the same opening. Same test as dedupe.location_relation; an on-site
    multi-office list does not count."""
    from joblens.ingest.dedupe import countries_mentioned

    if "remote" not in (a.get("workplace"), b.get("workplace")):
        return False
    return cb in countries_mentioned(a.get("location_raw")) or ca in countries_mentioned(
        b.get("location_raw")
    )


def false_merge_reason(a: dict, b: dict) -> str | None:
    """Deterministic false-merge rule for two badges of one merged job (evals/dedupe/README.md labelling rules 1, 2,
    3 (multi-country remote lists) and 5, applied to stored snapshots)."""
    same_listing = (
        a["source_id"] == b["source_id"]
        and a.get("desc_len") == b.get("desc_len")
        and _norm(a.get("desc_head")) == _norm(b.get("desc_head"))
    )
    if a.get("req") and b.get("req") and a["req"] != b["req"] and not same_listing:
        return f"different requisition ids ({a['req']} vs {b['req']})"
    ca, cb = (a.get("country_code") or "").upper(), (b.get("country_code") or "").upper()
    if ca and cb and ca != cb and not _remote_list_names(a, b, ca, cb):
        return f"different countries ({ca} vs {cb})"
    if ca and ca == cb:
        ra, rb = _norm(a.get("region")), _norm(b.get("region"))
        if ra and rb and ra != rb:
            return f"different regions ({ra} vs {rb})"
        remote = "remote" in (a.get("workplace"), b.get("workplace"))
        xa, xb = _norm(a.get("city")), _norm(b.get("city"))
        if xa and xb and xa != xb and not remote:
            return f"different cities ({xa} vs {xb})"
    na, nb = non_latin(a.get("title")), non_latin(b.get("title"))
    if (na or nb) and na != nb:
        return "different non-Latin title words"
    la, lb = level_words(a.get("title")), level_words(b.get("title"))
    if la != lb:
        return f"different level words ({sorted(la)} vs {sorted(lb)})"
    return None


def judge_job(badges: list[dict | None]) -> tuple[bool, str | None]:
    """(judgeable, reason or None). Every pair of snapshot-bearing badges is compared."""
    snaps = [b for b in badges if b]
    if len(snaps) < 2:
        return False, None
    for i in range(len(snaps)):
        for j in range(i + 1, len(snaps)):
            why = false_merge_reason(snaps[i], snaps[j])
            if why:
                return True, why
    return True, None


def measure_s4(base: str, prev: dict) -> dict:
    conn = _ro_conn()
    day = datetime.now(UTC).strftime("%Y%m%d")
    frozen: set[int] = set()
    fz = ROOT / "evals" / "dedupe" / "prod_sample.jsonl"
    if fz.exists():
        frozen = {
            json.loads(ln)["job_id"] for ln in fz.read_text(encoding="utf-8").splitlines() if ln.strip()
        }
    rows = conn.execute(
        "SELECT js.job_id, COUNT(*) AS badges, COUNT(DISTINCT js.source_id) AS sources FROM job_sources js"
        " JOIN jobs j ON j.id = js.job_id WHERE j.owner_user_id IS NULL AND j.owner_session_id IS NULL"
        " AND j.closed_at IS NULL GROUP BY js.job_id HAVING COUNT(*) >= 2"
    ).fetchall()
    cross = sorted(r["job_id"] for r in rows if r["sources"] >= 2 and r["job_id"] not in frozen)
    same = sorted(r["job_id"] for r in rows if r["sources"] == 1 and r["job_id"] not in frozen)
    rng = random.Random(int(day))
    k = min(len(cross), 25)
    picked = rng.sample(cross, k) + rng.sample(same, min(len(same), 50 - k))
    _log(
        f"merged open public jobs: {len(rows)} ({len(cross)} cross, {len(same)} same); sampled {len(picked)}"
    )
    judged, fms, per = 0, [], []
    for jid in picked:
        bs = conn.execute(
            "SELECT source_id, external_id, raw_json FROM job_sources WHERE job_id = ? ORDER BY first_seen_at",
            (jid,),
        ).fetchall()
        infos = [badge_info(b["source_id"], b["raw_json"]) for b in bs]
        ok, why = judge_job(infos)
        judged += ok
        if why:
            fms.append({"job_id": jid, "reason": why})
        per.append({"job_id": jid, "badges": len(bs), "snapshots": sum(1 for i in infos if i), "false": why})
    conn.close()
    return {
        "sampled": len(picked),
        "judged": judged,
        "false_merges": fms,
        "seed": int(day),
        "merged_jobs": {"total": len(rows), "cross": len(cross), "same": len(same)},
        "jobs": per,
        "notes": f"seed {day}; false merges: "
        + ("; ".join(f"job {f['job_id']}: {f['reason']}" for f in fms) or "none")
        + ". Automated rule over stored badge snapshots, not a human label (see SCORECARD.md S4).",
    }


# ------------------------------------------------------------------------------------------------ S5


def measure_s5(base: str, prev: dict) -> dict:
    g = Guest(base)
    try:
        pid = g.upload()
        _log(f"uploaded fictional resume -> profile {pid}")
        first = g.wait_feed()
        _log(f"first feed after {first:.2f} s; 20 warm feed requests ...")
        times, errs = [], []
        for i in range(20):  # scrolling: pages at offsets 0, 20, 40, 60, 80, then again
            t0 = time.perf_counter()
            r = g.c.get(f"/p/{pid}/feed", params={"offset": 20 * (i % 5)} if i % 5 else None)
            dt = time.perf_counter() - t0
            if r.status_code != 200 or 'class="job-card"' not in r.text:
                errs.append(r.status_code)
            times.append(round(dt, 4))
        return {
            "first_feed_s": round(first, 3),
            "feed_s": times,
            "feed_errors": errs,
            "notes": f"profile {pid}; full feed page GETs at offsets 0-80, timings (s) {times}",
        }
    finally:
        _log(f"cleanup: DELETE /api/me -> {g.delete()}")


# ------------------------------------------------------------------------------------------------ S6


def chrome_path() -> str:
    cands = sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux*/chrome"))
    if not cands:
        raise RuntimeError("no Playwright Chromium under ~/.cache/ms-playwright")
    return str(cands[-1])


def lighthouse(url: str, out: Path, headers: dict | None = None) -> dict:
    npx = shutil.which("npx") or str(next(Path.home().glob(".hermes/tools/node-*/bin/npx"), "npx"))
    cmd = [
        "nice", "-n", "10", npx, "-y", "lighthouse", url, "--form-factor=mobile",
        "--only-categories=performance,accessibility,best-practices,seo", "--output=json",
        f"--output-path={out}", "--quiet", "--chrome-flags=--headless=new --no-sandbox",
    ]  # fmt: skip
    if headers:
        hp = out.with_suffix(".headers.json")
        hp.write_text(json.dumps(headers))
        cmd.append(f"--extra-headers={hp}")
    env = {**_env(), "CHROME_PATH": chrome_path()}
    env["PATH"] = str(Path(npx).parent) + os.pathsep + env.get("PATH", "")
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=240)
    if headers:
        out.with_suffix(".headers.json").unlink(missing_ok=True)
    if not out.exists():
        return {"error": f"lighthouse exit {proc.returncode}: {proc.stderr[-300:]}"}
    d = json.loads(out.read_text())
    if d.get("runtimeError"):
        return {"error": f"lighthouse runtimeError {d['runtimeError'].get('code')}"}
    sc = {
        k: (round(v["score"] * 100) if v.get("score") is not None else None)
        for k, v in d["categories"].items()
    }
    sc["final_url"] = d.get("finalDisplayedUrl")
    fails = [
        a["id"]
        for cat in ("accessibility", "best-practices", "seo")
        for ref in d["categories"][cat]["auditRefs"]
        if ref.get("weight")
        and (a := d["audits"].get(ref["id"], {})).get("score") is not None
        and a["score"] < 1
    ]
    sc["failing_audits"] = sorted(set(fails))[:15]
    sc["failing_seo_audits"] = sorted(
        {
            ref["id"]
            for ref in d["categories"]["seo"]["auditRefs"]
            if ref.get("weight")
            and (a := d["audits"].get(ref["id"], {})).get("score") is not None
            and a["score"] < 1
        }
    )
    return sc


def measure_s6(base: str, prev: dict) -> dict:
    WORK.mkdir(parents=True, exist_ok=True)
    pages: dict[str, Any] = {}
    _log("lighthouse landing ...")
    pages["landing"] = lighthouse(base + "/", WORK / "lh_landing.json")
    # Owner decision U6 (2026-10-31): private feeds stay noindex on purpose, so feed SEO is judged on the public,
    # indexable sample feed; the private feed is still judged on Perf/A11y/BP (see judge_s6).
    _log("lighthouse public sample feed ...")
    pages["sample_feed"] = lighthouse(base + "/jobs/sample", WORK / "lh_sample_feed.json")
    g = Guest(base)
    try:
        pid = g.upload()
        g.wait_feed()
        _log(f"lighthouse feed (profile {pid}) ...")
        pages["feed"] = lighthouse(
            f"{base}/p/{pid}/feed", WORK / "lh_feed.json", {"Cookie": f"jl_sid={g.sid}"}
        )
        if pages["feed"].get("final_url") and "/feed" not in str(pages["feed"]["final_url"]):
            pages["feed"]["error"] = f"feed audit landed on {pages['feed']['final_url']}"
    except Exception as exc:
        pages["feed"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        _log(f"cleanup: {g.delete()}")
    notes = "; ".join(
        f"{p}: failing audits {v.get('failing_audits')}" for p, v in pages.items() if v.get("failing_audits")
    )
    return {"pages": pages, "notes": "one mobile run per page; " + (notes or "no failing a11y/BP/SEO audits")}


# ------------------------------------------------------------------------------------------------ S7


def findings_file(path: Path) -> dict:
    if not path.exists():
        return {"exists": False}
    parsed = parse_findings(path.read_text(encoding="utf-8"))
    closed = [r for r in parsed["rows"] if r["status"] in ("fixed", "accepted")]
    return {
        "exists": True,
        "tables": parsed["tables"],
        "rows": len(parsed["rows"]),
        "open_high_medium": open_high_medium(parsed["rows"]),
        "bad_rows": parsed["bad_rows"],
        "closed_text": " ".join(" ".join(r.values()) for r in closed),
    }


def measure_s7(base: str, prev: dict) -> dict:
    from scorecard_cdp import walkthrough

    out: dict[str, Any] = {}
    for vp, (w, h, mobile) in {"desktop": (1440, 900, False), "mobile": (375, 812, True)}.items():
        _log(f"CDP walkthrough {vp} {w}x{h} ...")
        try:
            out[vp] = walkthrough(base, RESUME, w, h, mobile, WORK / f"qa_{vp}.png")
        except Exception as exc:
            out[vp] = {"error": f"{type(exc).__name__}: {exc}"[:300], "completed": False}
    qa = findings_file(ROOT / "evals" / "QA.md")
    qa.pop("closed_text", None)
    out["qa"] = qa
    errs = [
        f"{vp}: {e['text'][:160]}" for vp in ("desktop", "mobile") for e in out[vp].get("console_errors", [])
    ]
    out["notes"] = (
        f"steps desktop {out['desktop'].get('steps')}, mobile {out['mobile'].get('steps')}; console errors: "
        + ("; ".join(errs[:6]) or "none")
        + (f"; QA open high/medium: {qa.get('open_high_medium')}" if qa.get("open_high_medium") else "")
    )
    return out


# ------------------------------------------------------------------------------------------------ S8


def measure_s8(base: str, prev: dict) -> dict:
    venv = ROOT / ".venv" / "bin"
    pa: dict[str, Any] = {}
    try:
        p = subprocess.run(
            [str(venv / "pip-audit"), "-f", "json", "--progress-spinner", "off"],
            cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=240,
        )  # fmt: skip
        d = json.loads(p.stdout)
        pa["vulns"] = [
            {
                "pkg": dep["name"],
                "version": dep.get("version"),
                "id": v["id"],
                "fix_versions": v.get("fix_versions"),
            }
            for dep in d.get("dependencies", [])
            for v in dep.get("vulns", [])
        ]
        pa["audited"] = sum(1 for dep in d.get("dependencies", []) if "skip_reason" not in dep)
    except Exception as exc:
        pa["error"] = f"pip-audit: {type(exc).__name__}: {exc}"[:300]
    bd: dict[str, Any] = {}
    try:
        p = subprocess.run(
            [str(venv / "bandit"), "-ll", "-r", "joblens", "-f", "json", "-q"],
            cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=240,
        )  # fmt: skip
        d = json.loads(p.stdout)
        bd["issues"] = [
            {
                "test_id": r["test_id"],
                "severity": r["issue_severity"],
                "file": r["filename"],
                "line": r["line_number"],
            }
            for r in d.get("results", [])
        ]
    except Exception as exc:
        bd["error"] = f"bandit: {type(exc).__name__}: {exc}"[:300]
    sec = findings_file(ROOT / "evals" / "SECURITY.md")
    by_id: dict[str, int] = {}
    for i in bd.get("issues", []):
        by_id[i["test_id"]] = by_id.get(i["test_id"], 0) + 1
    return {
        "pip_audit": pa,
        "bandit": bd,
        "security_md": sec,
        "notes": f"bandit -ll by test id {by_id or '{}'}; pip-audit audited {pa.get('audited')} packages,"
        f" vulns {[v['id'] for v in pa.get('vulns', [])]}",
    }


# ------------------------------------------------------------------------------------------------ S9


def _ts(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def uptime_stats(lines: list[str], now: datetime, slot_min: float = 5.0, gap_min: float = 15.0) -> dict:
    """Public checks in the trailing 24 h; missed slots in any gap > gap_min (also before `now`)."""
    start = now - timedelta(hours=24)
    pts: list[tuple[datetime, bool]] = []
    for ln in lines:
        try:
            e = json.loads(ln)
            t = _ts(e["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        if t < start or t > now or e.get("event") not in ("check", "restart"):
            continue
        pts.append((t, bool((e.get("public") or {}).get("ok"))))
    pts.sort()
    missed = 0
    edges = [p[0] for p in pts] + [now]
    for a, b in zip(edges, edges[1:], strict=False):
        gap = (b - a).total_seconds() / 60
        if gap > gap_min:
            missed += int(gap // slot_min) - 1
    covered = (now - pts[0][0]).total_seconds() / 3600 if pts else 0.0
    return {
        "checks": len(pts),
        "ok": sum(1 for _, ok in pts if ok),
        "missed_slots": missed,
        "covered_h": round(covered, 2),
        "first_ts": pts[0][0].isoformat() if pts else None,
        "last_ts": pts[-1][0].isoformat() if pts else None,
        "last_age_min": round((now - pts[-1][0]).total_seconds() / 60, 1) if pts else None,
        "failed_at": [t.isoformat() for t, ok in pts if not ok][:20],
    }


# Production moved to AWS EC2 on 2026-11-03: S9/S10 judge the host that serves traffic. JOBLENS_PROD_SSH names the
# ssh alias (default joblens-prod); set it to "" (or "local") to judge this machine's own logs and journal.
PROD_SSH = os.environ.get("JOBLENS_PROD_SSH", "joblens-prod")
PROD_APP = "/srv/joblens/current"
PROD_SHARED = "/srv/joblens/shared"


def _prod_host() -> str | None:
    return None if PROD_SSH in ("", "local") else PROD_SSH


def _host_run(cmd: list[str] | str, timeout: int = 120) -> subprocess.CompletedProcess:
    """Run `cmd` locally, or over ssh on the production host (a str is passed to the remote shell as-is)."""
    host = _prod_host()
    if host is None:
        return subprocess.run(cmd, cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=timeout,
                              shell=isinstance(cmd, str))  # fmt: skip
    remote = cmd if isinstance(cmd, str) else " ".join(shlex.quote(c) for c in cmd)
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, remote],
                          capture_output=True, text=True, timeout=timeout)  # fmt: skip


def measure_s9(base: str, prev: dict) -> dict:
    host = _prod_host()
    if host is None:
        path = ROOT / "logs" / "uptime.jsonl"
        if not path.exists():
            return {"error": "logs/uptime.jsonl missing"}
        lines = path.read_text(encoding="utf-8").splitlines()
    else:
        p = _host_run(["cat", f"{PROD_SHARED}/logs/uptime.jsonl"], timeout=60)
        if p.returncode != 0:
            return {"error": f"{host}: cannot read uptime.jsonl (exit {p.returncode}): {p.stderr[-200:]}"}
        lines = p.stdout.splitlines()
    st = uptime_stats(lines, datetime.now(UTC))
    st["host"] = host or "local"
    st["notes"] = (
        f"host {st['host']}; window {st['first_ts']} .. {st['last_ts']} ({st['covered_h']} h covered);"
        f" failed checks at {st['failed_at']}"
    )
    return st


# ------------------------------------------------------------------------------------------------ S10

GROUP_PERIOD_H = {"feeds": 2, "ats": 6, "workday": 24}  # deploy/systemd/joblens-ingest@*.timer OnCalendar


def last_completed_run(entries: list[dict]) -> dict | None:
    """Group journal entries (journalctl -o json) by invocation; return the last invocation that finished."""
    runs: dict[str, dict] = {}
    order: list[str] = []
    for e in entries:
        inv = e.get("_SYSTEMD_INVOCATION_ID") or e.get("INVOCATION_ID")
        if not inv:
            continue
        if inv not in runs:
            runs[inv] = {"invocation": inv, "lines": [], "start": None, "end": None, "result": None}
            order.append(inv)
        r = runs[inv]
        ts = datetime.fromtimestamp(int(e.get("__REALTIME_TIMESTAMP", 0)) / 1e6, UTC)
        r["start"] = r["start"] or ts
        msg = e.get("MESSAGE")
        if isinstance(msg, list):  # journald encodes non-UTF-8 messages as byte arrays
            msg = bytes(msg).decode("utf-8", "replace")
        msg = str(msg or "")
        if e.get("_SYSTEMD_INVOCATION_ID"):
            r["lines"].append(msg)
        elif "Deactivated successfully" in msg or msg.startswith("Finished "):
            r["end"], r["result"] = ts, r["result"] or "success"
        elif "Failed with result" in msg or msg.startswith("Failed to start"):
            r["end"], r["result"] = ts, "failed"
    done = [runs[i] for i in order if runs[i]["end"] is not None]
    return done[-1] if done else None


def group_summaries(lines: list[str]) -> dict[str, dict]:
    out = {}
    for ln in lines:
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict) and "source" in d and ("targets" in d or "error" in d):
            out[d["source"]] = d
    return out


def measure_s10(base: str, prev: dict) -> dict:
    from joblens.cli import GROUPS

    host = _prod_host()
    if host is None:
        p = _host_run([str(ROOT / ".venv" / "bin" / "joblens"), "sources", "--json"])
    else:  # run as the service user with the service env, exactly as the ingest units do
        p = _host_run(
            f"cd {PROD_APP} && sudo -n -u joblens bash -c 'set -a; . {PROD_SHARED}/.env; set +a;"
            f" exec .venv/bin/joblens sources --json'"
        )
    if p.returncode != 0:
        return {"error": f"joblens sources exit {p.returncode}: {p.stderr[-200:]}"}
    srcs = json.loads(p.stdout)
    scheduled = {s for g in GROUPS.values() for s in g}
    live = sorted(s["id"] for s in srcs if s.get("live") and s.get("enabled") and s["id"] in scheduled)
    not_scheduled = sorted(s["id"] for s in srcs if s.get("live") and s["id"] not in scheduled)
    now = datetime.now(UTC)
    groups: dict[str, dict] = {}
    for g, members in GROUPS.items():
        unit = f"joblens-ingest@{g}.service"
        j = _host_run(["journalctl", "-u", unit, "--since", "-4d", "-o", "json", "--no-pager"], timeout=120)
        entries = []
        for ln in j.stdout.splitlines():
            with contextlib.suppress(ValueError):
                entries.append(json.loads(ln))
        run = last_completed_run(entries)
        if run is None:
            groups[g] = {"error": f"no completed {unit} run in the journal (exit {j.returncode})",
                         "live": [s for s in members if s in live]}  # fmt: skip
            continue
        sums = group_summaries(run["lines"])
        age_h = (now - run["start"]).total_seconds() / 3600
        groups[g] = {
            "invocation": run["invocation"],
            "start": run["start"].isoformat(),
            "end": run["end"].isoformat(),
            "result": run["result"],
            "stale": age_h > 2 * GROUP_PERIOD_H[g],
            "age_h": round(age_h, 1),
            "live": [s for s in members if s in live],
            "summaries": {
                k: {
                    kk: v.get(kk)
                    for kk in ("targets", "ok_targets", "error_targets", "blocked", "error", "errors")
                }
                for k, v in sums.items()
            },
        }
    per = [
        f"{sid} {s.get('error_targets')}/{s.get('targets')}"
        for gr in groups.values()
        for sid, s in (gr.get("summaries") or {}).items()
        if sid in live
    ]
    return {
        "host": host or "local",
        "live_sources": live,
        "groups": groups,
        "notes": f"host {host or 'local'}; failed/total targets per source: {', '.join(per)}; live but unscheduled (on-demand, not judged):"
        f" {', '.join(not_scheduled) or 'none'}; runs: "
        + ", ".join(f"{g} {gr.get('start', '?')[:16]} ({gr.get('result')})" for g, gr in groups.items()),
    }


# ------------------------------------------------------------------------------------------------ S11

ALERT_KEYS = ("external_id", "title", "company", "location", "url", "salary", "posted_text", "posted_at")


def alert_job_dict(job: Any) -> dict:
    return {
        "external_id": job.external_id,
        "title": job.title,
        "company": job.company_name,
        "location": job.location_raw,
        "url": job.apply_url,
        "salary": job.salary_raw,
        "posted_text": (job.extra or {}).get("posted_text"),
        "posted_at": job.posted_at,
    }


def score_alert(expected: dict, got_platform: Any, got_jobs: list[dict]) -> tuple[int, int]:
    """(correct, total) fields for one email: platform + every expected job's ALERT_KEYS; extra jobs add wrong
    fields."""
    total, correct = 1, int(got_platform == expected.get("platform"))
    by_id = {j.get("external_id"): j for j in got_jobs}
    used: set[int] = set()
    for i, ej in enumerate(expected.get("jobs", [])):
        gj = by_id.get(ej.get("external_id"))
        if gj is None and i < len(got_jobs) and i not in used:
            gj = got_jobs[i]
        if gj is not None:
            used.add(next((k for k, j in enumerate(got_jobs) if j is gj), -1))
        for k in ALERT_KEYS:
            total += 1
            correct += int(gj is not None and gj.get(k) == ej.get(k))
    extra = max(0, len(got_jobs) - len(expected.get("jobs", [])))
    total += extra * len(ALERT_KEYS)
    return correct, total


def measure_s11(base: str, prev: dict) -> dict:
    from joblens.alerts.parse import parse_alert_email

    fix = ROOT / "tests" / "fixtures" / "alerts"
    files = sorted(fix.glob("holdout_p9_*.eml"))
    tot = cor = 0
    per = []
    for f in files:
        exp_path = f.with_suffix(".json")
        if not exp_path.exists():
            per.append({"file": f.name, "error": "no .json expectation"})
            tot += 1
            continue
        exp = json.loads(exp_path.read_text(encoding="utf-8"))
        got = parse_alert_email(f.read_bytes())
        c, t = score_alert(exp, got.platform, [alert_job_dict(j) for j in got.jobs])
        cor, tot = cor + c, tot + t
        per.append({"file": f.name, "correct": c, "fields": t})
    return {
        "files": len(files),
        "fields": tot,
        "correct": cor,
        "per_file": per,
        "notes": ", ".join(f"{p['file']} {p.get('correct', 0)}/{p.get('fields', 1)}" for p in per)
        or "no tests/fixtures/alerts/holdout_p9_*.eml",
    }


# ------------------------------------------------------------------------------------------------ S12


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {k: (v or "") for k, v in attrs}))


def html_tags(text: str) -> list[tuple[str, dict[str, str]]]:
    p = _Tags()
    p.feed(text)
    return p.tags


def meta_map(tags: list[tuple[str, dict[str, str]]]) -> dict[str, str]:
    out = {}
    for t, a in tags:
        if t == "meta":
            key = a.get("property") or a.get("name")
            if key and "content" in a:
                out.setdefault(key.lower(), a["content"])
    return out


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def landing_checks(html: str, base: str) -> tuple[dict, dict]:
    """(og_meta check, demo_link check) from the landing page HTML."""
    tags = html_tags(html)
    meta = meta_map(tags)
    want = ("og:title", "og:description", "og:image", "twitter:card", "twitter:image")
    missing = [k for k in want if not meta.get(k, "").strip()]
    og = {
        "ok": not missing,
        "missing": missing,
        "og:image": meta.get("og:image"),
        "twitter:card": meta.get("twitter:card"),
    }
    demo = [a for t, a in tags if t == "a" and "data-demo" in a]
    hrefs = [urlparse(urljoin(base + "/", a.get("href", ""))).path for a in demo]
    return og, {"ok": "/demo" in hrefs, "data_demo_links": hrefs}


def measure_s12(base: str, prev: dict) -> dict:
    checks: dict[str, dict] = {}

    def guard(name: str, fn) -> None:
        try:
            checks[name] = fn()
        except Exception as exc:
            checks[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    with _client(follow_redirects=True) as c:
        land = c.get(base + "/")
        if land.status_code != 200:
            checks["og_meta"] = {"ok": False, "error": f"landing HTTP {land.status_code}"}
            checks["demo_link"] = {"ok": False, "error": f"landing HTTP {land.status_code}"}
        else:
            checks["og_meta"], checks["demo_link"] = landing_checks(land.text, base)

        def og_image():
            url = (checks.get("og_meta") or {}).get("og:image")
            if not url:
                return {"ok": False, "error": "no og:image"}
            url = urljoin(base + "/", url)
            r = c.get(url)
            size = png_size(r.content)
            return {"ok": r.status_code == 200 and size == (1200, 630), "url": url, "status": r.status_code,
                    "png_size": size, "content_type": r.headers.get("content-type")}  # fmt: skip

        guard("og_image_1200x630_png", og_image)

        def page(path):
            def f():
                r = c.get(base + path)
                return {"ok": r.status_code == 200 and "text/html" in r.headers.get("content-type", ""),
                        "status": r.status_code, "final": str(r.url)}  # fmt: skip

            return f

        guard("privacy", page("/privacy"))
        guard("terms", page("/terms"))

        def favicon():
            r = c.get(base + "/favicon.ico")
            ct = r.headers.get("content-type", "")
            return {"ok": r.status_code == 200 and ct.startswith("image/"), "status": r.status_code,
                    "content_type": ct, "final": str(r.url)}  # fmt: skip

        guard("favicon", favicon)

        def not_found():
            r = c.get(base + "/scorecard-no-such-page-7f3a9c")
            ct = r.headers.get("content-type", "")
            links_home = any(t == "a" and a.get("href") in ("/", base + "/") for t, a in html_tags(r.text))
            return {"ok": r.status_code == 404 and "text/html" in ct and links_home, "status": r.status_code,
                    "content_type": ct, "links_home": links_home}  # fmt: skip

        guard("not_found_page", not_found)

        def robots():
            r = c.get(base + "/robots.txt")
            line = next((ln for ln in r.text.splitlines() if ln.lower().startswith("sitemap:")), None)
            return {"ok": r.status_code == 200 and bool(line), "status": r.status_code, "sitemap_line": line}

        guard("robots_sitemap_line", robots)

        def sitemap():
            import xml.etree.ElementTree as ET

            r = c.get(base + "/sitemap.xml")
            if r.status_code != 200:
                return {"ok": False, "status": r.status_code}
            root = ET.fromstring(r.content)
            locs = [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]
            landing_urls = {base, base + "/"}
            return {"ok": root.tag.endswith("urlset") and bool(landing_urls & set(locs)), "status": 200,
                    "root": root.tag, "locs": locs[:10]}  # fmt: skip

        guard("sitemap_xml", sitemap)

    def demo_feed():
        if not (checks.get("demo_link") or {}).get("ok"):
            note = "no data-demo link to /demo on the landing page"
        else:
            note = ""
        with _client(follow_redirects=True) as d:
            r = d.get(base + "/demo")
            cards = r.text.count('class="job-card"')
            final = urlparse(str(r.url)).path
            ok = r.status_code == 200 and cards >= 1 and "/feed" in final
            deleted = None
            if d.cookies.get("jl_sid"):
                with contextlib.suppress(Exception):
                    x = d.delete(base + "/api/me")
                    deleted = x.json().get("deleted") if x.status_code == 200 else f"HTTP {x.status_code}"
            return {"ok": ok, "status": r.status_code, "final": final, "job_cards": cards, "note": note,
                    "cleanup": deleted}  # fmt: skip

    guard("demo_feed", demo_feed)
    return {
        "checks": checks,
        "notes": "; ".join(
            f"{k}: {'ok' if v.get('ok') else 'FAIL ' + json.dumps({kk: vv for kk, vv in v.items() if kk != 'ok'}, default=str)[:160]}"
            for k, v in checks.items()
        ),
    }


# ------------------------------------------------------------------------------------------------ S13

PROVIDER_PAGES = {
    "google": ("accounts.google.com", ""),
    "github": ("github.com", "/login"),
    "linkedin": ("www.linkedin.com", ""),
}


def handshake(base: str, provider: str) -> dict:
    with _client(follow_redirects=False) as c:
        r = c.get(f"{base}/auth/login/{provider}")
        loc = r.headers.get("location", "")
        host, path_prefix = PROVIDER_PAGES.get(provider, ("", ""))
        out = {"status": r.status_code, "location_host": urlparse(loc).netloc}
        if r.status_code != 302 or urlparse(loc).netloc != host:
            out["ok"] = False
            return out
        if provider == "linkedin":
            # LinkedIn's /uas/login answers every non-browser client with 403 (bot wall), so judge the first hop:
            # a registered app + allowed redirect_uri gets a 30x to /uas/login carrying its app_id; an unknown
            # client_id or a redirect_uri outside the app's list gets a 200 error page with no redirect.
            with _client(follow_redirects=False) as p:
                pr = p.get(loc)
            nxt = pr.headers.get("location", "")
            out.update(
                provider_status=pr.status_code, provider_final=f"{urlparse(nxt).netloc}{urlparse(nxt).path}"
            )
            out["ok"] = linkedin_hop_ok(pr.status_code, nxt)
            return out
        with _client(follow_redirects=True) as p:
            pr = p.get(loc)
        fu = urlparse(str(pr.url))
        out.update(provider_status=pr.status_code, provider_final=f"{fu.netloc}{fu.path}")
        out["ok"] = pr.status_code == 200 and fu.netloc == host and fu.path.startswith(path_prefix)
        return out


def linkedin_hop_ok(status: int, location: str) -> bool:
    """True when LinkedIn's authorize endpoint accepted the app: a redirect to its login page that carries an app_id."""
    u = urlparse(location)
    return (
        status in (301, 302, 303, 307)
        and u.netloc == "www.linkedin.com"
        and u.path == "/uas/login"
        and ("app_id%3D" in location or "app_id=" in location)
    )


def measure_s13(base: str, prev: dict) -> dict:
    with _client() as c:
        r = c.get(base + "/api/auth/providers")
        r.raise_for_status()
        provs = r.json().get("providers", [])
    conn = _ro_conn()
    counts = {
        row[0]: row[1] for row in conn.execute("SELECT provider, COUNT(*) FROM identities GROUP BY provider")
    }
    conn.close()
    out = []
    for p in provs:
        item = {"id": p["id"], "enabled": bool(p.get("enabled")), "identities": counts.get(p["id"], 0)}
        if item["enabled"]:
            try:
                item["handshake"] = handshake(base, p["id"])
            except Exception as exc:
                item["handshake"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        out.append(item)
    return {
        "providers": out,
        "notes": "; ".join(
            f"{p['id']}: enabled={p['enabled']} identities={p['identities']} handshake={p.get('handshake')}"
            for p in out
        ),
    }


MEASURES = {
    "S1": measure_s1,
    "S2": measure_s2,
    "S3": measure_s3,
    "S4": measure_s4,
    "S5": measure_s5,
    "S6": measure_s6,
    "S7": measure_s7,
    "S8": measure_s8,
    "S9": measure_s9,
    "S10": measure_s10,
    "S11": measure_s11,
    "S12": measure_s12,
    "S13": measure_s13,
}
