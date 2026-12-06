"""Push the visible jobs from the ingest SQLite database (and its vector store) to the slim catalog.

One pass: read every visible job, build its catalog row and a content hash, compare with the hashes Postgres holds,
then write only what changed. Order keeps the stores consistent for readers: new and changed jobs go to Turso
(vectors, descriptions) before Postgres (which makes them searchable); removed jobs leave Postgres before Turso.
A job without a title vector is still synced (keyword channel only), exactly as the SQLite path serves it.

Run where the ingest database lives: `joblens catalog-sync` (see cli.py).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from joblens.catalog.pg import RAW_COLS
from joblens.ingest.freshness import visible_where
from joblens.match.retrieve import _REGION_RX, annual_top
from joblens.match.score import norm_city, parse_ts
from joblens.match.vectors import VectorIndex

log = logging.getLogger(__name__)

TURSO_BATCH = 200
TURSO_THREADS = 2  # Turso serialises writes; more threads only queue (and time out)
READ_CHUNK = 20_000
WRITE_CHUNK = 5_000  # changed jobs per Turso-then-Postgres step


class Store(Protocol):
    def hashes(self) -> dict[int, int]: ...
    def upsert(self, rows: list[Mapping[str, Any]], batch: int = ...) -> int: ...
    def delete(self, ids: Iterable[int], batch: int = ...) -> int: ...
    def set_meta(self, key: str, value: str) -> None: ...


class Pipeline(Protocol):
    def pipeline(self, stmts: list[tuple[str, list[Any]]]) -> list[dict[str, Any]]: ...


@dataclass
class SyncReport:
    visible: int = 0
    stopped: bool = False
    upserted: int = 0
    deleted: int = 0
    unchanged: int = 0
    no_title_vec: int = 0
    secs: float = 0.0
    timing: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _bits(vec: np.ndarray | None) -> str | None:
    if vec is None:
        return None
    return "".join("1" if x > 0 else "0" for x in np.asarray(vec, dtype=np.float32).reshape(-1))


def _f16(vec: np.ndarray | None) -> bytes | None:
    return None if vec is None else np.asarray(vec, dtype=np.float16).tobytes()


def build_row(
    job: Mapping[str, Any],
    sources: list[dict[str, Any]],
    title_vec: np.ndarray | None,
    body_vec: np.ndarray | None,
) -> dict[str, Any]:
    """The cjobs row (raw + derived) for one visible job, with its content hash."""
    row: dict[str, Any] = {c: job.get(c) for c in RAW_COLS}
    fresh = parse_ts(job.get("posted_at") or job.get("first_seen_at"))
    row["fresh_at"] = fresh
    row["sal_top"] = annual_top(job)
    row["sal_cur"] = (job.get("salary_currency") or "").upper()[:3]
    reg = None
    if job.get("workplace") == "remote" and not job.get("country_code") and job.get("location_raw"):
        # the region words, not their countries (retrieve.remote_regions unions them): query.filter_sql expands the
        # user's countries to the words instead, which is the same test at a tenth of the bytes
        reg = sorted(set(_REGION_RX.findall(job["location_raw"].lower()))) or None
    row["remote_regions"] = reg
    row["city_norm"] = norm_city(job.get("city"))[:40]
    canon = job.get("canonical_url")
    row["sources"] = [{"id": s["id"]} if s.get("url") == canon else s for s in sources]
    row["title_bits"] = _bits(title_vec)
    h = hashlib.sha1(usedforsecurity=False)
    h.update(json.dumps([row[c] for c in RAW_COLS], default=str, ensure_ascii=False).encode())
    h.update(json.dumps(sources, ensure_ascii=False).encode())
    h.update(hashlib.sha1((job.get("description_text") or "").encode(), usedforsecurity=False).digest())
    h.update(_f16(title_vec) or b"-")
    h.update(_f16(body_vec) or b"-")
    row["content_hash"] = int.from_bytes(h.digest()[:8], "big", signed=True)
    return row


def filter_row(row: Mapping[str, Any]) -> tuple[Any, Any, Any, Any, Any, Any]:
    """A cjobs row's hard-filter columns, in the order catalog/bits.py packs them (bits.FilterRow)."""
    return (row["fresh_at"], row["country_code"], row["workplace"], row["employment_type"], row["seniority"],
            row["remote_regions"])  # fmt: skip


def _sources(conn: sqlite3.Connection, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    seen: set[tuple[int, str]] = set()
    for jid, sid, url in conn.execute(
        "SELECT job_id, source_id, source_url FROM job_sources WHERE job_id IN (SELECT value FROM json_each(?))"
        " AND gone_at IS NULL ORDER BY first_seen_at, source_id",
        (json.dumps(ids),),
    ):
        if (jid, sid) in seen:
            continue
        seen.add((jid, sid))
        out.setdefault(int(jid), []).append({"id": sid, "url": url})
    return out


def _vec(index: VectorIndex, which: str, pos: int) -> np.ndarray | None:
    if pos < 0:
        return None
    row = int((index.title_row if which == "title" else index.body_row)[pos])
    if row < 0:
        return None
    segs = index.title_segs if which == "title" else index.body_segs
    for seg in segs:
        if row < seg.shape[0]:
            return np.asarray(seg[row], dtype=np.float32)
        row -= seg.shape[0]
    return None


def iter_rows(
    conn: sqlite3.Connection, index: VectorIndex, chunk: int = READ_CHUNK
) -> Iterator[tuple[dict[str, Any], bytes | None, bytes | None, str | None]]:
    """(cjobs row, title f16, body f16, description) for every visible job, in id order."""
    w, p = visible_where()
    cols = ", ".join((*RAW_COLS, "description_text"))
    cur = conn.execute(f"SELECT {cols} FROM jobs WHERE {w} AND owner_user_id IS NULL ORDER BY id", p)
    names = [d[0] for d in cur.description]
    while True:
        batch = cur.fetchmany(chunk)
        if not batch:
            return
        jobs = [dict(zip(names, r, strict=True)) for r in batch]
        ids = [int(j["id"]) for j in jobs]
        srcs = _sources(conn, ids)
        pos = index.positions(np.asarray(ids, dtype=np.int64))
        for j, ps in zip(jobs, pos.tolist(), strict=True):
            if parse_ts(j.get("posted_at") or j.get("first_seen_at")) is None:
                continue  # never served (violations() calls it stale)
            tv, bv = _vec(index, "title", ps), _vec(index, "body", ps)
            yield (
                build_row(j, srcs.get(int(j["id"]), []), tv, bv),
                _f16(tv),
                _f16(bv),
                j.get("description_text"),
            )


def pack_desc(text: str | None) -> bytes | None:
    """Descriptions are most of the catalog's bytes (~6.5 KB of ~8 KB a job); zlib keeps the full catalog inside
    Turso's free storage."""
    return None if not text else zlib.compress(text.encode("utf-8"), 6)


def unpack_desc(blob: bytes | None) -> str | None:
    return None if not blob else zlib.decompress(blob).decode("utf-8")


def _turso_put(turso: Pipeline, items: list[tuple[int, bytes | None, bytes | None, str | None]]) -> None:
    stmts: list[tuple[str, list[Any]]] = []
    for jid, tv, bv, desc in items:
        stmts.append(("INSERT OR REPLACE INTO jvec (job_id, title, body) VALUES (?, ?, ?)", [jid, tv, bv]))
        stmts.append(
            ("INSERT OR REPLACE INTO jdesc (job_id, description_z) VALUES (?, ?)", [jid, pack_desc(desc)])
        )
    turso.pipeline(stmts)


def _turso_del(turso: Pipeline, ids: list[int]) -> None:
    marks = ",".join("?" * len(ids))
    turso.pipeline(
        [
            (f"DELETE FROM jvec WHERE job_id IN ({marks})", ids),
            (f"DELETE FROM jdesc WHERE job_id IN ({marks})", ids),
        ]
    )


def _batches(xs: list[Any], n: int) -> list[list[Any]]:
    return [xs[i : i + n] for i in range(0, len(xs), n)]


def sync(
    conn: sqlite3.Connection,
    index: VectorIndex,
    store: Store,
    turso: Pipeline,
    *,
    dry_run: bool = False,
    turso_writes: bool = True,
    threads: int = TURSO_THREADS,
    progress: Callable[[str], None] | None = None,
    deadline: float | None = None,
    collect: list[tuple[int, str, str, tuple]] | None = None,
) -> SyncReport:
    """`deadline` (time.monotonic()): stop between chunks once passed, leaving removals and last_sync for a later run;
    what was written stays, and the next run's diff picks up the rest. `collect` receives (id, title_bits, city_norm,
    hard-filter columns) of every visible job with a title vector, for the in-memory dense index (catalog/bits.py)."""
    rep = SyncReport()
    t0 = time.perf_counter()
    say = progress or (lambda m: log.info(m))
    old = store.hashes()
    rep.timing["read_hashes_s"] = round(time.perf_counter() - t0, 1)
    changed_rows: list[dict[str, Any]] = []
    changed_blobs: list[tuple[int, bytes | None, bytes | None, str | None]] = []
    keep: set[int] = set()
    t = time.perf_counter()
    for row, tv, bv, desc in iter_rows(conn, index):
        jid = int(row["id"])
        keep.add(jid)
        rep.visible += 1
        if row["title_bits"] is None:
            rep.no_title_vec += 1
        elif collect is not None:
            collect.append((jid, row["title_bits"], row["city_norm"], filter_row(row)))
        if old.get(jid) == row["content_hash"]:
            rep.unchanged += 1
            continue
        changed_rows.append(row)
        changed_blobs.append((jid, tv, bv, desc))
    gone = sorted(set(old) - keep)
    rep.timing["diff_s"] = round(time.perf_counter() - t, 1)
    say(f"visible {rep.visible}, changed {len(changed_rows)}, gone {len(gone)}")
    if dry_run:
        rep.upserted, rep.deleted = len(changed_rows), len(gone)
        rep.secs = round(time.perf_counter() - t0, 1)
        return rep
    # In chunks, each one Turso then Postgres: a run stopped part-way (a CI time limit on the first full load) keeps
    # what it finished, and the next run's diff resumes from there instead of starting over.
    turso_s = pg_s = 0.0
    with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
        for lo in range(0, len(changed_rows), WRITE_CHUNK):
            if deadline is not None and time.monotonic() > deadline:
                rep.stopped = True
                say(
                    f"time budget reached after {rep.upserted} of {len(changed_rows)}; the next run continues"
                )
                break
            t = time.perf_counter()
            if turso_writes:
                blobs = changed_blobs[lo : lo + WRITE_CHUNK]
                list(ex.map(lambda b: _turso_put(turso, b), _batches(blobs, TURSO_BATCH)))
            turso_s += time.perf_counter() - t
            t = time.perf_counter()
            rep.upserted += store.upsert(changed_rows[lo : lo + WRITE_CHUNK])
            pg_s += time.perf_counter() - t
            if len(changed_rows) > WRITE_CHUNK:
                say(f"written {min(lo + WRITE_CHUNK, len(changed_rows))} of {len(changed_rows)}")
    rep.timing["turso_put_s"] = round(turso_s, 1)
    rep.timing["pg_upsert_s"] = round(pg_s, 1)
    if rep.stopped:
        rep.secs = round(time.perf_counter() - t0, 1)
        return rep
    t = time.perf_counter()
    if gone:
        rep.deleted = store.delete(gone)
        with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
            list(ex.map(lambda b: _turso_del(turso, b), _batches(gone, 500)))
    rep.timing["delete_s"] = round(time.perf_counter() - t, 1)
    store.set_meta(
        "last_sync", json.dumps({"visible": rep.visible, "upserted": rep.upserted, "deleted": rep.deleted})
    )
    rep.secs = round(time.perf_counter() - t0, 1)
    return rep


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "catalog-sync", help="push visible jobs to the slim served catalog (Postgres + Turso, DR-032)"
    )
    p.add_argument("--dry-run", action="store_true", help="diff only, write nothing")
    p.add_argument("--migrate", action="store_true", help="create the catalog tables first (idempotent)")
    p.add_argument("--threads", type=int, default=TURSO_THREADS)
    p.add_argument(
        "--max-minutes", type=float, default=None, help="stop writing after this long (resume next run)"
    )
    p.add_argument(
        "--bits-only",
        action="store_true",
        help="rebuild the in-memory dense index and the landing stats from the served catalog, nothing else",
    )
    p.add_argument(
        "--pg-only",
        action="store_true",
        help="write Postgres only (rebuild after a Postgres schema change; Turso must already hold the same jobs)",
    )
    p.set_defaults(func=cmd_catalog_sync)


def cmd_catalog_sync(args: Any) -> int:
    from joblens.catalog import bits as bits_mod
    from joblens.catalog.pg import PgStore, connect
    from joblens.catalog.turso import Turso
    from joblens.config import get_settings
    from joblens.match.vectors import load_index
    from joblens.web import stats as stats_mod

    store = PgStore(connect())
    turso = Turso()
    if args.bits_only:
        out = {"bits": bits_mod.publish_from_pg(store.conn, turso)}
        st = stats_mod.stats_from_pg(store.conn)
        store.set_meta("stats", json.dumps(st))
        out["stats"] = {k: v for k, v in st.items() if k != "sources"}
        print(json.dumps(out))
        return 0
    path = get_settings().db_path
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    if args.migrate:
        store.migrate()
        turso.migrate()
    collect: list[tuple[int, str, str, tuple]] = []
    rep = sync(
        conn,
        load_index(),
        store,
        turso,
        dry_run=args.dry_run,
        turso_writes=not args.pg_only,
        threads=args.threads,
        progress=print,
        deadline=None if args.max_minutes is None else time.monotonic() + args.max_minutes * 60,
        collect=collect,
    )
    out = rep.as_dict()
    if not args.dry_run and not rep.stopped:
        # the landing page's figures, from the collector's own database (index-backed there, ~30 ms each)
        st = stats_mod.compute_sqlite(conn) | {"open_jobs": rep.visible, "catalog_jobs": rep.visible}
        store.set_meta("stats", json.dumps(st))
        if rep.upserted or rep.deleted or not bits_mod.has_filters(turso):
            ids = [c[0] for c in collect]
            packed = (
                np.stack([bits_mod.pack_str(c[1]) for c in collect])
                if collect
                else np.zeros((0, 48), np.uint8)
            )
            out["bits"] = bits_mod.publish(
                turso, ids, packed, [c[2] or None for c in collect], [c[3] for c in collect]
            )
    if not args.dry_run:
        out["pg_bytes"] = store.size_bytes()
    print(json.dumps(out))
    return 0
