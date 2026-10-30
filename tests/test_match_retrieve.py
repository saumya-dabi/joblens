"""Stage 1 retrieval, hard filters, the embed job and feed.rank() on a tiny tmp DB of ~30 FICTIONAL jobs, with a
fake bag-of-words embedder injected so no ONNX model is loaded."""

from __future__ import annotations

import re
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from joblens.db import connect, migrate
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import DIM, VectorIndex, VectorStore, load_index
from joblens.profile.models import Preferences, Profile

NOW = datetime.now(UTC)


class FakeEmbedder:
    """Deterministic bag-of-words vectors: shared words => high cosine. Fictional, test-only."""

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for tok in re.findall(r"[a-z0-9+#]+", t.lower()):
                rng = np.random.default_rng(zlib.crc32(tok.encode()))
                out[i] += rng.standard_normal(DIM).astype(np.float32)
            n = np.linalg.norm(out[i])
            out[i] = out[i] / n if n else out[i]
        return out


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


BACKEND_DESC = (
    "About Us\nFICTIONAL company boilerplate about our mission and values.\n\nAbout the role\n"
    "You will build Python services on PostgreSQL and Kafka. 5+ years of experience required."
)
# (title, company, country, workplace, seniority, employment_type, extra)
JOBS = [
    ("Senior Backend Engineer", "Fictional Alpha", "US", "onsite", "senior", "full_time", {"city": "Austin"}),
    ("Backend Engineer", "Fictional Beta", "US", "remote", "mid", "full_time", {}),
    ("Backend Engineer", "Fictional Gamma", "DE", "onsite", "mid", "full_time", {"city": "Berlin"}),
    ("Backend Engineer", "Fictional Kiwi", "NZ", "onsite", "senior", "full_time", {"city": "Auckland"}),
    ("Senior Software Engineer, Backend", "Fictional Delta", "US", "hybrid", "senior", "full_time", {}),
    ("Backend Developer", "Fictional Epsilon", None, "remote", "mid", "full_time", {"location_raw": "Remote"}),
    ("Backend Engineer", "Fictional EuroRemote", None, "remote", "mid", "full_time",
     {"location_raw": "Remote - Europe"}),
    ("Staff Backend Engineer", "Fictional Zeta", "US", "onsite", "lead", "full_time", {}),
    ("Backend Engineering Intern", "Fictional Eta", "US", "onsite", "intern", "internship", {}),
    ("Backend Engineer (Contract)", "Fictional Theta", "US", "remote", "mid", "contract", {}),
    ("Backend Engineer", "Fictional Lowpay", "US", "onsite", "senior", "full_time",
     {"salary_min": 50000, "salary_max": 60000, "salary_currency": "USD", "salary_period": "year"}),
    ("Backend Engineer", "Fictional Highpay", "US", "onsite", "senior", "full_time",
     {"salary_min": 170000, "salary_max": 200000, "salary_currency": "USD", "salary_period": "year"}),
    ("Backend Engineer", "Fictional Eurpay", "US", "onsite", "senior", "full_time",
     {"salary_min": 50000, "salary_max": 60000, "salary_currency": "EUR", "salary_period": "year"}),
    ("Backend Engineer - Crypto", "Fictional Coin", "US", "onsite", "senior", "full_time", {}),
    ("Backend Engineer", "Fictional Gambling Ltd", "US", "onsite", "senior", "full_time", {}),
    ("Backend Engineer", "Fictional Closed", "US", "onsite", "senior", "full_time", {"closed_at": iso(1)}),
    ("Backend Engineer", "Fictional Stale", "US", "onsite", "senior", "full_time", {"posted_at": iso(60)}),
    ("Backend Engineer", "Fictional Private", "US", "onsite", "senior", "full_time", {"owner_user_id": 7}),
    ("Registered Nurse", "Fictional Hospital", "US", "onsite", "mid", "full_time",
     {"description_text": "FICTIONAL. ICU patient care on night shifts, BLS, ACLS."}),
    ("ICU Nurse", "Fictional Clinic", "US", "onsite", "mid", "full_time", {}),
    ("Staff Accountant", "Fictional Ledger", "US", "onsite", "mid", "full_time",
     {"description_text": "FICTIONAL. GAAP, month-end close, reconciliations, Excel."}),
    ("Senior Accountant", "Fictional Books", "GB", "hybrid", "senior", "full_time", {}),
    ("Product Designer", "Fictional Pixel", "US", "remote", "mid", "full_time",
     {"description_text": "FICTIONAL. Figma, prototyping, user research."}),
    ("UX Designer", "Fictional Canvas", "DE", "onsite", "mid", "full_time", {}),
    ("Account Executive", "Fictional Sales", "US", "onsite", "mid", "full_time", {}),
    ("Data Engineer", "Fictional Pipes", "US", "remote", "senior", "full_time",
     {"description_text": "FICTIONAL. Python, Spark, Airflow, PostgreSQL."}),
    ("Frontend Engineer", "Fictional Pages", "US", "onsite", "mid", "full_time", {}),
    ("Platform Engineer", "Fictional Infra", "US", "onsite", "senior", "full_time", {"seniority": None}),
    ("Warehouse Associate", "Fictional Logistics", "US", "onsite", "junior", "part_time", {}),
    ("Backend Engineer", "Fictional NoDesc", "US", "onsite", "senior", "full_time", {"description_text": ""}),
]  # fmt: skip


def make_db(path: Path):
    conn = connect(path)
    migrate(conn)
    for i, (title, company, cc, wp, sen, et, extra) in enumerate(JOBS, 1):
        row = {
            "id": i,
            "fingerprint": f"fictional-{i}",
            "title": title,
            "company_name": company,
            "location_raw": extra.get("location_raw", f"{extra.get('city', 'Somewhere')}, {cc or ''}"),
            "city": extra.get("city"),
            "country_code": cc,
            "workplace": wp,
            "employment_type": et,
            "seniority": extra.get("seniority", sen),
            "description_text": extra.get("description_text", BACKEND_DESC),
            "posted_at": extra.get("posted_at", iso(i % 10)),
            "apply_url": f"https://example.com/jobs/{i}",
        }
        for k in (
            "salary_min",
            "salary_max",
            "salary_currency",
            "salary_period",
            "closed_at",
            "owner_user_id",
        ):
            if k in extra:
                row[k] = extra[k]
        if row.get("owner_user_id"):
            conn.execute(
                "INSERT OR IGNORE INTO users(id, email) VALUES (?, ?)",
                (row["owner_user_id"], "u@example.com"),
            )
        cols = ", ".join(row)
        conn.execute(f"INSERT INTO jobs({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    return conn


@pytest.fixture
def env(tmp_path, monkeypatch):
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    conn = make_db(tmp_path / "match.db")
    fake = FakeEmbedder()
    vroot = tmp_path / "vectors"
    E.run_embed(tmp_path / "match.db", root=vroot, embedder=fake, log=lambda **k: None)
    index = load_index(vroot)
    yield conn, fake, index, vroot
    R.clear_meta_cache()
    F.VEC_CACHE.clear()


BACKEND = Profile(
    titles=["Senior Backend Engineer"],
    total_years=8,
    seniority="senior",
    skills=["Python", "PostgreSQL", "Kafka"],
    locations=["Austin, TX, USA"],
)  # fictional


def ids_of(conn, titles_companies):
    return {r[0] for r in conn.execute("SELECT id, company_name FROM jobs") if r[1] in titles_companies}


# --------------------------------------------------------------------------------------------------------------


def test_body_text_strips_boilerplate():
    t = E.body_text("Backend Engineer", "Fictional Alpha", BACKEND_DESC)
    assert t.startswith("Backend Engineer. About the role")
    assert "mission" not in t
    t2 = E.body_text(
        "X",
        "Acme",
        "About Acme\nAcme is a FICTIONAL leader in widgets.\n\nYou will design widgets daily for FICTIONAL customers.",
    )
    assert "leader" not in t2 and "design widgets" in t2
    assert E.body_text("X", "Acme", "short") == ""
    assert len(E.body_text("X", "Acme", "word " * 400)) <= E.BODY_CHARS + 5


def test_norm_title():
    assert E.norm_title("Software Engineer (m/w/d)") == "software engineer"
    assert E.norm_title("  Data   Analyst (all genders) ") == "data analyst"


def test_embed_job_is_incremental_and_compacts(env, tmp_path):
    conn, fake, index, vroot = env
    visible = len(E.visible_jobs(E.connect_ro(tmp_path / "match.db")))
    assert visible == len(JOBS) - 2  # closed + stale
    assert index.n_jobs == visible
    store = VectorStore(vroot)
    assert store.n_titles < visible  # duplicate titles embedded once
    assert index.n_bodies == visible - 1  # the empty description is recorded, not embedded
    calls = fake.calls
    out = E.run_embed(tmp_path / "match.db", root=vroot, embedder=fake, log=lambda **k: None)
    assert out["titles"]["jobs"] == 0 and out["bodies"]["jobs"] == 0 and fake.calls == calls
    # a job closes, another changes title -> rebuild drops the first, re-embeds the second title
    conn.execute("UPDATE jobs SET closed_at = ? WHERE id = 1", (iso(0),))
    conn.execute("UPDATE jobs SET title = 'Principal Kafka Wrangler' WHERE id = 2")
    out = E.run_embed(tmp_path / "match.db", root=vroot, embedder=fake, rebuild=True, log=lambda **k: None)
    assert out["compact"]["title_jobs"] == visible - 1
    assert out["titles"] == {"jobs": 1, "unique_titles": 1, "secs": out["titles"]["secs"]}
    idx2 = load_index(vroot)
    assert 1 not in idx2.job_ids.tolist() and 2 in idx2.job_ids.tolist()
    files = {p.name for p in vroot.iterdir()}
    assert len([f for f in files if f.startswith("title_vec_")]) == 2  # compacted + the new title


def test_fts_query_is_escaped_and_runs(env):
    conn, *_ = env
    nasty = Profile(titles=['C++ "Engineer" AND NOT (x) NEAR/2 *'], skills=['"quoted"', "C#", "c++", "R&D"])
    q = R.fts_query(nasty, Preferences())
    assert q
    conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? LIMIT 1", (q,)).fetchall()
    assert R.fts_query(Profile(), Preferences()) is None


def test_fts_relaxed_query_pairs_title_words_and_runs(env):
    conn, *_ = env
    prof = Profile(titles=["Senior Mathematics Teacher", "Junior Maths Instructor"])  # fictional
    q = R.fts_relaxed_query(prof, Preferences())
    # seniority words dropped; every pair of the remaining words, across titles too
    assert q.count(" AND ") == 6 and '"senior"' not in q and '"junior"' not in q
    assert 'title : ("mathematics" AND "teacher")' in q and 'title : ("teacher" AND "instructor")' in q
    conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? LIMIT 1", (q,)).fetchall()
    nasty = Profile(titles=['C++ "Engineer" AND NOT (x) NEAR/2 *'])
    conn.execute(
        "SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? LIMIT 1",
        (R.fts_relaxed_query(nasty, Preferences()),),
    ).fetchall()
    assert R.fts_relaxed_query(Profile(titles=["Senior Accountant"]), Preferences()) is None  # one word


def test_relaxed_bm25_fills_a_starved_strict_query(env, monkeypatch):
    """The strict query needs every word of one title ("platform backend engineer" matches no job title); the
    relaxed fill finds jobs sharing two of the words, after the strict hits, and only when BM25 is short."""
    conn, fake, index, _ = env
    prof = Profile(titles=["Platform Backend Engineer"], skills=["Python"])  # fictional
    prefs = Preferences(countries=["US"], remote_ok=True)
    meta = R.get_meta(conn)
    assert R.bm25_search(conn, R.fts_query(prof, prefs), meta, meta.mask(prefs)) == []
    tq = fake.embed(["platform backend engineer"])
    monkeypatch.setattr(R, "BM25_RELAX", False)
    off = R.retrieve(conn, prof, prefs, index=index, title_q=tq, body_q=None, now=NOW)
    assert all(c.bm25_rank is None for c in off)
    monkeypatch.setattr(R, "BM25_RELAX", True)
    on = R.retrieve(conn, prof, prefs, index=index, title_q=tq, body_q=None, now=NOW)
    bm = {c.job_id for c in on if c.bm25_rank is not None}
    titles = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM jobs")}

    def shared(t: str) -> int:
        return len(
            {
                w
                for w in re.findall(r"[a-z]+", t.lower())
                for s in ("platform", "backend", "engineer")
                if w.startswith(s)
            }
        )

    assert bm and all(shared(titles[j]) >= 2 for j in bm)
    assert (
        ids_of(conn, {"Fictional Alpha", "Fictional Infra"}) <= bm
    )  # Senior Backend Engineer, Platform Engineer


def test_dense_rank_scores_compare_jobs_with_and_without_a_body_vector():
    """Body cosines run lower than title cosines, so 0.7*title + 0.3*body ranks every job WITH a description
    vector below a title-only job of the same title; "centered" makes the two groups comparable."""
    tsim = np.array([1.0, 1.0, 0.98, 0.9, 0.5], dtype=np.float32)
    bsim = np.array([np.nan, 0.80, 0.70, 0.60, 0.95], dtype=np.float32)
    fused = np.where(np.isnan(bsim), tsim, 0.7 * tsim + 0.3 * np.nan_to_num(bsim))
    allowed = np.ones(5, dtype=bool)
    assert int(np.argmax(fused)) == 0 and fused[1] < fused[0]  # the bias: same title, has a body -> lower
    s = R.dense_rank_scores(tsim, bsim, fused, allowed, k=3)
    ref = (0.80 + 0.70 + 0.60) / 3  # mean body cosine of the top 3 by title among jobs with a body vector
    assert s[0] == pytest.approx(1.0)  # no body vector: the title alone
    assert s[1] == pytest.approx(1.0 + R.BODY_TILT * (0.80 - ref)) and s[1] > s[0]  # better body than typical
    assert s[3] < tsim[3]  # a worse description than typical lowers the job
    with_body = [1, 2, 3, 4]  # the order among jobs with a body vector is the fused order
    assert list(np.argsort(-s[with_body])) == list(np.argsort(-fused[with_body]))
    assert R.dense_rank_scores(tsim, np.full(5, np.nan, np.float32), tsim, allowed).tolist() == tsim.tolist()


PREF_CASES = [
    Preferences(countries=["US"], remote_ok=True),
    Preferences(countries=["US"], remote_ok=False),
    Preferences(countries=["DE"], remote_ok=True),
    Preferences(countries=["NZ"], remote_ok=False),
    Preferences(countries=[], job_types=["full_time"], seniority=["senior"]),
    Preferences(countries=["US"], salary_floor=100000, salary_currency="USD"),
    Preferences(dealbreakers=["crypto", "gambling"], job_types=["full_time", "contract"]),
    Preferences(seniority=["intern"], job_types=["internship"]),
]


@pytest.mark.parametrize("prefs", PREF_CASES)
def test_mask_matches_rowwise_violations(env, prefs):
    conn, *_ = env
    meta = R.get_meta(conn)
    for uid in (None, 7):
        mask = meta.mask(prefs, user_id=uid)
        allowed = {int(i) for i in meta.ids[mask]}
        rows = conn.execute("SELECT * FROM jobs").fetchall()
        expect = {r["id"] for r in rows if not R.violations(dict(r), prefs, user_id=uid)}
        assert allowed == expect


def test_hard_filter_semantics(env):
    conn, *_ = env
    meta = R.get_meta(conn)
    by_company = {r["company_name"]: dict(r) for r in conn.execute("SELECT * FROM jobs")}
    us = Preferences(countries=["US"], remote_ok=True)
    assert R.violations(by_company["Fictional EuroRemote"], us) == ["country"]  # remote, Europe only
    assert R.violations(by_company["Fictional Epsilon"], us) == []  # remote anywhere
    assert R.violations(by_company["Fictional Gamma"], us) == ["country"]
    assert R.violations(by_company["Fictional Private"], us) == ["owner"]
    assert R.violations(by_company["Fictional Private"], us, user_id=7) == []
    assert "closed" in R.violations(by_company["Fictional Closed"], us)
    assert "stale" in R.violations(by_company["Fictional Stale"], us)
    de = Preferences(countries=["DE"], remote_ok=True)
    assert R.violations(by_company["Fictional EuroRemote"], de) == []
    floor = Preferences(countries=["US"], salary_floor=100000, salary_currency="USD")
    assert R.violations(by_company["Fictional Lowpay"], floor) == ["salary"]
    assert R.violations(by_company["Fictional Eurpay"], floor) == []  # other currency: not comparable
    assert R.violations(by_company["Fictional Highpay"], floor) == []
    sen = Preferences(seniority=["senior"])
    assert R.violations(by_company["Fictional Zeta"], sen) == []  # lead is adjacent
    assert "seniority" in R.violations(by_company["Fictional Eta"], sen)
    assert R.violations(by_company["Fictional Infra"], sen) == []  # unknown seniority passes
    db = Preferences(dealbreakers=["CRYPTO", "gambling"])
    assert R.violations(by_company["Fictional Coin"], db) == ["dealbreaker"]
    assert R.violations(by_company["Fictional Gambling Ltd"], db) == ["dealbreaker"]
    opts = R.FeedOptions(remote_only=True, max_age_days=45)
    assert "remote" in R.violations(by_company["Fictional Alpha"], us, options=opts)
    assert meta.n == len(JOBS) - 2


def test_dense_search_respects_restrictive_filters(env):
    conn, fake, index, _ = env
    meta = R.get_meta(conn)
    nz = Preferences(countries=["NZ"], remote_ok=False)
    mask = meta.mask(nz)
    q = fake.embed(["backend engineer"])
    res = R.dense_search(index, q, fake.embed(["python backend"])[0], meta, mask, k=5)
    kiwi = next(iter(ids_of(conn, {"Fictional Kiwi"})))
    assert res.ids == [kiwi]  # the only allowed job, even though k=5 and many US jobs score as high


def test_internships_need_an_explicit_preference(env):
    conn, *_ = env
    meta = R.get_meta(conn)
    by_company = {r["company_name"]: dict(r) for r in conn.execute("SELECT * FROM jobs")}
    eta = by_company["Fictional Eta"]  # seniority intern, employment_type internship
    junior = Preferences(seniority=["junior"], job_types=[])  # intern is the adjacent band, but not asked for
    assert "internship" in R.violations(eta, junior)
    intern_level = dict(eta, employment_type="full_time")  # "Recruitment Coordinator Intern", full_time
    assert "internship" in R.violations(intern_level, Preferences(seniority=["junior", "mid"]))
    assert R.violations(eta, Preferences(seniority=["intern"], job_types=["internship"])) == []
    assert R.violations(eta, Preferences(job_types=["internship"])) == []
    eta_id = next(iter(ids_of(conn, {"Fictional Eta"})))
    for prefs, allowed in ((junior, False), (Preferences(seniority=["intern"], job_types=[]), True)):
        assert (eta_id in set(meta.ids[meta.mask(prefs)].tolist())) is allowed


def test_dealbreaker_in_description_is_rechecked_row_wise(env):
    conn, *_ = env
    row = dict(conn.execute("SELECT * FROM jobs WHERE company_name = 'Fictional Alpha'").fetchone())
    row["description_text"] = "FICTIONAL. We build sports-betting tools."
    assert R.violations(row, Preferences(dealbreakers=["betting"])) == ["dealbreaker"]
    assert R.violations(row, Preferences(dealbreakers=["bet"])) == []  # whole word only in the description


def test_local_channel_finds_jobs_in_the_users_city(env):
    conn, fake, index, _ = env
    meta = R.get_meta(conn)
    local = meta.local_mask({"austin"})
    alpha = next(iter(ids_of(conn, {"Fictional Alpha"})))
    assert local is not None and set(meta.ids[local].tolist()) == {alpha}
    assert meta.local_mask(set()) is None
    mask = meta.mask(Preferences(countries=["US"]))
    q = fake.embed(["registered nurse"])
    res = R.dense_search(index, q, None, meta, mask, k=2, local=local)
    assert res.local_ids == [alpha] and alpha in res.title_sim
    c = R.rrf_fuse([], res.ids, local_ids=res.local_ids)
    assert any(x.job_id == alpha and x.local_rank == 1 for x in c)


def test_title_sims_for_matches_dense(env):
    conn, fake, index, _ = env
    q = fake.embed(["backend engineer", "registered nurse"])
    tsim, _, _ = index.dense(q, None)
    ids = index.job_ids[:6]
    per = index.title_sims_for(ids, q)
    assert per.shape == (6, 2)
    assert np.allclose(per.max(axis=1), tsim[:6], atol=1e-3)
    assert np.isnan(index.title_sims_for(np.array([999999]), q)).all()


def _rj(jid, company, title, score, loc="X"):
    return F.RankedJob(jid, score, {}, {}, title, company, loc, None, None)


def test_diversify_collapses_and_caps_companies():
    items = [
        _rj(1, "ConvenientMD", "Registered Nurse", 90, "Dover, NH"),
        _rj(2, "ConvenientMD", "Registered Nurse (RN)", 89, "Concord, NH"),  # same posting, other city
        _rj(3, "ConvenientMD", "Nurse Manager", 88),
        _rj(4, "ConvenientMD", "Charge Nurse", 87),
        _rj(5, "Fictional Clinic", "ICU Nurse", 80),
        _rj(6, "Fictional Hospital", "Registered Nurse", 79),
        _rj(7, "ConvenientMD Inc.", "Float Nurse", 78),
    ]
    out = F.diversify(items)
    assert [r.job_id for r in out][:4] == [1, 3, 5, 6]
    assert out[0].evidence["also_ids"] == [2] and out[0].evidence["also_locations"] == ["Concord, NH"]
    assert {r.job_id for r in out} == {1, 3, 4, 5, 6, 7}  # capped entries move down, nothing is lost
    for i in range(len(out)):
        win = [F.company_key(r.company_name) for r in out[max(0, i - 9) : i + 1]]
        assert win.count("convenientmd") <= 2 or i >= 4  # only once nothing else is left
    assert [r.job_id for r in F.diversify(items, per_company=0)] == [1, 3, 4, 5, 6, 7]
    assert F.posting_key("Acme", "Financial Controller - Waukesha, WI", "Waukesha, Wisconsin") == (
        "acme",
        "financial controller",
    )
    assert F.posting_key("Acme", "Product Manager - AI", "Remote") != F.posting_key(
        "Acme", "Product Manager - Payments", "Remote"
    )


def test_rrf_fuse():
    c = R.rrf_fuse([1, 2, 3], [3, 4])
    assert [x.job_id for x in c][:1] == [3]
    d = {x.job_id: x for x in c}
    assert d[3].bm25_rank == 3 and d[3].dense_rank == 1
    assert d[3].rrf == pytest.approx(1 / 63 + 1 / 61)
    assert d[4].bm25_rank is None


def test_rank_contract_and_constraints(env):
    conn, fake, index, _ = env
    prefs = Preferences(
        target_titles=["Backend Engineer"], countries=["US"], remote_ok=True, seniority=["senior"],
        salary_floor=100000, salary_currency="USD", dealbreakers=["crypto"],
    )  # fmt: skip
    timing: dict = {}
    out = F.rank_all(conn, BACKEND, prefs, embedder=fake, index=index, now=NOW, timing=timing)
    top = out[:5]
    assert out and all(isinstance(r, F.RankedJob) for r in out)
    assert [r.score for r in out] == sorted((r.score for r in out), reverse=True)
    assert all(0 <= r.score <= 100 for r in out)
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM jobs")}
    for r in out:
        assert R.violations(rows[r.job_id], prefs, now=NOW) == []
        assert set(r.retrieval) >= {"bm25_rank", "dense_rank", "rrf"}
        assert set(r.components) == {
            "title",
            "skills",
            "seniority",
            "location",
            "freshness",
            "salary",
            "competition",
        }
    companies = [r.company_name for r in out]
    for banned in ("Fictional Coin", "Fictional Lowpay", "Fictional Gamma", "Fictional Closed", "Fictional Stale",
                   "Fictional Private", "Fictional EuroRemote", "Fictional Eta"):  # fmt: skip
        assert banned not in companies
    # remote_ok: the remote US job is as reachable as the one in the user's city (Austin)
    assert top[0].company_name in {
        "Fictional Alpha",
        "Fictional Highpay",
        "Fictional Delta",
        "Fictional Beta",
    }
    assert "backend" in top[0].evidence["matched_title_tokens"]
    assert top[0].evidence["matched_skills"]
    assert top[0].url and top[0].location
    nurse = [r for r in out if "Nurse" in r.title]
    assert not nurse or nurse[0].score < top[0].score
    assert timing["candidates"] >= len(out) and "bm25_ms" in timing and "dense_ms" in timing


def test_rank_public_signature_with_injected_embedder(env, monkeypatch):
    conn, fake, index, _ = env
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    try:
        out = F.rank(conn, BACKEND, Preferences(countries=["US"]), limit=3, user_id=7)
        assert len(out) == 3
        out_all = F.rank(conn, BACKEND, Preferences(countries=["US"]), limit=50, user_id=7)
        assert "Fictional Private" in {r.company_name for r in out_all}  # the owner sees their private job
        calls = fake.calls
        F.rank(conn, BACKEND, Preferences(countries=["US"]), limit=3)
        assert fake.calls == calls  # query vectors cached per text sha
    finally:
        E.set_query_embedder(None)


def test_rank_works_with_partial_and_no_vectors(env):
    conn, fake, index, _ = env
    prefs = Preferences(target_titles=["Backend Engineer"], countries=["US"])
    # titles only: drop every body vector
    no_bodies = VectorIndex(index.title_segs, [], index.job_ids, index.title_row, np.full(index.n_jobs, -1))
    a = F.rank_all(conn, BACKEND, prefs, embedder=fake, index=no_bodies, now=NOW)
    b = F.rank_all(conn, BACKEND, prefs, embedder=fake, index=VectorIndex.empty(), now=NOW)  # BM25 only
    assert a and b
    assert all(r.retrieval["dense_rank"] is None for r in b)
    assert any(r.retrieval["dense_rank"] is not None for r in a)


def test_profile_query_text():
    prefs = Preferences(target_titles=["Backend Engineer"], industries=["Fintech"])
    t = F.profile_query_text(BACKEND, prefs)
    assert t.startswith("Backend Engineer.")
    assert "Senior Backend Engineer" in t and "Python" in t and "Fintech" in t
    assert F.title_query_texts(BACKEND, Preferences()) == ["senior backend engineer"]


# --- run 6 (S2): body (description-only) channels and body similarities in Stage 2 ---------------------------


def test_body_sims_for_matches_dense(env):
    conn, fake, index, _ = env
    q = fake.embed(["python postgresql kafka services"])[0]
    _, bsim, _ = index.dense(fake.embed(["backend engineer"]), q)
    ids = np.concatenate([index.job_ids, np.array([999999])])
    got = index.body_sims_for(ids, q)
    assert np.allclose(got[:-1], bsim, atol=1e-3, equal_nan=True)
    assert np.isnan(got[-1])  # unknown job
    nodesc = next(iter(ids_of(conn, {"Fictional NoDesc"})))
    assert np.isnan(index.body_sims_for(np.array([nodesc]), q)[0])  # no body vector
    assert F.body_sims(index, [nodesc, 999999], q) == {} and F.body_sims(index, [1], None) == {}


def test_body_channels_rank_by_description_alone(env):
    conn, fake, index, _ = env
    meta = R.get_meta(conn)
    mask = meta.mask(Preferences())
    title_q = fake.embed(["registered nurse"])
    body_q = fake.embed(["python services on postgresql and kafka"])[0]
    local = meta.local_mask({"austin", "berlin", "auckland"})
    off = R.dense_search(index, title_q, body_q, meta, mask, k=3, local=local, body_k=0, local_body_k=0)
    assert off.body_ids == [] and off.local_body_ids == []
    res = R.dense_search(index, title_q, body_q, meta, mask, k=3, local=local, body_k=5, local_body_k=2)
    assert len(res.body_ids) == 5 and len(res.local_body_ids) == 2
    nodesc = next(iter(ids_of(conn, {"Fictional NoDesc"})))
    assert nodesc not in res.body_ids  # only jobs with a body vector
    sims = [res.body_sim[j] for j in res.body_ids]
    assert sims == sorted(sims, reverse=True)
    assert set(res.local_body_ids) <= set(meta.ids[local].tolist())
    _, bsim, _ = index.dense(title_q, body_q)
    allowed = meta.contains(index.job_ids, mask) & ~np.isnan(bsim)
    assert res.body_sim[res.body_ids[0]] == pytest.approx(float(np.nanmax(np.where(allowed, bsim, np.nan))))


def test_rrf_fuse_body_channel_and_merge_ranked():
    assert R.merge_ranked([1, 2, 3], [4, 1, 5]) == [1, 4, 2, 3, 5]
    assert R.merge_ranked() == [] and R.merge_ranked([], [7]) == [7]
    c = {x.job_id: x for x in R.rrf_fuse([1, 2], [2, 3], body_ids=[9, 2])}
    assert c[9].body_rank == 1 and c[9].bm25_rank is None and c[9].rrf == pytest.approx(1 / 61)
    assert c[2].body_rank == 2 and c[2].rrf == pytest.approx(1 / 62 + 1 / 61 + 1 / 62)
    assert c[9].retrieval()["body_rank"] == 1


def test_feed_scores_with_body_similarity_everywhere_alike(env):
    conn, fake, index, _ = env
    prefs = Preferences(countries=["US"], remote_ok=True)
    out = F.rank_all(conn, BACKEND, prefs, embedder=fake, index=index, now=NOW, diversity=False)
    with_body = [r for r in out if r.evidence["body_sim"] is not None]
    assert with_body and all("body_rank" in r.retrieval for r in out)
    # a brought-in job is scored with the same body similarity as the feed scores it with
    r0 = with_body[0]
    mine = F.rank_user_jobs(
        conn, BACKEND, prefs, [{"job_id": r0.job_id, "via": "paste"}], session_id="s", user_id=None,
        now=NOW, embedder=fake, index=index,
    )  # fmt: skip
    assert mine[0].score == pytest.approx(r0.score)
    assert mine[0].evidence["body_sim"] == pytest.approx(r0.evidence["body_sim"], abs=1e-3)


# --- S2 second pass: Stage 2 title cosines without seniority words -------------------------------------------


def test_role_title_drops_only_seniority_words():
    assert F.role_title("Senior Application Support Engineer") == "application support engineer"
    assert F.role_title("Sr. Accountant") == "accountant"
    assert F.role_title("Junior QA Specialist") == "qa specialist"
    assert F.role_title("Quality Engineer II") == "quality engineer"
    assert F.role_title("Software Engineer 3") == "software engineer"
    assert F.role_title("Senior Staff Software Engineer") == "staff software engineer"
    # role nouns and levels that are part of the role stay; a bare level word is kept rather than emptied
    assert F.role_title("Lead Teacher") == "lead teacher"
    assert F.role_title("Principal Data Scientist") == "principal data scientist"
    assert F.role_title("Senior") == "senior"
    assert F.role_query_texts(BACKEND, Preferences()) == ["backend engineer"]
    assert F.title_query_texts(BACKEND, Preferences()) == ["senior backend engineer"]  # retrieval unchanged


def test_stage2_title_sims_compare_roles_not_levels(env):
    conn, fake, index, _ = env
    rows = {r[1]: r[0] for r in conn.execute("SELECT id, company_name FROM jobs")}
    alpha, beta, books = rows["Fictional Alpha"], rows["Fictional Beta"], rows["Fictional Books"]
    ids = [alpha, beta, books]  # Senior Backend Engineer, Backend Engineer, Senior Accountant
    tq = F.title_query_texts(BACKEND, Preferences())
    title_q = fake.embed(tq)
    sims = F._title_sims(index, ids, title_q, tq, BACKEND, Preferences(), fake)
    full = index.title_sims_for(np.asarray(ids), title_q)[:, 0]
    role = index.title_sims_for(np.asarray(ids), fake.embed(["backend engineer"]))[:, 0]
    for j, jid in enumerate(ids):
        best, per = sims[jid]
        assert best == pytest.approx(float(full[j]), abs=1e-4)  # the max (evidence) still uses the full title
        assert per == [pytest.approx(float(role[j]), abs=1e-4)]
    # a shared "senior" no longer lifts an unrelated role, and the same role without the level is not penalised
    assert sims[books][1][0] < full[2] and sims[books][1][0] < 0.2
    assert sims[beta][1][0] == pytest.approx(1.0, abs=1e-3) and full[1] < 0.95
    # no seniority words: the title queries are reused, no extra embedding
    calls = fake.calls
    p = Profile(titles=["Backend Engineer"], skills=["Python"])
    tq2 = F.title_query_texts(p, Preferences())
    out = F._title_sims(index, ids, fake.embed(tq2), tq2, p, Preferences(), fake)
    assert fake.calls == calls + 1 and out[beta][1][0] == pytest.approx(1.0, abs=1e-3)
