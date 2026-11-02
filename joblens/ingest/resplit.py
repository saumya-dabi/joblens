"""One-off (re-runnable) re-split of merged jobs under the current merge rules.

Jobs merged before the store vetoes existed (evals/dedupe/PROD_CHECK.md) are still one row. This pass walks every
public job with two or more source badges, rebuilds each badge's own view of the posting, re-applies the store's rules
(`is_duplicate`, then `veto_reason`) badge by badge in insertion order, and moves badges that would no longer merge
into new `jobs` rows. The first-inserted (primary) badge keeps the job id, so saved jobs, match cache entries and links
stay on the same id. FTS rows follow through the jobs triggers.

Badge views, best first:
1. `refetch`: the badge's posting re-fetched from its board and re-normalized through the connector
   (`joblens.ingest.normalize`), with its full text. Fetched once per board by `refetch_boards` into a gzip cache
   under `.cache/resplit/` (Greenhouse, Lever, Ashby, Workable, Recruitee: one request returns the whole board).
2. `snapshot`: the `_badge` snapshot the store keeps in `job_sources.raw_json` (title, place, date, no full text).
3. `inherited`: the merged row's own fields. The row was created from the primary badge, so this is exact for it;
   for other badges it only says "this matched at merge time".
The badge's requisition id always comes from its own connector extras.

A badge only leaves its job on positive evidence: a veto (different region, different non-Latin title words, same
board with non-identical text, different requisition ids on any board) or an `is_duplicate` "no" that does not depend on missing
text. When text is missing on either side, a "no" that text could have turned into a "yes" keeps the badge where it is.
Running it again with the same inputs splits nothing (idempotent); badges whose views improve later (fresh snapshots)
are re-judged.

    joblens resplit --dry-run [--limit N] [--refetch]
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import re
import sqlite3
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from joblens.config import PROJECT_ROOT
from joblens.ingest.dedupe import description_similarity, is_duplicate, normalize_title
from joblens.ingest.geo import parse_location
from joblens.ingest.normalize import fingerprint, normalize
from joblens.ingest.store import (
    _STRONG,
    _req_id,
    identical_listing,
    now_iso,
    req_conflict,
    sane_posted_at,
    veto_reason,
)

log = logging.getLogger("joblens.resplit")

BATCH = 500  # jobs per write transaction
BUSY_TIMEOUT_MS = 60_000
CACHE_DIR = PROJECT_ROOT / ".cache" / "resplit"
BOARD_SOURCES = (
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "recruitee",
)  # one request returns the whole board
# is_duplicate "no" answers that a missing description could have turned into "yes".
_TEXT_DEPENDENT_NO = ("vague location, no text", "different title")

_VIEW_FIELDS = (
    "title",
    "company_name",
    "location_raw",
    "city",
    "region",
    "country_code",
    "workplace",
    "canonical_url",
    "description_text",
    "posted_at",
    "apply_url",
    "employment_type",
    "seniority",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
)


# --- badge views ----------------------------------------------------------------------------------------------


def _board(external_id: str) -> str:
    return external_id.split(":", 1)[0]


def _cache_path(cache_dir: Path, source_id: str, board: str) -> Path:
    return cache_dir / source_id / (re.sub(r"[^A-Za-z0-9._-]", "_", board) + ".json.gz")


@lru_cache(maxsize=64)
def _load_board(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _parse_raw(raw_json: str | None) -> dict:
    if not raw_json:
        return {}
    try:
        out = json.loads(raw_json)
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def _row_view(row: sqlite3.Row | dict) -> dict:
    keys = set(row.keys())  # sqlite3.Row: `in` tests values, not column names
    return {k: row[k] for k in _VIEW_FIELDS if k in keys}


def badge_view(badge: sqlite3.Row | dict, row: sqlite3.Row | dict, cache_dir: Path | None) -> dict:
    """This badge's own view of the posting (see the module docstring for the three kinds)."""
    raw = _parse_raw(badge["raw_json"])
    extras = {k: v for k, v in raw.items() if k != "_badge"}
    base = {
        "source_id": badge["source_id"],
        "external_id": badge["external_id"],
        "source_url": badge["source_url"],
        "raw": extras,
    }
    if cache_dir is not None and badge["source_id"] in BOARD_SOURCES:
        board = _load_board(str(_cache_path(cache_dir, badge["source_id"], _board(badge["external_id"]))))
        v = (board.get("views") or {}).get(badge["external_id"])
        if v:
            view = {k: v.get(k) for k in _VIEW_FIELDS}
            view["description_text"] = view["description_text"] or None
            view["company_name"] = row[
                "company_name"
            ]  # one company per merged row; names drift (seed renames)
            return {**base, **view, "raw": v.get("raw") or extras, "how": "refetch"}
    snap = raw.get("_badge")
    if isinstance(snap, dict) and snap.get("title"):
        same_place = (snap.get("location_raw"), snap.get("city"), snap.get("country_code")) == (
            row["location_raw"],
            row["city"],
            row["country_code"],
        )
        if "region" in snap:  # stored since S4: the region the store judged with
            region = snap["region"]
        elif same_place:
            region = row["region"]
        else:
            region = parse_location(
                snap.get("location_raw"), city=snap.get("city"), country=snap.get("country_code")
            ).region
        text = row["description_text"] or ""
        owns_text = (
            bool(text) and snap.get("desc_len") == len(text) and text.startswith(snap.get("desc_head") or "")
        )
        view = _row_view(row)
        view.update({k: snap.get(k) for k in ("title", "location_raw", "city", "country_code", "workplace")})
        view.update(
            region=region,
            canonical_url=snap.get("canonical_url"),
            posted_at=snap.get("posted_at") or row["posted_at"],
            description_text=text if owns_text else None,
            company_name=row["company_name"],
        )
        return {**base, **view, "how": "snapshot"}
    view = _row_view(row)
    view["canonical_url"] = None  # the row's URL and text belong to whichever badge supplied them
    view["description_text"] = None
    return {**base, **view, "how": "inherited"}


# --- the pairwise decision ------------------------------------------------------------------------------------


def merge_decision(
    b: dict, anchor: dict, same_board: dict | None, group: Iterable[dict] | None = None
) -> tuple[str, str]:
    """('merge' | 'split' | 'unknown', reason) for badge `b` joining a group led by `anchor`; `same_board` is the
    group's first badge from b's source (the store's same-board check), or None; `group` is every badge already in
    the group (default: the anchor). A requisition id that differs from all of the group's is a hard blocker unless
    b is the identical listing (same board, title, location string and text) of a group member."""
    dup, why = is_duplicate(b, anchor)
    if dup and why in _STRONG:
        return "merge", why
    members = list(group) if group is not None else [anchor]
    if req_conflict(_req_id(b.get("raw")), (_req_id(m.get("raw")) for m in members)) and not any(
        m["source_id"] == b["source_id"] and identical_listing(b, m) for m in members
    ):
        return "split", "different requisition id"
    if not dup:
        text_missing = description_similarity(b, anchor) is None
        if text_missing and why.startswith(_TEXT_DEPENDENT_NO):
            return "unknown", why
        return "split", why
    veto = veto_reason(
        SimpleNamespace(**b), anchor, False, None
    )  # region, non-Latin words vs the group's row
    if veto is None and same_board is not None:
        veto = veto_reason(SimpleNamespace(**b), same_board, True, _req_id(same_board.get("raw")))
    if veto:
        return "split", veto
    return "merge", why


def joins_group(new: dict, members: list[dict]) -> tuple[bool, str]:
    """Would badge view `new` stay in a job whose badges (insertion order, primary first) have these views? The
    rule plan_groups applies to each badge after the primary, so the store can ask it at ingest time and a later
    resplit finds nothing to split (scorecard S4)."""
    same = next((m for m in members if m["source_id"] == new["source_id"]), None)
    verdict, why = merge_decision(new, members[0], same, members)
    return verdict != "split", why


def job_badge_views(conn: sqlite3.Connection, row: sqlite3.Row | dict) -> list[dict]:
    """Every badge's own view (stored snapshot or inherited; no re-fetch) of public job `row`, insertion order."""
    badges = conn.execute(
        "SELECT source_id, external_id, source_url, raw_json FROM job_sources WHERE job_id = ? ORDER BY rowid",
        (row["id"],),
    ).fetchall()
    return [badge_view(b, row, None) for b in badges]


def ingest_view(job) -> dict:
    """A freshly normalized posting (store Job) as a badge view: the connector's own fields and full text."""
    return {
        **_view_of(job),
        "description_text": job.description_text or None,
        "source_id": job.source_id,
        "external_id": job.external_id,
        "source_url": job.source_url,
        "how": "ingest",
    }


def plan_groups(views: list[dict]) -> list[list[tuple[dict, str]]]:
    """Group badges (insertion order) the way the store would have merged them: each badge joins the first group
    it merges with (or can't be told apart from); otherwise it starts a new group. Group 0 holds the primary."""
    groups: list[list[tuple[dict, str]]] = [[(views[0], "primary")]]
    for v in views[1:]:
        placed = False
        reasons = []
        for g in groups:
            anchor = g[0][0]
            same = next((m for m, _ in g if m["source_id"] == v["source_id"]), None)
            verdict, why = merge_decision(v, anchor, same, [m for m, _ in g])
            if verdict != "split":
                g.append((v, f"{verdict}: {why}"))
                placed = True
                break
            reasons.append(why)
        if not placed:
            groups.append([(v, f"split: {reasons[0]}")])
    return groups


# --- the pass -------------------------------------------------------------------------------------------------


@dataclass
class ResplitStats:
    jobs_checked: int = 0
    jobs_split: int = 0
    badges_moved: int = 0
    new_jobs: int = 0
    skipped_changed: int = 0  # badge set changed between read and write (concurrent ingest)
    views: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    reasons: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    dry_run: bool = False

    def as_dict(self) -> dict:
        d = asdict(self)
        d["views"] = dict(self.views)
        d["reasons"] = dict(sorted(self.reasons.items(), key=lambda kv: -kv[1]))
        return d


_JOB_COLS = (
    "id, fingerprint, canonical_url, title, company_id, company_name, location_raw, city, region, country_code,"
    " workplace, employment_type, seniority, salary_min, salary_max, salary_currency, salary_period,"
    " description_text, apply_url, posted_at, first_seen_at, last_seen_at, closed_at, applicant_count, title_key"
)


def multi_badge_job_ids(conn: sqlite3.Connection) -> list[int]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT js.job_id FROM job_sources js JOIN jobs j ON j.id = js.job_id WHERE j.owner_user_id IS NULL"
            " GROUP BY js.job_id HAVING COUNT(*) >= 2 ORDER BY js.job_id"
        )
    ]


def _badges(conn: sqlite3.Connection, job_ids: list[int]) -> dict[int, list[sqlite3.Row]]:
    out: dict[int, list[sqlite3.Row]] = defaultdict(list)
    marks = ",".join("?" * len(job_ids))
    for r in conn.execute(
        "SELECT rowid AS rid, job_id, source_id, external_id, source_url, first_seen_at, last_seen_at, gone_at,"
        f" raw_json FROM job_sources WHERE job_id IN ({marks}) ORDER BY job_id, rowid",
        job_ids,
    ):
        out[r["job_id"]].append(r)
    return out


def _new_row(row: sqlite3.Row, group: list[tuple[dict, str]], badges: dict[tuple, sqlite3.Row]) -> dict:
    anchor = group[0][0]
    rows = [badges[(v["source_id"], v["external_id"])] for v, _ in group]
    live = any(b["gone_at"] is None for b in rows)
    closed_at = None if live else (row["closed_at"] or max(b["gone_at"] for b in rows))
    own_text = max((v["description_text"] for v, _ in group if v["description_text"]), key=len, default=None)
    fp = fingerprint(
        row["company_name"],
        anchor["title"],
        anchor["city"],
        anchor["country_code"],
        anchor["workplace"] or "",
    )
    return {
        "fingerprint": f"{fp}:{anchor['source_id']}:{anchor['external_id']}",
        "canonical_url": anchor["canonical_url"],
        "title": anchor["title"],
        "company_id": row["company_id"],
        "company_name": row["company_name"],
        "location_raw": anchor["location_raw"],
        "city": anchor["city"],
        "region": anchor["region"],
        "country_code": anchor["country_code"],
        "workplace": anchor["workplace"],
        "employment_type": anchor.get("employment_type") or row["employment_type"],
        "seniority": anchor.get("seniority") or row["seniority"],
        "salary_min": anchor.get("salary_min"),
        "salary_max": anchor.get("salary_max"),
        "salary_currency": anchor.get("salary_currency"),
        "salary_period": anchor.get("salary_period"),
        "description_text": own_text or row["description_text"],
        "apply_url": anchor.get("apply_url") or anchor.get("source_url") or row["apply_url"],
        "posted_at": sane_posted_at(anchor.get("posted_at"), now_iso()) or row["posted_at"],
        "first_seen_at": min(b["first_seen_at"] for b in rows),
        "last_seen_at": max(b["last_seen_at"] for b in rows),
        "closed_at": closed_at,
        "applicant_count": None,
        "title_key": normalize_title(anchor["title"]),
    }


def _apply(conn: sqlite3.Connection, job_id: int, row: sqlite3.Row, groups, badges) -> list[int]:
    new_ids = []
    for g in groups[1:]:
        rec = _new_row(row, g, badges)
        fp, n = rec["fingerprint"], 1
        while conn.execute("SELECT 1 FROM jobs WHERE fingerprint = ?", (rec["fingerprint"],)).fetchone():
            n += 1
            rec["fingerprint"] = f"{fp}#{n}"
        cols = ",".join(rec)
        cur = conn.execute(
            f"INSERT INTO jobs({cols}) VALUES ({','.join('?' * len(rec))})", tuple(rec.values())
        )
        new_id = cur.lastrowid
        new_ids.append(new_id)
        for v, _ in g:
            conn.execute(
                "UPDATE job_sources SET job_id = ? WHERE source_id = ? AND external_id = ? AND job_id = ?",
                (new_id, v["source_id"], v["external_id"], job_id),
            )
    # The kept row: its own text if a moved badge had supplied it (the store keeps the longest), last seen,
    # open/closed.
    keep = [badges[(v["source_id"], v["external_id"])] for v, _ in groups[0]]
    moved_texts = {v["description_text"] for g in groups[1:] for v, _ in g if v["description_text"]}
    own_text = None
    if row["description_text"] in moved_texts:
        own_text = max(
            (v["description_text"] for v, _ in groups[0] if v["description_text"]), key=len, default=None
        )
    live = any(b["gone_at"] is None for b in keep)
    conn.execute(
        "UPDATE jobs SET last_seen_at = ?,"
        " closed_at = CASE WHEN ? THEN NULL ELSE COALESCE(closed_at, ?) END,"
        " description_text = CASE WHEN ? IS NOT NULL AND ? != COALESCE(description_text, '') THEN ?"
        "   ELSE description_text END"
        " WHERE id = ?",
        (
            max(b["last_seen_at"] for b in keep),
            live,
            max((b["gone_at"] or "") for b in keep) or now_iso(),
            own_text,
            own_text,
            own_text,
            job_id,
        ),
    )
    return new_ids


def resplit(
    conn: sqlite3.Connection,
    dry_run: bool = False,
    limit: int | None = None,
    cache_dir: Path | None = CACHE_DIR,
    batch: int = BATCH,
    job_ids: Iterable[int] | None = None,
    audit: Callable[[dict], Any] | None = None,
) -> dict:
    """Walk multi-badge public jobs and split the badges the current rules would not merge. Commits every `batch`
    jobs in its own short write transaction; `audit` receives one record per split job."""
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    stats = ResplitStats(dry_run=dry_run)
    ids = list(job_ids) if job_ids is not None else multi_badge_job_ids(conn)
    if limit is not None:
        ids = ids[:limit]
    for i in range(0, len(ids), batch):
        chunk = ids[i : i + batch]
        rows = {
            r["id"]: r
            for r in conn.execute(
                f"SELECT {_JOB_COLS} FROM jobs WHERE id IN ({','.join('?' * len(chunk))}) AND owner_user_id IS NULL",
                chunk,
            )
        }
        badges_by_job = _badges(conn, chunk)
        plans = []
        for job_id in chunk:
            bl = badges_by_job.get(job_id) or []
            if job_id not in rows or len(bl) < 2:
                continue
            stats.jobs_checked += 1
            views = [badge_view(b, rows[job_id], cache_dir) for b in bl]
            for v in views:
                stats.views[v["how"]] += 1
            groups = plan_groups(views)
            if len(groups) > 1:
                plans.append((job_id, groups, {(b["source_id"], b["external_id"]): b for b in bl}))
        if not plans:
            continue
        if dry_run:
            for job_id, groups, _ in plans:
                _count(stats, groups)
                if audit:
                    audit(_audit_rec(job_id, groups, None))
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for job_id, groups, badges in plans:
                current = {
                    (r[0], r[1])
                    for r in conn.execute(
                        "SELECT source_id, external_id FROM job_sources WHERE job_id = ?", (job_id,)
                    )
                }
                if current != set(badges):
                    stats.skipped_changed += 1
                    continue
                row = conn.execute(f"SELECT {_JOB_COLS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
                new_ids = _apply(conn, job_id, row, groups, badges)
                _count(stats, groups)
                if audit:
                    audit(_audit_rec(job_id, groups, new_ids))
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        log.info("resplit batch", extra={"done": i + len(chunk), "of": len(ids), "split": stats.jobs_split})
    return stats.as_dict()


def _count(stats: ResplitStats, groups) -> None:
    stats.jobs_split += 1
    stats.new_jobs += len(groups) - 1
    for g in groups[1:]:
        stats.badges_moved += len(g)
        stats.reasons[re.sub(r"\(.*?\)", "", g[0][1]).removeprefix("split: ").strip()] += 1


def _audit_rec(job_id: int, groups, new_ids: list[int] | None) -> dict:
    return {
        "job_id": job_id,
        "new_job_ids": new_ids,
        "groups": [
            [
                {
                    "badge": f"{v['source_id']}:{v['external_id']}",
                    "view": v["how"],
                    "title": v["title"],
                    "why": w,
                }
                for v, w in g
            ]
            for g in groups
        ],
    }


# --- refetch: the connector's normalize path, one request per board ---------------------------------------------


def boards_to_refetch(
    conn: sqlite3.Connection, sources: Iterable[str] = BOARD_SOURCES
) -> dict[str, list[str]]:
    """Boards of the given sources that hold a badge of a multi-badge public job."""
    srcs = tuple(sources)
    out: dict[str, set[str]] = defaultdict(set)
    for r in conn.execute(
        "SELECT js.source_id, js.external_id FROM job_sources js WHERE js.source_id IN"
        f" ({','.join('?' * len(srcs))}) AND js.job_id IN (SELECT x.job_id FROM job_sources x"
        "   JOIN jobs j ON j.id = x.job_id WHERE j.owner_user_id IS NULL GROUP BY x.job_id HAVING COUNT(*) >= 2)",
        srcs,
    ):
        if ":" in r[1]:
            out[r[0]].add(_board(r[1]))
    return {k: sorted(v) for k, v in out.items()}


def _view_of(job) -> dict:
    return {
        **{k: getattr(job, k) for k in _VIEW_FIELDS},
        "raw": job.raw or {},
    }


def refetch_boards(
    conn: sqlite3.Connection,
    cache_dir: Path = CACHE_DIR,
    sources: Iterable[str] = BOARD_SOURCES,
    limit: int | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    min_interval: float = 1.0,
) -> dict:
    """Fetch each needed board once through its connector and cache the normalized views of the postings that sit
    in multi-badge jobs. Sources run in parallel threads (different hosts); boards of one source run one at a time
    at >= `min_interval` s per host. Boards already cached are skipped, so an interrupted refetch resumes. A 429/999
    stops that source (the caller can retry hours later)."""
    from joblens.ingest.base import get_connector
    from joblens.ingest.http import PoliteClient, SourceBlocked

    needed_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    srcs = tuple(sources)
    for r in conn.execute(
        "SELECT js.source_id, js.external_id FROM job_sources js WHERE js.source_id IN"
        f" ({','.join('?' * len(srcs))}) AND js.job_id IN (SELECT x.job_id FROM job_sources x"
        "   JOIN jobs j ON j.id = x.job_id WHERE j.owner_user_id IS NULL GROUP BY x.job_id HAVING COUNT(*) >= 2)",
        srcs,
    ):
        if ":" in r[1]:
            needed_ids[(r[0], _board(r[1]))].add(r[1])
    by_source: dict[str, list[str]] = defaultdict(list)
    for sid, board in sorted(needed_ids):
        if not _cache_path(cache_dir, sid, board).exists():
            by_source[sid].append(board)
    out: dict[str, dict] = {}
    lock = threading.Lock()

    def run(sid: str, boards: list[str]) -> None:
        connector = get_connector(sid)
        opts = dict(getattr(connector, "client_options", {}))
        opts["min_interval"] = max(min_interval, opts.get("min_interval", 0))
        client = client_factory(opts) if client_factory else PoliteClient(**opts)
        res = {"boards": 0, "postings": 0, "errors": 0, "blocked": None}
        try:
            for board in boards[:limit] if limit else boards:
                try:
                    fr = connector.fetch(client, board)
                except SourceBlocked as exc:
                    res["blocked"] = str(exc)
                    break
                except Exception as exc:  # network trouble on one board: no cache file, retried next time
                    res["errors"] += 1
                    log.warning("refetch failed", extra={"source": sid, "board": board, "err": repr(exc)})
                    continue
                views = {}
                want = needed_ids[(sid, board)]
                for raw in fr.jobs:
                    if raw.external_id in want:
                        try:
                            views[raw.external_id] = _view_of(normalize(raw))
                        except Exception:
                            continue
                path = _cache_path(cache_dir, sid, board)
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                with gzip.open(tmp, "wt", encoding="utf-8") as f:
                    json.dump({"fetched_at": now_iso(), "error": fr.error, "views": views}, f)
                tmp.replace(path)
                res["boards"] += 1
                res["postings"] += len(views)
        finally:
            client.close()
            with lock:
                out[sid] = res

    threads = [threading.Thread(target=run, args=(sid, b), daemon=True) for sid, b in by_source.items()]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _load_board.cache_clear()
    return {
        "boards_needed": len(needed_ids),
        "already_cached": len(needed_ids) - sum(len(b) for b in by_source.values()),
        "by_source": out,
        "secs": round(time.monotonic() - t0, 1),
    }


# --- CLI ------------------------------------------------------------------------------------------------------


def cmd_resplit(args: argparse.Namespace) -> int:
    from joblens.config import get_settings
    from joblens.db import connect, migrate

    settings = get_settings()
    conn = connect(settings.db_path)
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    migrate(conn)
    if args.refetch:
        print(json.dumps({"refetch": refetch_boards(conn)}), flush=True)
    audit_path = Path(args.audit) if args.audit else None
    fh = audit_path.open("w", encoding="utf-8") if audit_path else None
    try:
        out = resplit(
            conn,
            dry_run=args.dry_run,
            limit=args.limit,
            audit=(lambda rec: fh.write(json.dumps(rec, ensure_ascii=False) + "\n")) if fh else None,
        )
    finally:
        if fh:
            fh.close()
    print(json.dumps(out), flush=True)
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("resplit", help="split merged jobs whose badges the current dedupe rules keep apart")
    p.add_argument("--dry-run", action="store_true", help="print counts, write nothing")
    p.add_argument("--limit", type=int, help="first N multi-badge jobs only")
    p.add_argument("--refetch", action="store_true", help="first re-fetch needed boards into .cache/resplit/")
    p.add_argument("--audit", help="write one JSON line per split job to this file")
    p.set_defaults(func=cmd_resplit)
