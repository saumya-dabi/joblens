"""The dense title channel in memory (DR-033 addendum, 2026-12-04).

At the full catalog (579k jobs) the Postgres Hamming scan (`ORDER BY LEAST(title_bits <~> q, ...)`) read the whole
`cjobs` heap on every feed: 16-19 s on the free tier, twice per feed (global and local). An HNSW index would push the
database past its 500 MB limit. Instead `catalog-sync` publishes every visible job's id, title sign bits and city as
~430 KB blobs in Turso (`jbits`, next to the function), the function loads them once (about 30 MB) and ranks in
numpy; the hard filters still run in Postgres, as one primary-key lookup over the nearest few thousand ids.

Layout of one chunk: uint32 n, int32 ids[n], int32 city codes[n] (0 = none), uint8 bits[n][48] (np.packbits of the
sign vector, the same bit order as Postgres bit(384)). `jbits_meta` row 'current' holds {gen, n, chunks, cities};
a reader picks up a new generation on its next check, and old generations are deleted after the switch.

Hard-filter columns (DR-036, 2026-12-06). The Postgres filter over the nearest ids was the slow half of a first
feed: its pages are cold for every new resume and the free tier reads them at a few milliseconds each (2 to 9 s per
feed). `jfilt` holds the same rows' filter columns, chunk for chunk with `jbits`: uint32 n, int32 fresh_at (epoch
seconds), uint16 country code, uint8 workplace, uint8 employment type, uint8 seniority, uint8 "remote_regions is
NULL", uint32 remote-region bits; the value lists are in the meta row under "filt". `FiltIndex.mask` is the
vectorised hard filter (match.retrieve.JobMeta.mask over codes), so the dense channel needs no Postgres at all.
Stage 2 re-checks every candidate row (`violations`), so a job that changed since the index was published is
still dropped. A generation without `jfilt` (an older publisher) keeps the Postgres filter.
"""

from __future__ import annotations

import json
import logging
import struct
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from joblens.ingest.freshness import VISIBLE_DAYS
from joblens.match.retrieve import (
    REGIONS,
    FeedOptions,
    allowed_countries,
    allowed_seniority,
    wants_internships,
)
from joblens.profile.models import Preferences

log = logging.getLogger("joblens.catalog")

NB = 48  # bytes of a 384-bit sign vector
CHUNK_ROWS = 8192
WRITE_BATCH = 2  # chunks per Hrana request (each ~430 KB, ~580 KB as base64)
READ_BATCH = 6
TABLES = (
    "CREATE TABLE IF NOT EXISTS jbits (gen INTEGER NOT NULL, chunk INTEGER NOT NULL, data BLOB NOT NULL,"
    " PRIMARY KEY (gen, chunk))",
    "CREATE TABLE IF NOT EXISTS jbits_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS jfilt (gen INTEGER NOT NULL, chunk INTEGER NOT NULL, data BLOB NOT NULL,"
    " PRIMARY KEY (gen, chunk))",
)
FILT_V = 1
NO_FRESH = -(2**31)  # fresh_at unknown: passes no freshness test
# One job's filter columns, in this order (sync collects them, publish packs them):
# (fresh_at datetime | None, country_code, workplace, employment_type, seniority, remote_regions list | None)
FilterRow = tuple[Any, Any, Any, Any, Any, Any]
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


def _codes(values: Sequence[str], dtype: Any) -> tuple[list[str], np.ndarray]:
    names = sorted(set(values))
    if len(names) > np.iinfo(dtype).max + 1:
        raise ValueError("too many distinct values for the filter column")
    code = {v: i for i, v in enumerate(names)}
    return names, np.array([code[v] for v in values], dtype=dtype)


def _pack_filters(rows: Sequence[FilterRow]) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """(the meta row's "filt" entry, the column arrays) for rows aligned with the ids as given to publish."""
    fresh = np.array(
        [NO_FRESH if r[0] is None else int(r[0].timestamp()) for r in rows], dtype=np.int64
    ).clip(NO_FRESH, 2**31 - 1)
    countries, cc = _codes([(r[1] or "").upper() for r in rows], np.uint16)
    workplace, wp = _codes([r[2] or "unknown" for r in rows], np.uint8)
    emp, et = _codes([r[3] or "unknown" for r in rows], np.uint8)
    seniority, sn = _codes([r[4] or "unknown" for r in rows], np.uint8)
    words = sorted({w for r in rows for w in (r[5] or ())})
    if len(words) > 32:
        raise ValueError("more than 32 remote-region words")
    bit = {w: 1 << i for i, w in enumerate(words)}
    reg = np.array([sum(bit[w] for w in set(r[5] or ())) for r in rows], dtype=np.uint32)
    regnull = np.array([r[5] is None for r in rows], dtype=np.uint8)
    meta = {"v": FILT_V, "countries": countries, "workplace": workplace, "emp": emp, "seniority": seniority,
            "regions": words}  # fmt: skip
    cols = {"fresh": fresh.astype(np.int32), "cc": cc, "wp": wp, "et": et, "sn": sn, "regnull": regnull,
            "reg": reg}  # fmt: skip
    return meta, cols


_FILT_LAYOUT = (("fresh", "<i4"), ("cc", "<u2"), ("wp", "u1"), ("et", "u1"), ("sn", "u1"), ("regnull", "u1"),
                ("reg", "<u4"))  # fmt: skip


def publish(
    turso: Any,
    ids: Sequence[int],
    bits: np.ndarray,
    cities: Sequence[str | None],
    filters: Sequence[FilterRow] | None = None,
) -> dict[str, Any]:
    """Write a new generation and switch to it. `bits` is (n, 48) uint8, rows aligned with ids, cities and
    `filters` (the hard-filter columns; None publishes without them and readers filter in Postgres)."""
    ids_a = np.asarray(ids, dtype=np.int64)
    bits = np.ascontiguousarray(bits, dtype=np.uint8).reshape(-1, NB)
    if len(ids_a) != len(bits) or len(ids_a) != len(cities):
        raise ValueError("ids, bits and cities differ in length")
    if filters is not None and len(filters) != len(ids_a):
        raise ValueError("ids and filters differ in length")
    fmeta, fcols = _pack_filters(filters) if filters is not None else (None, {})
    if len(ids_a) and int(ids_a.max()) >= 2**31:
        raise ValueError("job id beyond int32")
    names = sorted({c for c in cities if c})
    code = {c: i + 1 for i, c in enumerate(names)}
    cc = np.array([code.get(c or "", 0) for c in cities], dtype=np.int32)
    order = np.argsort(ids_a, kind="stable")
    ids_a, cc, bits = ids_a[order].astype(np.int32), cc[order], bits[order]
    fcols = {k: v[order] for k, v in fcols.items()}
    turso.pipeline([(t, []) for t in TABLES])
    gen = max(int(time.time() * 1000), (current_gen(turso) or 0) + 1)
    turso.pipeline(
        [(f"DELETE FROM {t} WHERE gen = ?", [gen]) for t in ("jbits", "jfilt")]
    )  # an interrupted publish
    stmts = []
    n_chunks = 0
    for k, lo in enumerate(range(0, len(ids_a), CHUNK_ROWS)):
        sl = slice(lo, lo + CHUNK_ROWS)
        n = len(ids_a[sl])
        data = struct.pack("<I", n) + ids_a[sl].astype("<i4").tobytes() + cc[sl].astype("<i4").tobytes()
        data += bits[sl].tobytes()
        stmts.append(("INSERT INTO jbits (gen, chunk, data) VALUES (?, ?, ?)", [gen, k, data]))
        n_chunks += 1
        if fmeta is not None:
            fdata = struct.pack("<I", n) + b"".join(fcols[c][sl].astype(t).tobytes() for c, t in _FILT_LAYOUT)
            stmts.append(("INSERT INTO jfilt (gen, chunk, data) VALUES (?, ?, ?)", [gen, k, fdata]))
    for lo in range(0, len(stmts), WRITE_BATCH):
        turso.pipeline(stmts[lo : lo + WRITE_BATCH])
    meta = {"gen": gen, "n": int(len(ids_a)), "chunks": n_chunks, "cities": names}
    if fmeta is not None:
        meta["filt"] = fmeta
    turso.pipeline(
        [
            ("INSERT OR REPLACE INTO jbits_meta (k, v) VALUES ('current', ?)", [json.dumps(meta)]),
            ("DELETE FROM jbits WHERE gen <> ?", [gen]),
            ("DELETE FROM jfilt WHERE gen <> ?", [gen]),
        ]
    )
    out = {k: v for k, v in meta.items() if k not in ("cities", "filt")}
    return out | {"cities": len(names), "filters": fmeta is not None}


def publish_from_pg(pg: Any, turso: Any) -> dict[str, Any]:
    """Rebuild from the served catalog itself (a one-off, or after a Postgres-only rebuild)."""
    cur = pg.cursor(binary=True)
    cur.execute(
        "SELECT id, title_bits, city_norm, fresh_at, country_code, workplace, employment_type, seniority,"
        " remote_regions FROM cjobs WHERE title_bits IS NOT NULL ORDER BY id"
    )
    rows = cur.fetchall()
    ids = [int(r[0]) for r in rows]
    # binary bit(n): int32 bit length, then the packed bytes
    bits = np.frombuffer(b"".join(bytes(r[1])[4:] for r in rows), dtype=np.uint8).reshape(-1, NB)
    return publish(turso, ids, bits, [r[2] or None for r in rows], [tuple(r[3:9]) for r in rows])


def current_gen(turso: Any) -> int | None:
    try:
        got = _rows(turso.execute("SELECT v FROM jbits_meta WHERE k = 'current'"))
    except Exception:  # no table yet
        return None
    return int(json.loads(got[0][0])["gen"]) if got else None


def has_filters(turso: Any) -> bool:
    """True when the current generation exists and carries the filter columns (else sync publishes once more)."""
    try:
        got = _rows(turso.execute("SELECT v FROM jbits_meta WHERE k = 'current'"))
    except Exception:
        return False
    return bool(got) and isinstance(json.loads(got[0][0]).get("filt"), dict)


class FiltIndex:
    """The hard-filter columns of a BitsIndex, row for row."""

    def __init__(self, meta: dict[str, Any], cols: dict[str, np.ndarray]) -> None:
        self.cols = cols
        self.country = {v: i for i, v in enumerate(meta["countries"])}
        self.workplace = {v: i for i, v in enumerate(meta["workplace"])}
        self.emp = {v: i for i, v in enumerate(meta["emp"])}
        self.seniority = {v: i for i, v in enumerate(meta["seniority"])}
        self.region_bit = {w: 1 << i for i, w in enumerate(meta["regions"])}

    def __len__(self) -> int:
        return len(self.cols["fresh"])

    @staticmethod
    def _is(col: np.ndarray, code: dict[str, int], values: Sequence[str]) -> np.ndarray:
        have = [code[v] for v in values if v in code]
        return np.isin(col, have) if have else np.zeros(len(col), dtype=bool)

    def remote(self) -> np.ndarray:
        return self._is(self.cols["wp"], self.workplace, ["remote"])

    @staticmethod
    def residual(prefs: Preferences, options: FeedOptions | None = None) -> bool:
        """True when a hard filter needs a column that is not here (salary floor, dealbreakers, a source). The
        caller then checks the rows mask() keeps against Postgres, a few hundred instead of thousands."""
        opts = options or FeedOptions()
        if (prefs.salary_floor and prefs.salary_currency) or opts.source:
            return True
        return any(d.strip() for d in prefs.dealbreakers)

    def mask(
        self, prefs: Preferences, *, now: datetime | None = None, options: FeedOptions | None = None
    ) -> np.ndarray:
        """Rows passing every hard filter this index has a column for, as catalog.query.filter_sql selects them.
        The whole filter unless residual(prefs, options)."""
        opts = options or FeedOptions()
        c = self.cols
        now = now or datetime.now(UTC)
        days = min(VISIBLE_DAYS, opts.max_age_days or VISIBLE_DAYS)
        m = c["fresh"] >= (now - timedelta(days=days)).timestamp()
        remote = self.remote()
        allowed = sorted(allowed_countries(prefs))
        if allowed:
            geo = self._is(c["cc"], self.country, allowed)
            if prefs.remote_ok:
                bits = 0
                for word, countries in REGIONS.items():
                    if countries & set(allowed):
                        bits |= self.region_bit.get(word, 0)
                open_to = (c["regnull"] == 1) | ((c["reg"] & np.uint32(bits)) != 0)
                geo |= remote & self._is(c["cc"], self.country, [""]) & open_to
            m &= geo
        if opts.remote_only:
            m &= remote
        if prefs.job_types:
            m &= self._is(c["et"], self.emp, ["unknown", *prefs.job_types])
        sen = allowed_seniority(opts.seniority if opts.seniority is not None else prefs.seniority)
        if sen is not None:
            m &= self._is(c["sn"], self.seniority, ["unknown", *sorted(sen)])
        if not wants_internships(prefs, opts):
            m &= ~self._is(c["sn"], self.seniority, ["intern"]) & ~self._is(c["et"], self.emp, ["internship"])
        return m


def _unpack_filters(blobs: list[bytes]) -> dict[str, np.ndarray]:
    parts: dict[str, list[np.ndarray]] = {c: [] for c, _ in _FILT_LAYOUT}
    for data in blobs:
        (n,) = struct.unpack_from("<I", data)
        o = 4
        for c, t in _FILT_LAYOUT:
            a = np.frombuffer(data, dtype=t, count=n, offset=o)
            parts[c].append(a)
            o += a.nbytes
    return {c: np.concatenate(v) for c, v in parts.items()}


class BitsIndex:
    def __init__(
        self,
        ids: np.ndarray,
        cc: np.ndarray,
        bits: np.ndarray,
        cities: list[str],
        gen: int,
        filt: FiltIndex | None = None,
    ) -> None:
        self.ids, self.cc, self.bits, self.gen = ids, cc, bits, gen
        self.code = {c: i + 1 for i, c in enumerate(cities)}
        self.filt = filt if filt is not None and len(filt) == len(ids) else None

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
        fmeta = meta.get("filt") if isinstance(meta.get("filt"), dict) else None
        if fmeta is not None and fmeta.get("v") != FILT_V:
            fmeta = None  # a newer layout than this reader knows: filter in Postgres
        stmts = [("SELECT data FROM jbits WHERE gen = ? AND chunk = ?", [gen, k]) for k in range(chunks)]
        if fmeta is not None:
            stmts += [("SELECT data FROM jfilt WHERE gen = ? AND chunk = ?", [gen, k]) for k in range(chunks)]
        groups = [stmts[lo : lo + READ_BATCH] for lo in range(0, len(stmts), READ_BATCH)]
        with ThreadPoolExecutor(max_workers=8) as ex:
            results = [r for res in ex.map(turso.pipeline, groups) for r in res]
        filt: FiltIndex | None = None
        if fmeta is not None:
            try:
                blobs = [bytes(_rows(res)[0][0]) for res in results[chunks:]]
                filt = FiltIndex(fmeta, _unpack_filters(blobs))
            except Exception:  # missing or damaged chunks: the Postgres filter still works
                log.exception("jfilt load failed; the dense filter stays in Postgres")
        ids, cc, bits = [], [], []
        for res in results[:chunks]:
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
            filt,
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
