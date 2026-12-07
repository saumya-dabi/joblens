import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import numpy as np

from joblens.catalog import bits
from joblens.catalog import query as Q
from joblens.catalog.backend import CatalogBackend, sign_bits
from joblens.catalog.sync import build_row, filter_row
from joblens.catalog.turso import _arg
from joblens.match.retrieve import FeedOptions, violations
from joblens.profile.models import Preferences, Profile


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


# --- hard-filter columns in memory (DR-036) --------------------------------------------------------------------------


def _jobs():
    """Fictional jobs covering every in-memory filter, as (job, cjobs row) pairs."""
    now = datetime.now(UTC)
    specs = [
        dict(country_code="IN", employment_type="full_time", seniority="mid", city="Pune"),
        dict(country_code="IN", seniority="intern", city="Pune"),
        dict(workplace="remote", location_raw="Remote, EMEA"),
        dict(workplace="remote", location_raw="Remote (US only)"),
        dict(workplace="remote", location_raw="Remote"),
        dict(country_code="IN", seniority="lead", workplace="remote", city="Pune"),
        dict(country_code="in", employment_type="internship"),
        dict(country_code="DE", employment_type="contract", seniority="senior"),
        dict(country_code="IN", days=60, city="Pune"),
        dict(country_code="US", employment_type="part_time"),
        dict(country_code="IN", workplace="hybrid", seniority="senior", city="Mumbai"),
    ]
    out = []
    for i, spec in enumerate(specs, 1):
        spec = dict(spec)
        ts = (now - timedelta(days=spec.pop("days", 1))).strftime("%Y-%m-%dT%H:%M:%SZ")
        job = {
            "id": i * 3,
            "title": f"Fictional Role {i}",
            "company_name": "Fictional Co",
            "first_seen_at": ts,
        }
        job.update(spec)
        out.append((job, build_row(job, [], None, None)))
    return out


def _published(pairs, monkeypatch, *, filters=True, seed=5):
    monkeypatch.setattr(bits, "CHUNK_ROWS", 4)  # several chunks
    rows = [r for _, r in pairs]
    vecs = np.random.default_rng(seed).standard_normal((len(rows), 384)).astype(np.float32)
    packed = np.stack([bits.pack_vec(v) for v in vecs])
    t = FakeTurso()
    meta = bits.publish(
        t,
        [r["id"] for r in rows],
        packed,
        [r["city_norm"] or None for r in rows],
        [filter_row(r) for r in rows] if filters else None,
    )
    return t, meta


CASES = [
    (Preferences(), None),
    (Preferences(countries=["IN"]), None),
    (Preferences(countries=["IN"], remote_ok=False), None),
    (Preferences(countries=["DE"], remote_ok=True), None),
    (Preferences(countries=["US"]), None),
    (Preferences(countries=["IN"], seniority=["mid"], job_types=["full_time"]), None),
    (Preferences(countries=["IN"], seniority=["intern"], job_types=["internship"]), None),
    (Preferences(countries=["IN"]), FeedOptions(remote_only=True)),
    (Preferences(countries=["IN"]), FeedOptions(max_age_days=90, seniority=["lead"])),
    (Preferences(work_authorization=["DE", "US"], job_types=[]), None),
]


def test_memory_filter_matches_the_row_wise_reference(monkeypatch):
    pairs = _jobs()
    t, meta = _published(pairs, monkeypatch)
    assert meta["filters"] is True and bits.has_filters(t)
    idx = bits.BitsIndex.load(t)
    assert idx.filt is not None and len(idx.filt) == len(pairs)
    for prefs, opts in CASES:
        want = {j["id"] for j, _ in pairs if not violations(j, prefs, options=opts)}
        got = {int(i) for i in idx.ids[idx.filt.mask(prefs, options=opts)]}
        assert got == want, (prefs.model_dump(exclude_defaults=True), opts)


def test_memory_filter_says_what_it_cannot_see(monkeypatch):
    pairs = _jobs()
    t, _ = _published(pairs, monkeypatch)
    idx = bits.BitsIndex.load(t)
    filt = idx.filt
    assert filt.residual(Preferences(dealbreakers=["gambling"]))
    assert filt.residual(Preferences(salary_floor=1_000_000, salary_currency="INR"))
    assert filt.residual(Preferences(), FeedOptions(source="greenhouse"))
    assert not filt.residual(Preferences(dealbreakers=["  "]))
    assert not filt.residual(Preferences(countries=["IN"]), FeedOptions(remote_only=True))
    # with a residual filter the mask is still the column filters: what it would be without that filter
    base = Preferences(countries=["IN"])
    with_db = Preferences(countries=["IN"], dealbreakers=["gambling"], salary_floor=5, salary_currency="INR")
    assert (filt.mask(with_db) == filt.mask(base)).all()
    want = {j["id"] for j, _ in pairs if not violations(j, base)}
    assert {int(i) for i in idx.ids[filt.mask(with_db)]} == want


def test_an_index_published_without_filters_still_loads(monkeypatch):
    t, meta = _published(_jobs(), monkeypatch, filters=False)
    assert meta["filters"] is False and not bits.has_filters(t)
    idx = bits.BitsIndex.load(t)
    assert len(idx) == 11 and idx.filt is None


def test_damaged_filter_chunks_fall_back_to_postgres(monkeypatch):
    t, _ = _published(_jobs(), monkeypatch)
    t.db.execute("DELETE FROM jfilt WHERE chunk = 1")
    idx = bits.BitsIndex.load(t)
    assert len(idx) == 11 and idx.filt is None


def test_republish_drops_the_old_filter_chunks(monkeypatch):
    pairs = _jobs()
    t, _ = _published(pairs, monkeypatch)
    rows = [r for _, r in pairs][:5]
    packed = np.zeros((5, 48), np.uint8)
    bits.publish(t, [r["id"] for r in rows], packed, [None] * 5, [filter_row(r) for r in rows])
    assert t.db.execute("SELECT count(DISTINCT gen) FROM jfilt").fetchone()[0] == 1
    assert len(bits.BitsIndex.load(t).filt) == 5


class _Pg:
    """Answers every query with no rows and keeps the SQL."""

    def __init__(self):
        self.sqls = []

    def execute(self, sql, params=None):
        self.sqls.append(sql)
        return NS(fetchall=lambda: [], fetchone=lambda: None)


class _Sims:
    def title_sims_for(self, ids, q):
        return np.full((len(ids), len(q)), np.nan, dtype=np.float32)


def test_feed_search_filters_the_dense_pool_in_memory(monkeypatch):
    pairs = _jobs()
    t, _ = _published(pairs, monkeypatch)
    pg = _Pg()
    be = CatalogBackend(pg, t)
    prefs = Preferences(countries=["IN"], locations=["Pune"])
    q = np.random.default_rng(9).standard_normal((1, 384)).astype(np.float32)
    timing = {}
    cands = be.retrieve(
        Profile(titles=["Fictional Role"]), prefs, index=_Sims(), title_q=q, body_q=None, timing=timing
    )
    assert timing["dense_memory"] == 1
    assert not any(
        "to_tsvector" not in s for s in pg.sqls
    )  # only the keyword channel asked Postgres anything
    assert {c.job_id for c in cands} == {j["id"] for j, _ in pairs if not violations(j, prefs)}
    local = {c.job_id for c in cands if c.local_rank is not None}
    assert local == {3}  # Pune, allowed, not remote


def test_feed_search_keeps_the_postgres_filter_for_dealbreakers(monkeypatch):
    t, _ = _published(_jobs(), monkeypatch)
    pg = _Pg()
    be = CatalogBackend(pg, t)
    q = np.random.default_rng(9).standard_normal((1, 384)).astype(np.float32)
    timing = {}
    be.retrieve(
        Profile(titles=["Fictional Role"]),
        Preferences(countries=["IN"], dealbreakers=["gambling"]),
        index=_Sims(),
        title_q=q,
        body_q=None,
        timing=timing,
    )
    assert "dense_memory" not in timing and timing["dense_prefiltered"] == 1
    assert any("= ANY(%s::bigint[])" in s for s in pg.sqls)


class _PgIds:
    """Passes every id it is asked about except `drop`, and keeps the id lists it was sent."""

    def __init__(self, drop=()):
        self.drop, self.asked = set(drop), []

    def execute(self, sql, params=None):
        rows = []
        if "= ANY(%s::bigint[])" in sql and "to_tsvector" not in sql:
            ids = [int(x) for x in str(params[0]).strip("{}").split(",") if x]
            self.asked.append(ids)
            rows = [(i,) for i in ids if i not in self.drop]
        return NS(fetchall=lambda: rows, fetchone=lambda: None)


def test_a_dealbreaker_asks_postgres_only_about_rows_the_memory_filter_keeps(monkeypatch):
    """2026-12-07: with a dealbreaker the pool was the nearest rows of the whole catalog (4,000 and up), each a row
    read in Postgres. Now the pool is ranked among the rows that pass the in-memory filters."""
    pairs = _jobs()
    t, _ = _published(pairs, monkeypatch)
    prefs = Preferences(countries=["IN"], locations=["Pune"], dealbreakers=["gambling"])
    allowed = {
        j["id"] for j, _ in pairs if not violations(j, Preferences(countries=["IN"], locations=["Pune"]))
    }
    assert 0 < len(allowed) < len(pairs)
    dropped = min(allowed)  # Postgres finds the dealbreaker in one of them
    pg = _PgIds(drop=[dropped])
    q = np.random.default_rng(9).standard_normal((1, 384)).astype(np.float32)
    timing = {}
    cands = CatalogBackend(pg, t).retrieve(
        Profile(titles=["Fictional Role"]), prefs, index=_Sims(), title_q=q, body_q=None, timing=timing
    )
    assert pg.asked and all(set(ids) <= allowed for ids in pg.asked)
    assert {c.job_id for c in cands} == allowed - {dropped}
    assert timing["dense_prefiltered"] == 1 and timing["local_prefiltered"] == 1
    assert {c.job_id for c in cands if c.local_rank is not None} <= {3}


def test_without_filter_columns_a_dealbreaker_still_uses_the_wide_pool(monkeypatch):
    t, _ = _published(_jobs(), monkeypatch, filters=False)
    pg = _PgIds()
    q = np.random.default_rng(9).standard_normal((1, 384)).astype(np.float32)
    timing = {}
    CatalogBackend(pg, t).retrieve(
        Profile(titles=["Fictional Role"]),
        Preferences(countries=["IN"], dealbreakers=["gambling"]),
        index=_Sims(),
        title_q=q,
        body_q=None,
        timing=timing,
    )
    assert "dense_prefiltered" not in timing and len(pg.asked[0]) == 11  # every row: no column to cut by


def test_one_word_titles_only_top_up_the_keyword_list(monkeypatch):
    prof = Profile(titles=["Design Engineer", "Graduate Engineer Trainee"], skills=["SolidWorks"])
    specific, generic = Q.title_tsqueries(prof, Preferences())
    assert generic == "('engineer')"
    assert (
        specific == "('design' & 'engineer') | ((('design' & 'engineer') | ('engineer')) & (('solidworks')))"
    )
    two = Profile(titles=["Data Analyst"], skills=["SQL"])
    assert Q.title_tsqueries(two, Preferences()) == (Q.title_tsquery(two, Preferences()), None)
    assert Q.title_tsqueries(Profile(titles=["Nurse"]), Preferences()) == (None, "('nurse')")
    assert Q.title_tsqueries(Profile(skills=["SQL"]), Preferences()) == ("('sql')", None)

    t, _ = _published(_jobs(), monkeypatch)
    pg = _Pg()
    CatalogBackend(pg, t).retrieve(prof, Preferences(), index=_Sims(), title_q=None, body_q=None)
    fill = [s for s in pg.sqls if "<> ALL(%s::bigint[])" in s]
    assert len(fill) == 1 and "ORDER BY" not in fill[0] and fill[0].rstrip().endswith("LIMIT %s")


def test_keyword_query_reads_one_country_at_a_time(monkeypatch):
    assert Q.keyword_arms(Preferences(countries=["in"])) == ["IN", ""]
    assert Q.keyword_arms(Preferences(countries=["IN"], remote_ok=False)) == ["IN"]
    assert Q.keyword_arms(Preferences()) is None
    many = ["IN", "SG", "AU", "NZ", "JP", "KR", "DE", "FR"]
    assert Q.keyword_arms(Preferences(countries=many)) is None  # nine arms with the remote one: query once
    assert Q.keyword_arms(Preferences(countries=many, remote_ok=False)) == sorted(many)

    t, _ = _published(_jobs(), monkeypatch)
    prof = Profile(titles=["Design Engineer", "Graduate Engineer Trainee"], skills=["SolidWorks"])
    seen = []

    class Pg(_Pg):
        def execute(self, sql, params=None):
            seen.append((sql, list(params or [])))
            return super().execute(sql, params)

    prefs = Preferences(countries=["IN"])
    CatalogBackend(Pg(), t).retrieve(prof, prefs, index=_Sims(), title_q=None, body_q=None)
    where, wparams = Q.filter_sql(prefs)
    ranked, rp = seen[0]
    assert ranked.count("UNION ALL") == 1 and ranked.count(where) == 2  # two arms, the whole filter in each
    assert ranked.count("UPPER(COALESCE(country_code, '')) = %s AND to_tsvector") == 2
    assert ranked.count("%s") == len(rp)
    assert rp[1] == "IN" and rp[2 + len(wparams)] == "" and rp[-1] == 300
    assert ranked.rstrip().endswith("DESC, m.id LIMIT %s")  # ranked once, outside the arms
    fill, fp = next((s, p) for s, p in seen if "<> ALL(%s::bigint[])" in s)
    assert fill.count("UNION ALL") == 1 and fill.count("%s") == len(fp) and "ORDER BY" not in fill

    seen.clear()
    CatalogBackend(Pg(), t).retrieve(prof, Preferences(), index=_Sims(), title_q=None, body_q=None)
    assert all("UNION ALL" not in s for s, _ in seen) and seen[0][0].count("%s") == len(seen[0][1])
