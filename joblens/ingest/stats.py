"""P2 acceptance metrics (`joblens stats`) and the per-source health table (`joblens sources`).

Read-only: both work on a live database while the ingest timers write to it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from joblens.ingest.freshness import FRESH_DAYS, VISIBLE_DAYS, iso_days_ago

LIVE_HOURS = 48
TARGETS = {"live_sources": 8, "unique_open_jobs": 20000, "countries": 25, "share_posted_30d": 0.5}


def connect_ro(db_path: Path | str) -> sqlite3.Connection:
    """Read-only connection (no migrations, no WAL checkpoint writes)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


def source_health(conn: sqlite3.Connection) -> list[dict]:
    since = iso_days_ago(1)
    live_since = iso_days_ago(LIVE_HOURS / 24)
    budget = _has_table(conn, "request_budget")
    budget_sql = (
        "(SELECT used FROM request_budget b WHERE b.source_id = s.id AND b.day = strftime('%Y-%m-%d', 'now'))"
        if budget
        else "NULL"
    )
    rows = conn.execute(
        "WITH open_counts AS (SELECT js.source_id, COUNT(DISTINCT js.job_id) AS n FROM job_sources js"
        "   JOIN jobs j ON j.id = js.job_id WHERE j.closed_at IS NULL AND js.gone_at IS NULL GROUP BY js.source_id),"
        " runs AS (SELECT source_id, SUM(status = 'ok') AS ok, SUM(status = 'error') AS err,"
        "   SUM(http_requests) AS reqs FROM source_runs WHERE started_at >= ? GROUP BY source_id),"
        " last_ok AS (SELECT source_id, MAX(finished_at) AS at FROM source_runs WHERE status = 'ok'"
        "   GROUP BY source_id)"
        # A long ATS run sets sources.last_success_at only when it ends; a finished ok target counts too.
        " SELECT s.id, s.kind, s.enabled, MAX(COALESCE(s.last_success_at, ''), COALESCE(l.at, '')) AS last_success_at,"
        " s.last_error, s.paused_until, s.daily_cap,"
        f" COALESCE(o.n, 0) AS open_jobs, COALESCE(r.ok, 0) AS runs_ok_24h, COALESCE(r.err, 0) AS runs_err_24h,"
        f" COALESCE(r.reqs, 0) AS requests_24h, {budget_sql} AS budget_used"
        " FROM sources s LEFT JOIN open_counts o ON o.source_id = s.id LEFT JOIN runs r ON r.source_id = s.id"
        " LEFT JOIN last_ok l ON l.source_id = s.id"
        " ORDER BY open_jobs DESC, s.id",
        (since,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["last_success_at"] = d["last_success_at"] or None
        d["live"] = bool(d["open_jobs"] >= 1 and d["last_success_at"] and d["last_success_at"] >= live_since)
        out.append(d)
    return out


def format_health(rows: list[dict]) -> str:
    head = (
        f"{'source':<16}{'kind':<11}{'on':<3}{'live':<5}{'open_jobs':>10}{'ok24h':>7}{'err24h':>7}{'req24h':>8}"
        f"  {'budget':<11}{'last_success':<22}{'paused_until':<22}last_error"
    )
    lines = [head, "-" * len(head)]
    for r in rows:
        budget = (
            f"{r['budget_used'] or 0}/{r['daily_cap']}" if r["daily_cap"] else f"{r['budget_used'] or 0}/-"
        )
        lines.append(
            f"{r['id']:<16}{r['kind']:<11}{r['enabled']:<3}{('yes' if r['live'] else 'no'):<5}{r['open_jobs']:>10}"
            f"{r['runs_ok_24h']:>7}{r['runs_err_24h']:>7}{r['requests_24h']:>8}  {budget:<11}"
            f"{(r['last_success_at'] or '-'):<22}{(r['paused_until'] or '-'):<22}{(r['last_error'] or '')[:50]}"
        )
    if not rows:
        lines.append("(no sources registered yet)")
    return "\n".join(lines)


def _share(n: int, d: int) -> float:
    return round(n / d, 4) if d else 0.0


def compute_stats(conn: sqlite3.Connection) -> dict:
    public = "j.closed_at IS NULL AND j.owner_user_id IS NULL"
    fresh_cut = iso_days_ago(FRESH_DAYS)
    vis_cut = iso_days_ago(VISIBLE_DAYS)
    agg = conn.execute(
        "SELECT COUNT(*) AS open_jobs,"
        " SUM(COALESCE(j.posted_at, j.first_seen_at) >= ?) AS visible,"
        " SUM(j.posted_at IS NOT NULL) AS with_posted,"
        " SUM(j.posted_at >= ?) AS posted_30d_strict,"
        " SUM(COALESCE(j.posted_at, j.first_seen_at) >= ?) AS posted_30d_fallback,"
        " SUM(COALESCE(j.posted_at, j.first_seen_at) >= ? AND j.posted_at >= ?) AS visible_posted_30d,"
        " SUM(j.salary_min IS NOT NULL OR j.salary_max IS NOT NULL) AS with_salary,"
        " SUM(LENGTH(COALESCE(j.description_text, '')) > 0) AS with_description,"
        " SUM(LENGTH(COALESCE(j.description_text, '')) >= 200) AS with_description_200,"
        " SUM(j.country_code IS NOT NULL) AS with_country,"
        " COUNT(DISTINCT j.country_code) AS countries"
        f" FROM jobs j WHERE {public}",
        (vis_cut, fresh_cut, fresh_cut, vis_cut, fresh_cut),
    ).fetchone()
    n = agg["open_jobs"] or 0
    top = conn.execute(
        f"SELECT j.country_code AS cc, COUNT(*) AS n FROM jobs j WHERE {public} AND j.country_code IS NOT NULL"
        " GROUP BY 1 ORDER BY 2 DESC LIMIT 15"
    ).fetchall()
    per_source = (
        conn.execute(  # one row per (source, job): a source can hold two postings merged into one job
            "SELECT b.source_id, COUNT(*) AS open_jobs,"
            " SUM(j.posted_at >= ?) AS posted_30d_strict,"
            " SUM(COALESCE(j.posted_at, j.first_seen_at) >= ?) AS posted_30d_fallback"
            " FROM (SELECT DISTINCT source_id, job_id FROM job_sources WHERE gone_at IS NULL) b"
            f" JOIN jobs j ON j.id = b.job_id WHERE {public}"
            " GROUP BY 1 ORDER BY 2 DESC",
            (fresh_cut, fresh_cut),
        ).fetchall()
    )
    multi = conn.execute(
        f"SELECT COUNT(*) FROM (SELECT js.job_id FROM job_sources js JOIN jobs j ON j.id = js.job_id WHERE {public}"
        " GROUP BY js.job_id HAVING COUNT(DISTINCT js.source_id) >= 2)"
    ).fetchone()[0]
    health = source_health(conn)
    live = [h["id"] for h in health if h["live"]]
    stats = {
        "live_sources": len(live),
        "live_source_ids": live,
        "unique_open_jobs": n,
        "visible_jobs_45d": agg["visible"] or 0,
        "countries": agg["countries"] or 0,
        "top_countries": [{"country": r["cc"], "jobs": r["n"]} for r in top],
        "share_posted_30d_strict": _share(agg["posted_30d_strict"] or 0, n),
        "share_posted_30d_fallback": _share(agg["posted_30d_fallback"] or 0, n),
        "share_posted_30d_of_visible": _share(agg["visible_posted_30d"] or 0, agg["visible"] or 0),
        "share_with_posted_at": _share(agg["with_posted"] or 0, n),
        "multi_source_jobs": multi,
        "salary_coverage": _share(agg["with_salary"] or 0, n),
        "description_coverage": _share(agg["with_description"] or 0, n),
        "description_coverage_200chars": _share(agg["with_description_200"] or 0, n),
        "country_coverage": _share(agg["with_country"] or 0, n),
        "jobs_per_source": {
            r["source_id"]: {
                "open_jobs": r["open_jobs"],
                "share_posted_30d_strict": _share(r["posted_30d_strict"] or 0, r["open_jobs"]),
                "share_posted_30d_fallback": _share(r["posted_30d_fallback"] or 0, r["open_jobs"]),
            }
            for r in per_source
        },
    }
    stats["acceptance"] = {
        "live_sources>=8": stats["live_sources"] >= TARGETS["live_sources"],
        "unique_open_jobs>=20000": n >= TARGETS["unique_open_jobs"],
        "countries>=25": stats["countries"] >= TARGETS["countries"],
        "share_posted_30d>=0.5 (strict)": stats["share_posted_30d_strict"] >= TARGETS["share_posted_30d"],
    }
    return stats


def format_stats(s: dict) -> str:
    def pct(x: float) -> str:
        return f"{100 * x:.1f}%"

    lines = [
        "P2 acceptance",
        *(f"  [{'PASS' if ok else 'FAIL'}] {k}" for k, ok in s["acceptance"].items()),
        "",
        f"  live sources (>=1 open job, success within {LIVE_HOURS} h): {s['live_sources']}"
        f"  ({', '.join(s['live_source_ids'])})",
        f"  unique open jobs:              {s['unique_open_jobs']:,}",
        f"  visible jobs (45-day rule):    {s['visible_jobs_45d']:,}",
        f"  countries:                     {s['countries']}",
        f"  posted in last 30 days:        {pct(s['share_posted_30d_strict'])} strict (posted_at),"
        f" {pct(s['share_posted_30d_fallback'])} with first_seen fallback;"
        f" {pct(s['share_with_posted_at'])} have posted_at; {pct(s['share_posted_30d_of_visible'])} of visible jobs",
        f"  multi-source jobs (>=2 badges): {s['multi_source_jobs']:,}",
        f"  salary coverage:               {pct(s['salary_coverage'])}",
        f"  description coverage:          {pct(s['description_coverage'])}"
        f" (>=200 chars: {pct(s['description_coverage_200chars'])})",
        f"  country coverage:              {pct(s['country_coverage'])}",
        "",
        "top countries: " + ", ".join(f"{c['country']} {c['jobs']:,}" for c in s["top_countries"]),
        "",
        f"{'source':<18}{'open_jobs':>10}{'30d strict':>12}{'30d fallback':>14}",
    ]
    for sid, v in s["jobs_per_source"].items():
        lines.append(
            f"{sid:<18}{v['open_jobs']:>10}{pct(v['share_posted_30d_strict']):>12}"
            f"{pct(v['share_posted_30d_fallback']):>14}"
        )
    return "\n".join(lines)
