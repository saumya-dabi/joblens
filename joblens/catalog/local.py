"""Public jobs copied into the user database on first touch (DR-033).

With JOBLENS_CATALOG=pg the served catalog (Postgres `cjobs` + Turso `jdesc`) holds the public jobs and the user
database (Turso, joblens.dbx) holds people's data. The user tables reference `jobs(id)` (saved_jobs, user_jobs,
fit_reports, match_cache, job_sources) and dozens of queries join them. Instead of rewriting each join, a public job
is copied into the user database's `jobs` table the first time someone opens, saves, tracks, fit-checks or reranks
it; from then on the existing SQL works unchanged. Private jobs (owner set) are created in the user database itself,
with ids from PRIVATE_ID_BASE up so they never collide with catalog ids.

Without the catalog (plain SQLite with every job local) every function here is a no-op.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from typing import Any

from joblens.catalog.backend import catalog_enabled, get_backend

log = logging.getLogger(__name__)

PRIVATE_ID_BASE = 1_000_000_000_000
LOCAL_COLS = (
    "id", "fingerprint", "canonical_url", "title", "company_name", "location_raw", "city", "region", "country_code",
    "workplace", "employment_type", "seniority", "salary_min", "salary_max", "salary_currency", "salary_period",
    "description_text", "apply_url", "posted_at", "first_seen_at", "applicant_count",
)  # fmt: skip


def ensure_jobs(conn: sqlite3.Connection, ids: Iterable[int | None]) -> set[int]:
    """The ids that exist in the user database after copying any missing public ones from the catalog."""
    want = {int(i) for i in ids if i is not None}
    if not want:
        return set()
    marks = ",".join("?" * len(want))
    have = {
        int(r[0]) for r in conn.execute(f"SELECT id FROM jobs WHERE id IN ({marks})", tuple(want)).fetchall()
    }
    missing = sorted(want - have)
    if not missing or not catalog_enabled():
        return have
    try:
        backend = get_backend()
        rows = backend.fetch_jobs(missing)
        srcs = _catalog_sources(backend, list(rows))
    except Exception as exc:  # the catalog is down: callers see the job as missing, as before
        log.warning("catalog copy failed", extra={"error": type(exc).__name__, "jobs": len(missing)})
        return have
    for jid, row in rows.items():
        _insert_job(conn, jid, row, srcs.get(jid, []))
    return have | set(rows)


def ensure_job(conn: sqlite3.Connection, job_id: int | None) -> bool:
    return job_id is not None and int(job_id) in ensure_jobs(conn, [job_id])


def public_id_for_url(conn: sqlite3.Connection, canonical_url: str | None) -> int | None:
    """A public, open job with this canonical URL: the local copy first, else the catalog (copied in)."""
    if not canonical_url:
        return None
    row = conn.execute(
        "SELECT id FROM jobs WHERE canonical_url = ? AND owner_user_id IS NULL AND closed_at IS NULL",
        (canonical_url,),
    ).fetchone()
    if row is not None:
        return int(row[0])
    if not catalog_enabled():
        return None
    try:
        hit = (
            get_backend()
            .pg.execute(
                "SELECT id FROM cjobs WHERE canonical_url = %s ORDER BY fresh_at DESC NULLS LAST LIMIT 1",
                (canonical_url,),
            )
            .fetchone()
        )
    except Exception as exc:
        log.warning("catalog url lookup failed", extra={"error": type(exc).__name__})
        return None
    if hit is None:
        return None
    return int(hit[0]) if ensure_job(conn, int(hit[0])) else None


def next_private_id(conn: sqlite3.Connection) -> int | None:
    """Id for a new private job in catalog mode (None: let SQLite assign it, the all-local layout)."""
    if not catalog_enabled():
        return None
    row = conn.execute("SELECT MAX(id) FROM jobs WHERE id >= ?", (PRIVATE_ID_BASE,)).fetchone()
    return max(PRIVATE_ID_BASE, int(row[0] or 0) + 1)


def _catalog_sources(backend: Any, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not ids:
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for jid, sources, canon in backend.pg.execute(
        "SELECT id, sources, canonical_url FROM cjobs WHERE id = ANY(%s)", (ids,)
    ).fetchall():
        out[int(jid)] = [{"id": s["id"], "url": s.get("url", canon)} for s in sources or []]
    return out


def _insert_job(
    conn: sqlite3.Connection, jid: int, row: dict[str, Any], sources: list[dict[str, Any]]
) -> None:
    values = {c: row.get(c) for c in LOCAL_COLS}
    values["id"] = jid
    values["fingerprint"] = f"catalog:{jid}"
    for c in ("posted_at", "first_seen_at"):
        v = values.get(c)
        if v is not None and not isinstance(v, str):
            values[c] = v.isoformat().replace("+00:00", "Z")
    if values.get("first_seen_at") is None:
        values["first_seen_at"] = values.get("posted_at")
    cols = [
        c
        for c in LOCAL_COLS
        if values.get(c) is not None or c in ("id", "fingerprint", "title", "company_name")
    ]
    conn.execute(
        f"INSERT OR IGNORE INTO jobs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
        tuple(values[c] if values[c] is not None else "" for c in cols),
    )
    for s in sources:
        conn.execute("INSERT OR IGNORE INTO sources (id, kind) VALUES (?, 'aggregator')", (s["id"],))
        conn.execute(
            "INSERT OR IGNORE INTO job_sources (job_id, source_id, external_id, source_url) VALUES (?, ?, ?, ?)",
            (jid, s["id"], f"catalog:{jid}", s.get("url")),
        )
