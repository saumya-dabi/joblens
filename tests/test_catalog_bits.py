import sqlite3

import numpy as np

from joblens.catalog import bits
from joblens.catalog.backend import sign_bits
from joblens.catalog.turso import _arg


class FakeTurso:
    """Hrana-shaped results over a local SQLite file."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.calls = 0

    def pipeline(self, stmts):
        self.calls += 1
        out = []
        for sql, args in stmts:
            cur = self.db.execute(sql, [bytes(a) if isinstance(a, (bytes, bytearray)) else a for a in args])
            out.append({"rows": [[_arg(v) for v in r] for r in cur.fetchall()]})
        self.db.commit()
        return out

    def execute(self, sql, *args):
        return self.pipeline([(sql, list(args))])[0]


def _data(n, seed=0):
    rng = np.random.default_rng(seed)
    vecs = rng.standard_normal((n, 384)).astype(np.float32)
    ids = rng.permutation(np.arange(1, n + 1) * 7)
    cities = [["pune", "mumbai", "", None][i % 4] for i in range(n)]
    return ids, vecs, cities


def _brute(ids, packed, qs, m, rows=None):
    sel = np.arange(len(ids)) if rows is None else rows
    d = np.min(
        [[bin(int.from_bytes((packed[i] ^ q).tobytes(), "big")).count("1") for i in sel] for q in qs], axis=0
    )
    order = sorted(range(len(sel)), key=lambda k: (d[k], ids[sel[k]]))
    return [int(ids[sel[k]]) for k in order[:m]]


def test_pack_str_matches_query_packing():
    v = np.random.default_rng(1).standard_normal(384).astype(np.float32)
    assert np.array_equal(bits.pack_str(sign_bits(v)), bits.pack_vec(v))


def test_publish_load_and_nearest_match_brute_force(monkeypatch):
    monkeypatch.setattr(bits, "CHUNK_ROWS", 64)  # several chunks
    ids, vecs, cities = _data(300)
    packed = np.stack([bits.pack_vec(v) for v in vecs])
    t = FakeTurso()
    meta = bits.publish(t, ids.tolist(), packed, cities)
    assert meta["n"] == 300 and meta["chunks"] == 5
    idx = bits.BitsIndex.load(t)
    assert len(idx) == 300 and idx.gen == meta["gen"]
    order = np.argsort(ids, kind="stable")
    sids, spacked = ids[order], packed[order]
    qs = [bits.pack_vec(v) for v in np.random.default_rng(2).standard_normal((3, 384)).astype(np.float32)]
    assert idx.nearest(qs, 25) == _brute(sids, spacked, qs, 25)
    rows = idx.city_rows(["pune"])
    assert len(rows) == 75
    pune = np.array([cities[i] == "pune" for i in order])
    assert idx.nearest(qs, 10, rows) == _brute(sids, spacked, qs, 10, np.flatnonzero(pune))
    assert idx.city_rows(["nowhere"]).size == 0


def test_republish_switches_generation_and_drops_the_old_one(monkeypatch):
    monkeypatch.setattr(bits, "CHUNK_ROWS", 50)
    ids, vecs, cities = _data(120)
    packed = np.stack([bits.pack_vec(v) for v in vecs])
    t = FakeTurso()
    first = bits.publish(t, ids.tolist(), packed, cities)
    second = bits.publish(t, ids[:60].tolist(), packed[:60], cities[:60])
    assert second["gen"] > first["gen"]
    assert t.db.execute("SELECT count(DISTINCT gen) FROM jbits").fetchone()[0] == 1
    assert len(bits.BitsIndex.load(t)) == 60


def test_cache_reloads_only_on_a_new_generation(monkeypatch):
    ids, vecs, cities = _data(40)
    packed = np.stack([bits.pack_vec(v) for v in vecs])
    t = FakeTurso()
    cache = bits.BitsCache(ttl_s=0.0)
    assert cache.get(t) is None  # nothing published yet
    bits.publish(t, ids.tolist(), packed, cities)
    a = cache.get(t)
    assert a is not None and len(a) == 40
    assert cache.get(t) is a  # same generation: no reload
