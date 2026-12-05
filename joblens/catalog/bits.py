"""The dense title channel in memory (DR-033 addendum, 2026-12-04).

At the full catalog (579k jobs) the Postgres Hamming scan (`ORDER BY LEAST(title_bits <~> q, ...)`) read the whole
`cjobs` heap on every feed: 16-19 s on the free tier, twice per feed (global and local). An HNSW index would push the
database past its 500 MB limit. Instead `catalog-sync` publishes every visible job's id, title sign bits and city as
~430 KB blobs in Turso (`jbits`, next to the function), the function loads them once (about 30 MB) and ranks in
numpy; the hard filters still run in Postgres, as one primary-key lookup over the nearest few thousand ids.

Layout of one chunk: uint32 n, int32 ids[n], int32 city codes[n] (0 = none), uint8 bits[n][48] (np.packbits of the
sign vector, the same bit order as Postgres bit(384)). `jbits_meta` row 'current' holds {gen, n, chunks, cities};
a reader picks up a new generation on its next check, and old generations are deleted after the switch.
"""

from __future__ import annotations

import json
import logging
import struct
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

log = logging.getLogger("joblens.catalog")

NB = 48  # bytes of a 384-bit sign vector
CHUNK_ROWS = 8192
WRITE_BATCH = 2  # chunks per Hrana request (each ~430 KB, ~580 KB as base64)
READ_BATCH = 6
TABLES = (
    "CREATE TABLE IF NOT EXISTS jbits (gen INTEGER NOT NULL, chunk INTEGER NOT NULL, data BLOB NOT NULL,"
    " PRIMARY KEY (gen, chunk))",
    "CREATE TABLE IF NOT EXISTS jbits_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
)
_POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def pack_str(bits: str) -> np.ndarray:
    """A bit(384) literal ('0'/'1' string) as 48 packed bytes."""
    return np.packbits(np.frombuffer(bits.encode("ascii"), dtype=np.uint8) == ord("1"))


def pack_vec(vec: np.ndarray) -> np.ndarray:
    """A query vector's sign bits, packed like pack_str(sign_bits(vec))."""
    return np.packbits(np.asarray(vec, dtype=np.float32).reshape(-1) > 0)


def _rows(result: dict[str, Any]) -> list[list[Any]]:
    from joblens.catalog.turso import Turso

    return Turso.rows(result)


def publish(turso: Any, ids: Sequence[int], bits: np.ndarray, cities: Sequence[str | None]) -> dict[str, Any]:
    """Write a new generation and switch to it. `bits` is (n, 48) uint8, rows aligned with ids and cities."""
    ids_a = np.asarray(ids, dtype=np.int64)
    bits = np.ascontiguousarray(bits, dtype=np.uint8).reshape(-1, NB)
    if len(ids_a) != len(bits) or len(ids_a) != len(cities):
        raise ValueError("ids, bits and cities differ in length")
    if len(ids_a) and int(ids_a.max()) >= 2**31:
        raise ValueError("job id beyond int32")
    names = sorted({c for c in cities if c})
    code = {c: i + 1 for i, c in enumerate(names)}
    cc = np.array([code.get(c or "", 0) for c in cities], dtype=np.int32)
    order = np.argsort(ids_a, kind="stable")
    ids_a, cc, bits = ids_a[order].astype(np.int32), cc[order], bits[order]
    turso.pipeline([(t, []) for t in TABLES])
    gen = max(int(time.time() * 1000), (current_gen(turso) or 0) + 1)
    turso.execute("DELETE FROM jbits WHERE gen = ?", gen)  # leftovers of an interrupted publish
    stmts = []
    for k, lo in enumerate(range(0, len(ids_a), CHUNK_ROWS)):
        sl = slice(lo, lo + CHUNK_ROWS)
        n = len(ids_a[sl])
        data = struct.pack("<I", n) + ids_a[sl].astype("<i4").tobytes() + cc[sl].astype("<i4").tobytes()
        data += bits[sl].tobytes()
        stmts.append(("INSERT INTO jbits (gen, chunk, data) VALUES (?, ?, ?)", [gen, k, data]))
    for lo in range(0, len(stmts), WRITE_BATCH):
        turso.pipeline(stmts[lo : lo + WRITE_BATCH])
    meta = {"gen": gen, "n": int(len(ids_a)), "chunks": len(stmts), "cities": names}
    turso.pipeline(
        [
            ("INSERT OR REPLACE INTO jbits_meta (k, v) VALUES ('current', ?)", [json.dumps(meta)]),
            ("DELETE FROM jbits WHERE gen <> ?", [gen]),
        ]
    )
    return {k: v for k, v in meta.items() if k != "cities"} | {"cities": len(names)}


def publish_from_pg(pg: Any, turso: Any) -> dict[str, Any]:
    """Rebuild from the served catalog itself (a one-off, or after a Postgres-only rebuild)."""
    cur = pg.cursor(binary=True)
    cur.execute("SELECT id, title_bits, city_norm FROM cjobs WHERE title_bits IS NOT NULL ORDER BY id")
    rows = cur.fetchall()
    ids = [int(r[0]) for r in rows]
    # binary bit(n): int32 bit length, then the packed bytes
    bits = np.frombuffer(b"".join(bytes(r[1])[4:] for r in rows), dtype=np.uint8).reshape(-1, NB)
    return publish(turso, ids, bits, [r[2] or None for r in rows])


def current_gen(turso: Any) -> int | None:
    try:
        got = _rows(turso.execute("SELECT v FROM jbits_meta WHERE k = 'current'"))
    except Exception:  # no table yet
        return None
    return int(json.loads(got[0][0])["gen"]) if got else None


class BitsIndex:
    def __init__(
        self, ids: np.ndarray, cc: np.ndarray, bits: np.ndarray, cities: list[str], gen: int
    ) -> None:
        self.ids, self.cc, self.bits, self.gen = ids, cc, bits, gen
        self.code = {c: i + 1 for i, c in enumerate(cities)}

    def __len__(self) -> int:
        return len(self.ids)

    @classmethod
    def load(cls, turso: Any) -> BitsIndex | None:
        try:
            got = _rows(turso.execute("SELECT v FROM jbits_meta WHERE k = 'current'"))
        except Exception:
            return None
        if not got:
            return None
        meta = json.loads(got[0][0])
        gen, chunks = int(meta["gen"]), int(meta["chunks"])
        stmts = [("SELECT data FROM jbits WHERE gen = ? AND chunk = ?", [gen, k]) for k in range(chunks)]
        groups = [stmts[lo : lo + READ_BATCH] for lo in range(0, len(stmts), READ_BATCH)]
        with ThreadPoolExecutor(max_workers=8) as ex:
            results = [r for res in ex.map(turso.pipeline, groups) for r in res]
        ids, cc, bits = [], [], []
        for res in results:
            rows = _rows(res)
            if not rows:
                return None  # a generation switched under us: the caller retries later
            data = bytes(rows[0][0])
            (n,) = struct.unpack_from("<I", data)
            o = 4
            ids.append(np.frombuffer(data, dtype="<i4", count=n, offset=o))
            o += 4 * n
            cc.append(np.frombuffer(data, dtype="<i4", count=n, offset=o))
            o += 4 * n
            bits.append(np.frombuffer(data, dtype=np.uint8, count=n * NB, offset=o).reshape(n, NB))
        if not ids:
            return cls(np.zeros(0, np.int64), np.zeros(0, np.int32), np.zeros((0, NB), np.uint8), [], gen)
        return cls(
            np.concatenate(ids).astype(np.int64),
            np.concatenate(cc),
            np.ascontiguousarray(np.concatenate(bits)),
            list(meta.get("cities", [])),
            gen,
        )

    def city_rows(self, cities: Sequence[str]) -> np.ndarray:
        codes = [self.code[c] for c in cities if c in self.code]
        return np.flatnonzero(np.isin(self.cc, codes)) if codes else np.zeros(0, dtype=np.int64)

    def _dist(self, qbits: Sequence[np.ndarray], rows: np.ndarray | None) -> np.ndarray:
        """Min Hamming distance of each row (or each of `rows`) to any query."""
        sub = self.bits if rows is None else self.bits[rows]
        count = getattr(np, "bitwise_count", None)
        if count is not None and sub.flags.c_contiguous:
            # eight bytes at a time (numpy 2): several times faster than the byte table on 560K rows
            wide = sub.view(np.uint64)
            d: np.ndarray | None = None
            for q in qbits:
                qw = np.ascontiguousarray(np.asarray(q, dtype=np.uint8)).view(np.uint64)
                x = count(np.bitwise_xor(wide, qw)).sum(axis=1, dtype=np.uint16)
                d = x if d is None else np.minimum(d, x)
        else:
            d = None
            for q in qbits:
                x = _POP[np.bitwise_xor(sub, np.asarray(q, dtype=np.uint8))].sum(axis=1, dtype=np.uint16)
                d = x if d is None else np.minimum(d, x)
        assert d is not None
        return d

    def nearest(self, qbits: Sequence[np.ndarray], m: int, rows: np.ndarray | None = None) -> list[int]:
        """Job ids by min Hamming distance to any query, then id (as the SQL ORDER BY), at most m."""
        if not qbits or not len(self.ids):
            return []
        ids = self.ids if rows is None else self.ids[rows]
        if not len(ids):
            return []
        d = self._dist(qbits, rows)
        if m < len(ids):
            # keep every row tied with the m-th distance, so the id tie-break matches SQL exactly
            cut = np.partition(d, m - 1)[m - 1]
            keep = np.flatnonzero(d <= cut)
            ids, d = ids[keep], d[keep]
        o = np.lexsort((ids, d))[:m]
        return ids[o].tolist()


class BitsCache:
    """One BitsIndex per process, re-checked for a new generation at most every `ttl_s`."""

    def __init__(self, ttl_s: float = 600.0) -> None:
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._index: BitsIndex | None = None
        self._checked = 0.0

    def get(self, turso: Any) -> BitsIndex | None:
        with self._lock:
            now = time.monotonic()
            if self._index is not None and now - self._checked < self.ttl_s:
                return self._index
            self._checked = now
            try:
                gen = current_gen(turso)
                if gen is None:
                    self._index = None
                elif self._index is None or self._index.gen != gen:
                    t = time.perf_counter()
                    idx = BitsIndex.load(turso)
                    if idx is not None:
                        self._index = idx
                        log.info(
                            "bits_loaded", extra={"jobs": len(idx), "secs": round(time.perf_counter() - t, 2)}
                        )
            except Exception:
                log.exception("bits load failed; dense search falls back to Postgres")
            return self._index
