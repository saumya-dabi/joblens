"""CatalogBackend: what feed.rank_all needs from the catalog stores, in place of SQLite + the local vector index.

- retrieve(): the BM25-style channel (title tsquery, strict then relaxed fill), the dense channel (Hamming distance on
  title sign bits, best over the title query rows) and the local channel (dense within the user's cities), each with
  the hard filters in SQL, fused by retrieve.rrf_fuse. Candidates carry EXACT title and description cosines from the
  float16 vectors in Turso, so stage 2 scores them exactly as the SQLite path would.
- fetch_jobs(): the raw job rows from Postgres plus description_text from Turso (stage 2 and the row-wise
  re-check need it).
- request_index(): a per-request TursoVectors with the two VectorIndex methods stage 2 calls (title_sims_for,
  body_sims_for), cached so each job's vectors are read once per feed.
- attach_sources(): the badges stored with the row.

The description channel of the SQLite path (LOCAL_BODY_K) needs a scan of every description vector and has no
slim equivalent; it is dropped (measured in evals/match/SLIM_DRIFT.md).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import numpy as np

from joblens.catalog import query as Q
from joblens.catalog.bits import BitsCache, pack_vec
from joblens.catalog.sync import unpack_desc
from joblens.catalog.turso import Turso
from joblens.match.embed import DIM
from joblens.match.retrieve import (
    BM25_K,
    BM25_RELAX,
    DENSE_K,
    LOCAL_K,
    Candidate,
    FeedOptions,
    rrf_fuse,
)
from joblens.match.score import user_places
from joblens.profile.models import Preferences, Profile

LOOKUP_CHUNK = 400
COUNT_TTL_S = 300.0
log = logging.getLogger("joblens.catalog")


# Columns of the covering index cjobs_filter_x (schema.sql). A hard filter that reads only these is answered from
# the 42 MB index alone; the same lookup by primary key reads rows scattered over the 344 MB table, 2 to 4 s when
# they are cold (measured 2026-12-05, 6000 ids: 3.9 s by key, 0.96 s from the index, same rows).
def _pool_filter_sql(where: str) -> str:
    """The hard filter over a pool of candidate ids, by primary key. Only filters the in-memory index cannot
    apply reach this (salary floor, dealbreakers, a source: catalog/bits.py), so the table rows are needed."""
    return f"SELECT id FROM cjobs WHERE id = ANY(%s::bigint[]) AND {where}"


def _id_array(ids: Sequence[int]) -> str:
    """A bigint[] literal: one text parameter instead of thousands of adapted integers (0.25 s less per call)."""
    return "{" + ",".join(str(int(i)) for i in ids) + "}"


DENSE_POOL = 4000  # nearest ids ranked in memory before the Postgres filter (doubled while too few survive)
DENSE_POOL_MAX = 100_000
# The first pool when the in-memory index has already applied every filter it has a column for and Postgres checks
# only the rest (salary floor, dealbreakers, a source): most rows pass, so a little over k is enough. Each id asked
# is a row read by primary key, slow when cold.
RESIDUAL_POOL = 200
JOB_COLS = (
    "id, title, company_name, location_raw, city, region, country_code, workplace, employment_type, seniority,"
    " salary_min, salary_max, salary_currency, salary_period, apply_url, canonical_url, posted_at, first_seen_at,"
    " applicant_count"
)


def sign_bits(vec: np.ndarray) -> str:
    """A unit vector's sign bits as a bit(384) literal ('1' = positive component)."""
    return "".join("1" if x > 0 else "0" for x in np.asarray(vec, dtype=np.float32).reshape(-1))


class TursoVectors:
    """Duck-types the VectorIndex surface feed.rank_all uses, backed by Turso point lookups (one feed's worth)."""

    def __init__(self, turso: Turso, n_jobs: int) -> None:
        self.turso = turso
        self._n = n_jobs
        self._vecs: dict[int, tuple[np.ndarray | None, np.ndarray | None]] = {}

    @property
    def n_jobs(self) -> int:
        return self._n

    @property
    def n_bodies(self) -> int:  # reported in timing only
        return sum(1 for _, b in self._vecs.values() if b is not None)

    def load(self, ids: Iterable[int]) -> None:
        need = [int(i) for i in dict.fromkeys(ids) if int(i) not in self._vecs]
        for k in range(0, len(need), LOOKUP_CHUNK):
            chunk = need[k : k + LOOKUP_CHUNK]
            res = self.turso.execute(
                f"SELECT job_id, title, body FROM jvec WHERE job_id IN ({','.join('?' * len(chunk))})", *chunk
            )
            got = {int(r[0]): r for r in Turso.rows(res)}
            for j in chunk:
                r = got.get(j)
                t = np.frombuffer(r[1], dtype=np.float16).astype(np.float32) if r and r[1] else None
                b = np.frombuffer(r[2], dtype=np.float16).astype(np.float32) if r and r[2] else None
                self._vecs[j] = (t, b)

    def title_sims_for(self, ids: np.ndarray, Qm: np.ndarray) -> np.ndarray:
        Qm = np.asarray(Qm, dtype=np.float32).reshape(-1, DIM)
        ids = np.asarray(ids, dtype=np.int64)
        self.load(ids.tolist())
        out = np.full((ids.size, Qm.shape[0]), np.nan, dtype=np.float32)
        for n, j in enumerate(ids.tolist()):
            t = self._vecs.get(j, (None, None))[0]
            if t is not None:
                out[n] = t @ Qm.T
        return out

    def body_sims_for(self, ids: np.ndarray, q: np.ndarray) -> np.ndarray:
        q = np.asarray(q, dtype=np.float32).reshape(-1)
        ids = np.asarray(ids, dtype=np.int64)
        self.load(ids.tolist())
        out = np.full(ids.size, np.nan, dtype=np.float32)
        for n, j in enumerate(ids.tolist()):
            b = self._vecs.get(j, (None, None))[1]
            if b is not None:
                out[n] = float(b @ q)
        return out


class CatalogBackend:
    def __init__(self, pg: Any, turso: Turso, bits: BitsCache | None = None) -> None:
        self.pg = pg
        self.turso = turso
        self._lock = threading.Lock()
        self._count: tuple[float, int] = (0.0, 0)
        self._bits = bits if bits is not None else BitsCache()

    def bits_ready(self) -> bool:
        """Load the in-memory title index if this process has not yet (catalog/warm.py)."""
        return self._bits.get(self.turso) is not None

    # -- sizes ----------------------------------------------------------------------------------------------------
    def n_jobs(self) -> int:
        with self._lock:
            at, n = self._count
            if time.monotonic() - at > COUNT_TTL_S or not at:
                # the size catalog-sync recorded (a cold count(*) scans the heap: seconds on the free tier)
                row = self.pg.execute("SELECT value FROM catalog_meta WHERE key = 'stats'").fetchone()
                got = json.loads(row[0]).get("catalog_jobs") if row else None
                n = (
                    int(got)
                    if got is not None
                    else int(self.pg.execute("SELECT count(*) FROM cjobs").fetchone()[0])
                )
                self._count = (time.monotonic(), n)
            return n

    def request_index(self) -> TursoVectors:
        return TursoVectors(self.turso, self.n_jobs())

    # -- stage 1 --------------------------------------------------------------------------------------------------
    def _ids(self, sql: str, params: Sequence[Any]) -> list[int]:
        return [int(r[0]) for r in self.pg.execute(sql, params).fetchall()]

    @staticmethod
    def _keyword_from(
        where: str, params: list[Any], arms: list[str] | None, cols: str = "id"
    ) -> tuple[str, list]:
        """(FROM/WHERE source selecting `cols` of the title matches that pass the hard filter, its params). The
        tsquery is the CTE `q`. With `arms`, one select per country over the combined index (Q.keyword_arms);
        every arm keeps the whole filter, so the rows are the same as the single select's."""
        match = "to_tsvector('simple', title) @@ q.q"
        if not arms:
            return f"SELECT {cols} FROM cjobs, q WHERE {where} AND {match}", list(params)
        arm = f"SELECT {cols} FROM cjobs, q WHERE {Q.CC} = %s AND {match} AND {where}"
        out: list[Any] = []
        for cc in arms:
            out += [cc, *params]
        return " UNION ALL ".join(f"({arm})" for _ in arms), out

    def _keyword(
        self, tsq: str | None, where: str, params: list[Any], k: int, arms: list[str] | None = None
    ) -> list[int]:
        if not tsq:
            return []
        src, p = self._keyword_from(where, params, arms, "id, title")
        sql = (
            "WITH q AS (SELECT to_tsquery('simple', %s) AS q)"
            f" SELECT m.id FROM ({src}) m, q"
            " ORDER BY ts_rank(to_tsvector('simple', m.title), q.q) DESC, m.id LIMIT %s"
        )
        return self._ids(sql, [tsq, *p, k])

    def _keyword_fill(
        self, tsq: str, where: str, params: list[Any], have: list[int], k: int, arms: list[str] | None = None
    ) -> list[int]:
        """Up to k more ids matching a generic one-word title query, unranked: no ORDER BY, so Postgres stops at
        the LIMIT instead of reading every matching row (Q.title_tsqueries)."""
        src, p = self._keyword_from(where, params, arms)
        sql = (
            "WITH q AS (SELECT to_tsquery('simple', %s) AS q)"
            f" SELECT m.id FROM ({src}) m WHERE m.id <> ALL(%s::bigint[]) LIMIT %s"
        )
        return self._ids(sql, [tsq, *p, _id_array(have), k])

    def _dense(
        self,
        bits: list[str],
        where: str,
        params: list[Any],
        k: int,
        *,
        qbits: list[np.ndarray] | None = None,
        cities: list[str] | None = None,
        timing: dict[str, Any] | None = None,
        allowed: np.ndarray | None = None,
    ) -> list[int]:
        """`allowed`: rows of the in-memory index that already pass its own hard filters (FiltIndex.mask). The
        pool is then ranked among those rows only, so Postgres is asked about a few hundred ids, not thousands."""
        if not bits:
            return []
        tag = "local" if cities is not None else "dense"
        t_bits = time.perf_counter()
        bix = self._bits.get(self.turso) if qbits is not None else None
        if timing is not None:  # where a slow dense stage went: index load, ranking, or the Postgres filter
            timing[f"{tag}_bits_ms"] = round((time.perf_counter() - t_bits) * 1000, 1)
        if bix is not None and len(bix):
            # In memory (catalog/bits.py): the nearest ids by Hamming distance, then the hard filters in Postgres by
            # primary key. Same order as the SQL below; a filter that keeps fewer than k widens the pool.
            rows = bix.city_rows(cities) if cities is not None else None
            if allowed is not None:
                rows = np.flatnonzero(allowed) if rows is None else rows[allowed[rows]]
                if timing is not None:
                    timing[f"{tag}_prefiltered"] = 1
            pool = len(bix) if rows is None else len(rows)
            m = max(k * 8, DENSE_POOL) if allowed is None else max(k + k // 2, RESIDUAL_POOL)
            # Rank once, to the widest pool this search may reach; each round then filters only the ids it has not
            # asked Postgres about yet. (Before 2026-12-05 every widening ranked all 560K rows again and sent the
            # whole pool back to Postgres: most of a 14 s first feed.) The first m of `order` is nearest(qbits, m).
            t0 = time.perf_counter()
            order = bix.nearest(qbits, min(pool, max(m, DENSE_POOL_MAX)), rows)
            rank_ms = round((time.perf_counter() - t0) * 1000, 1)
            if not order:
                return []
            ok: set[int] = set()
            asked = rounds = 0
            while True:
                fresh = order[asked:m]
                if fresh:
                    rounds += 1
                    ok.update(self._ids(_pool_filter_sql(where), [_id_array(fresh), *params]))
                asked = max(asked, min(m, len(order)))
                out = [j for j in order[:m] if j in ok][:k]
                if len(out) >= k or m >= pool or m >= DENSE_POOL_MAX:
                    if timing is not None:
                        total = round((time.perf_counter() - t0) * 1000, 1)
                        timing[f"{tag}_rank_ms"] = rank_ms
                        timing[f"{tag}_filter_ms"] = round(total - rank_ms, 1)
                        timing[f"{tag}_rounds"] = rounds
                    log.info(
                        "dense search",
                        extra={
                            "rank_ms": rank_ms, "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                            "rounds": rounds, "asked": asked, "kept": len(out), "local": cities is not None,
                        },
                    )  # fmt: skip
                    return out
                m *= 2  # small steps: each id asked costs a cold row read in Postgres (2026-12-05)
        dist = "LEAST(" + ", ".join(["title_bits <~> %s::bit(384)"] * len(bits)) + ")"
        sql = f"SELECT id FROM cjobs WHERE {where} AND title_bits IS NOT NULL ORDER BY {dist}, id LIMIT %s"
        return self._ids(sql, [*params, *bits, k])

    def retrieve(
        self,
        profile: Profile,
        prefs: Preferences,
        *,
        index: TursoVectors,
        title_q: np.ndarray | None,
        body_q: np.ndarray | None,
        user_id: int | None = None,
        now: datetime | None = None,
        options: FeedOptions | None = None,
        timing: dict[str, Any] | None = None,
    ) -> list[Candidate]:
        timing = timing if timing is not None else {}
        where, params = Q.filter_sql(prefs, now=now, options=options)
        t = time.perf_counter()
        specific, generic = Q.title_tsqueries(profile, prefs)
        arms = Q.keyword_arms(prefs)
        bm = self._keyword(specific, where, params, BM25_K, arms)
        if len(bm) < BM25_K and generic:
            bm += self._keyword_fill(generic, where, params, bm, BM25_K - len(bm), arms)
        if len(bm) < BM25_K and BM25_RELAX:
            seen = set(bm)
            extra = self._keyword(Q.relaxed_tsquery(profile, prefs), where, params, BM25_K, arms)
            bm += [j for j in extra if j not in seen][: BM25_K - len(bm)]
        timing["bm25_ms"] = round((time.perf_counter() - t) * 1000, 1)
        t = time.perf_counter()
        dense_ids: list[int] = []
        local_ids: list[int] = []
        if title_q is not None:
            qv = np.asarray(title_q, dtype=np.float32).reshape(-1, DIM)
            bits = [sign_bits(r) for r in qv]
            qbits = [pack_vec(r) for r in qv]
            cities = sorted({c for c in user_places(profile, prefs)[0] if c})
            bix = self._bits.get(self.turso)
            ok = None
            if bix is not None and len(bix) and bix.filt is not None:
                ok = bix.filt.mask(prefs, now=now, options=options)
            if ok is not None and not bix.filt.residual(prefs, options):
                # Filter columns in memory (catalog/bits.py): the nearest allowed ids, no Postgres. Same order as
                # the SQL (distance, then id); stage 2 re-checks every candidate row.
                dense_ids = bix.nearest(qbits, DENSE_K, np.flatnonzero(ok))
                if cities:
                    rows = bix.city_rows(cities)
                    local_ids = bix.nearest(qbits, LOCAL_K, rows[ok[rows] & ~bix.filt.remote()[rows]])
                timing["dense_memory"] = 1
            else:
                # A salary floor, a dealbreaker or a source needs the table row. With the filter columns loaded,
                # the pool is first cut in memory to the rows that pass everything else (2026-12-07: before, the
                # pool was the nearest rows of the whole catalog and 4,000 to 100,000 ids went to Postgres).
                dense_ids = self._dense(bits, where, params, DENSE_K, qbits=qbits, timing=timing, allowed=ok)
                if cities:
                    lwhere = f"{where} AND city_norm = ANY(%s) AND {Q.WP} <> 'remote'"
                    local_ok = ok & ~bix.filt.remote() if ok is not None else None
                    local_ids = self._dense(
                        bits, lwhere, [*params, cities], LOCAL_K,
                        qbits=qbits, cities=cities, timing=timing, allowed=local_ok,
                    )  # fmt: skip
        timing["dense_ms"] = round((time.perf_counter() - t) * 1000, 1)
        cands = rrf_fuse(bm, dense_ids, local_ids=local_ids, body_ids=[])
        ids = [c.job_id for c in cands]
        t = time.perf_counter()
        if title_q is not None and ids:
            ts = index.title_sims_for(np.asarray(ids, dtype=np.int64), title_q)
            bs = index.body_sims_for(np.asarray(ids, dtype=np.int64), body_q) if body_q is not None else None
            for n, c in enumerate(cands):
                if not np.all(np.isnan(ts[n])):
                    c.title_sim = float(np.nanmax(ts[n]))
                    if c.dense_rank is not None or c.local_rank is not None:
                        c.dense = c.title_sim
                if bs is not None and not np.isnan(bs[n]):
                    c.body_sim = float(bs[n])
        timing["vectors_ms"] = round((time.perf_counter() - t) * 1000, 1)
        timing["allowed"] = None  # not counted on the catalog path (it would cost a scan)
        return cands

    # -- rows -----------------------------------------------------------------------------------------------------
    def fetch_jobs(self, ids: list[int]) -> dict[int, dict[str, Any]]:
        if not ids:
            return {}
        cur = self.pg.execute(f"SELECT {JOB_COLS} FROM cjobs WHERE id = ANY(%s)", (list(ids),))
        names = [d[0] for d in cur.description]
        rows = {int(r[0]): dict(zip(names, r, strict=True)) for r in cur.fetchall()}
        for k in range(0, len(ids), LOOKUP_CHUNK):
            chunk = [int(i) for i in ids[k : k + LOOKUP_CHUNK]]
            res = self.turso.execute(
                f"SELECT job_id, description_z FROM jdesc WHERE job_id IN ({','.join('?' * len(chunk))})",
                *chunk,
            )
            for jid, blob in Turso.rows(res):
                if int(jid) in rows:
                    rows[int(jid)]["description_text"] = unpack_desc(blob)
        for row in rows.values():
            row.setdefault("description_text", None)
            row["closed_at"] = None
            row["owner_user_id"] = None
        return rows

    def attach_sources(self, items: list[Any]) -> None:
        if not items:
            return
        got = {
            int(i): (s, canon)
            for i, s, canon in self.pg.execute(
                "SELECT id, sources, canonical_url FROM cjobs WHERE id = ANY(%s)",
                ([r.job_id for r in items],),
            ).fetchall()
        }
        for r in items:
            srcs, canon = got.get(r.job_id) or ([], None)
            r.sources = [{"id": s["id"], "url": s.get("url", canon)} for s in srcs or []]


_BACKEND: CatalogBackend | None = None
_BACKEND_LOCK = threading.Lock()


def catalog_enabled() -> bool:
    return os.environ.get("JOBLENS_CATALOG", "").strip().lower() in {"1", "pg", "true", "on", "yes"}


def get_backend(preload_bits: bool = False) -> CatalogBackend:
    """Process-wide backend from the environment (JOBLENS_CATALOG=pg plus the four store variables).

    `preload_bits` (catalog/warm.py, before a feed) downloads the title index while Postgres connects, and returns
    only when both are done: on a serverless host no thread may outlive the request that started it (DR-034)."""
    global _BACKEND
    with _BACKEND_LOCK:
        if _BACKEND is None:
            from joblens.catalog.pg import connect

            turso, bits = Turso(), BitsCache()
            if preload_bits:
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix="joblens-bits") as ex:
                    ex.submit(bits.get, turso)  # joined when the block ends
                    pg = connect()
            else:
                pg = connect()
            _BACKEND = CatalogBackend(pg, turso, bits)
    if preload_bits:
        _BACKEND.bits_ready()
    return _BACKEND
