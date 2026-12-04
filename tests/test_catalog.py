"""Slim served catalog (DR-032): Turso HTTP client, SQL builders, sync diffing and the vector adapter, offline.

The live parity test (Postgres filter == JobMeta.mask on the same rows) is marked `supabase` and needs
CATALOG_DB_URL / CATALOG_DB_PASSWORD / TURSO_DATABASE_URL / TURSO_AUTH_TOKEN. All job data here is fictional.
"""

from __future__ import annotations

import base64
import json
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np
import pytest

from joblens import db
from joblens.catalog import query as Q
from joblens.catalog import sync as S
from joblens.catalog.backend import TursoVectors, sign_bits
from joblens.catalog.turso import RETRIES, Turso, TursoError
from joblens.match.retrieve import FeedOptions, JobMeta
from joblens.match.vectors import DIM, VectorIndex
from joblens.profile.models import Preferences, Profile

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).standard_normal(DIM).astype(np.float32)
    return v / np.linalg.norm(v)


# --- Turso client ---------------------------------------------------------------------------------------------------


class _FakeTursoServer:
    """Speaks just enough Hrana v2 pipeline for the client: records requests, answers from a dict of tables."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.auth: list[str] = []
        self.tables: dict[str, dict[int, list[Any]]] = {"jvec": {}, "jdesc": {}}
        self.fail = False

    @staticmethod
    def _val(a: dict[str, Any]) -> Any:
        if a["type"] == "null":
            return None
        if a["type"] == "integer":
            return int(a["value"])
        if a["type"] == "blob":
            s = a["base64"]
            return base64.b64decode(s + "=" * (-len(s) % 4))
        return a.get("value")

    @staticmethod
    def _enc(v: Any) -> dict[str, Any]:
        if v is None:
            return {"type": "null"}
        if isinstance(v, int):
            return {"type": "integer", "value": str(v)}
        if isinstance(v, bytes):
            return {"type": "blob", "base64": base64.b64encode(v).decode()}
        return {"type": "text", "value": v}

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/pipeline"
        self.auth.append(request.headers["authorization"])
        body = json.loads(request.content)
        self.requests.append(body)
        if self.fail:
            return httpx.Response(500)
        results = []
        for req in body["requests"]:
            if req["type"] == "close":
                results.append({"type": "ok", "response": {"type": "close"}})
                continue
            sql, args = req["stmt"]["sql"], [self._val(a) for a in req["stmt"]["args"]]
            rows: list[list[Any]] = []
            if sql.startswith("INSERT OR REPLACE INTO jvec"):
                self.tables["jvec"][args[0]] = args
            elif sql.startswith("INSERT OR REPLACE INTO jdesc"):
                self.tables["jdesc"][args[0]] = args
            elif sql.startswith("DELETE FROM"):
                t = sql.split()[2]
                for a in args:
                    self.tables[t].pop(a, None)
            elif sql.startswith("SELECT job_id, title, body FROM jvec"):
                rows = [
                    [self._enc(x) for x in self.tables["jvec"][a]] for a in args if a in self.tables["jvec"]
                ]
            elif sql.startswith("SELECT job_id, description_z FROM jdesc"):
                rows = [
                    [self._enc(x) for x in self.tables["jdesc"][a]] for a in args if a in self.tables["jdesc"]
                ]
            elif sql.startswith("BAD"):
                results.append({"type": "error", "error": {"message": "near BAD: syntax error"}})
                continue
            results.append(
                {"type": "ok", "response": {"type": "execute", "result": {"cols": [], "rows": rows}}}
            )
        return httpx.Response(200, json={"results": results})

    def client(self) -> Turso:
        return Turso(
            "libsql://fictional-db.turso.io", "tok-fictional", transport=httpx.MockTransport(self.handler)
        )


def test_turso_sends_typed_args_and_round_trips_blobs():
    srv = _FakeTursoServer()
    t = srv.client()
    blob = np.arange(5, dtype=np.float16).tobytes()
    t.execute("INSERT OR REPLACE INTO jvec (job_id, title, body) VALUES (?, ?, ?)", 7, blob, None)
    args = srv.requests[0]["requests"][0]["stmt"]["args"]
    assert [a["type"] for a in args] == ["integer", "blob", "null"]
    assert srv.requests[0]["requests"][-1] == {"type": "close"}
    assert srv.auth == ["Bearer tok-fictional"]
    got = Turso.rows(t.execute("SELECT job_id, title, body FROM jvec WHERE job_id IN (?)", 7))
    assert got == [[7, blob, None]]


def test_turso_errors_never_echo_the_token():
    srv = _FakeTursoServer()
    t = srv.client()
    with pytest.raises(TursoError, match="syntax error") as e:
        t.execute("BAD SQL")
    assert "tok-fictional" not in str(e.value)
    srv.fail = True
    with pytest.raises(TursoError, match="HTTP 500") as e:
        t.execute("SELECT 1")
    assert "tok-fictional" not in str(e.value)


def test_turso_requires_url_and_token(monkeypatch):
    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    with pytest.raises(TursoError):
        Turso()


# --- SQL builders ---------------------------------------------------------------------------------------------------


def test_filter_sql_params_line_up_with_placeholders():
    prefs = Preferences(
        countries=["in"],
        remote_ok=True,
        job_types=["full_time"],
        seniority=["mid"],
        salary_floor=1_000_000,
        salary_currency="inr",
        dealbreakers=["Fictional Gambling"],
    )
    where, params = Q.filter_sql(prefs, now=NOW, options=FeedOptions(source="greenhouse", remote_only=True))
    assert where.count("%s") == len(params)
    assert params[0] == NOW - timedelta(days=45)
    assert (
        ["IN"] in params
        and "INR" in params
        and "fictional gambling" in params
        and '[{"id": "greenhouse"}]' in params
    )
    assert "intern" in where  # no internships unless asked


def test_tsquery_quotes_user_text():
    prof = Profile(titles=["Data Analyst"], skills=["SQL", "it's & | !"])
    tsq = Q.title_tsquery(prof, Preferences())
    assert tsq.startswith("('data' & 'analyst')")
    assert "'it' <-> 's'" in tsq  # operators in user text never reach to_tsquery unquoted
    assert "!" not in tsq.replace("'", "")
    assert Q.relaxed_tsquery(Profile(titles=["Analyst"]), Preferences()) is None
    assert Q.relaxed_tsquery(Profile(titles=["Senior Data Analyst"]), Preferences()).count("&") >= 1


def test_sign_bits_match_the_vector_signs():
    v = _unit(1)
    b = sign_bits(v)
    assert len(b) == DIM and set(b) <= {"0", "1"}
    assert [c == "1" for c in b] == [x > 0 for x in v]


# --- sync -----------------------------------------------------------------------------------------------------------


class _FakeStore:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.meta: dict[str, str] = {}
        self.calls: list[str] = []

    def hashes(self) -> dict[int, str]:
        return {i: r["content_hash"] for i, r in self.rows.items()}

    def upsert(self, rows, batch: int = 1000) -> int:
        self.calls.append(f"upsert:{len(rows)}")
        for r in rows:
            self.rows[int(r["id"])] = dict(r)
        return len(rows)

    def delete(self, ids, batch: int = 5000) -> int:
        ids = list(ids)
        self.calls.append(f"delete:{len(ids)}")
        for i in ids:
            self.rows.pop(i, None)
        return len(ids)

    def set_meta(self, key: str, value: str) -> None:
        self.meta[key] = value


def _db(tmp_path):
    conn = db.connect(tmp_path / "jl.db")
    db.migrate(conn)
    return conn


def _add(conn, jid: int, *, title: str, days_ago: float = 1, closed: bool = False, **cols) -> None:
    ts = (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = dict(id=jid, fingerprint=f"fp-{jid}", title=title, company_name="Fictional Co", first_seen_at=ts)
    if closed:
        base["closed_at"] = ts
    base.update(cols)
    conn.execute(
        f"INSERT INTO jobs({', '.join(base)}) VALUES ({', '.join('?' * len(base))})", tuple(base.values())
    )
    conn.commit()


def _index(ids: list[int], with_body: set[int]) -> VectorIndex:
    tv = np.stack([_unit(i) for i in ids]).astype(np.float16)
    bids = [i for i in ids if i in with_body]
    bv = np.stack([_unit(1000 + i) for i in bids]).astype(np.float16) if bids else None
    return VectorIndex.from_arrays(tv, np.array(ids), np.arange(len(ids)), bv, np.array(bids, dtype=np.int64))


def test_sync_writes_only_changes_and_removes_gone_jobs(tmp_path):
    conn = _db(tmp_path)
    _add(
        conn,
        1,
        title="Fictional Data Analyst",
        city="Pune",
        country_code="IN",
        description_text="Fictional JD",
    )
    _add(conn, 2, title="Fictional Remote Engineer", workplace="remote", location_raw="Remote - EMEA")
    _add(conn, 3, title="Fictional Old Role", days_ago=90)  # not visible
    _add(conn, 4, title="Fictional Closed Role", closed=True)
    _add(conn, 5, title="Fictional No Vector", salary_max=100.0, salary_period="hour", salary_currency="usd")
    idx = _index([1, 2, 3, 4], with_body={1})
    store, srv = _FakeStore(), _FakeTursoServer()
    rep = S.sync(conn, idx, store, srv.client(), threads=1)
    assert (
        sorted(store.rows) == [1, 2, 5] and rep.visible == 3 and rep.upserted == 3 and rep.no_title_vec == 1
    )
    r1, r2, r5 = store.rows[1], store.rows[2], store.rows[5]
    assert r1["city_norm"] == "pune" and r1["title_bits"] == sign_bits(_unit(1))
    assert r2["remote_regions"] == ["emea"]
    assert r5["title_bits"] is None and r5["sal_cur"] == "USD" and r5["sal_top"] > 100
    assert S.unpack_desc(srv.tables["jdesc"][1][1]) == "Fictional JD"
    t, b = srv.tables["jvec"][1][1], srv.tables["jvec"][1][2]
    assert np.allclose(np.frombuffer(t, np.float16), _unit(1).astype(np.float16)) and b is not None
    assert srv.tables["jvec"][2][2] is None

    # second pass: nothing changed, nothing written
    srv.requests.clear()
    rep = S.sync(conn, idx, store, srv.client(), threads=1)
    assert rep.unchanged == 3 and rep.upserted == 0 and rep.deleted == 0 and srv.requests == []

    # a title edit and a closure
    conn.execute("UPDATE jobs SET title = 'Fictional Senior Data Analyst' WHERE id = 1")
    conn.execute("UPDATE jobs SET closed_at = first_seen_at WHERE id = 2")
    conn.commit()
    store.calls.clear()
    rep = S.sync(conn, idx, store, srv.client(), threads=1)
    assert rep.upserted == 1 and rep.deleted == 1 and sorted(store.rows) == [1, 5]
    assert store.rows[1]["title"] == "Fictional Senior Data Analyst" and 2 not in srv.tables["jvec"]
    assert store.calls == ["upsert:1", "delete:1"]
    assert json.loads(store.meta["last_sync"])["deleted"] == 1


def test_sync_dry_run_writes_nothing(tmp_path):
    conn = _db(tmp_path)
    _add(conn, 1, title="Fictional Analyst")
    store, srv = _FakeStore(), _FakeTursoServer()
    rep = S.sync(conn, _index([1], set()), store, srv.client(), dry_run=True)
    assert rep.upserted == 1 and store.rows == {} and srv.requests == []


def test_turso_vectors_match_the_local_index():
    ids = [11, 12, 13]
    idx = _index(ids, with_body={11, 13})
    srv = _FakeTursoServer()
    for j in ids:
        pos = int(idx.positions(np.array([j]))[0])
        tv, bv = S._vec(idx, "title", pos), S._vec(idx, "body", pos)
        srv.tables["jvec"][j] = [j, S._f16(tv), S._f16(bv)]
    tvx = TursoVectors(srv.client(), n_jobs=3)
    Qm = np.stack([_unit(50), _unit(51)])
    arr = np.array([13, 11, 99, 12])
    want, got = idx.title_sims_for(arr, Qm), tvx.title_sims_for(arr, Qm)
    assert np.allclose(np.nan_to_num(want, nan=-9), np.nan_to_num(got, nan=-9), atol=1e-3)
    wb, gb = idx.body_sims_for(arr, _unit(52)), tvx.body_sims_for(arr, _unit(52))
    assert np.allclose(np.nan_to_num(wb, nan=-9), np.nan_to_num(gb, nan=-9), atol=1e-3)
    n = len(srv.requests)
    tvx.title_sims_for(arr, Qm)
    assert len(srv.requests) == n  # cached per request


# --- live parity (needs the catalog stores) -------------------------------------------------------------------------


@pytest.mark.supabase
def test_live_filter_matches_jobmeta_mask(tmp_path):
    """Synced rows get negative ids (never real jobs) and are removed afterwards."""
    for k in ("CATALOG_DB_URL", "CATALOG_DB_PASSWORD"):
        if not os.environ.get(k):
            pytest.skip(f"{k} not set")
    from joblens.catalog.pg import PgStore, connect

    pg = connect()
    store = PgStore(pg)
    store.migrate()
    rows = [
        (1, "Fictional Analyst", dict(country_code="IN", employment_type="full_time", seniority="mid")),
        (2, "Fictional Intern", dict(country_code="IN", seniority="intern")),
        (3, "Fictional Remote Dev", dict(workplace="remote", location_raw="Remote, EMEA")),
        (4, "Fictional Remote Dev US", dict(workplace="remote", location_raw="Remote (US only)")),
        (5, "Fictional Lead", dict(country_code="IN", seniority="lead")),
        (6, "Fictional Gambling Analyst", dict(country_code="IN")),
        (7, "Fictional Paid", dict(country_code="IN", salary_max=500000.0, salary_period="year", salary_currency="INR")),
        (8, "Fictional Stale", dict(country_code="IN")),
    ]  # fmt: skip
    conn = _db(tmp_path)
    for jid, title, cols in rows:
        _add(conn, jid, title=title, days_ago=60 if jid == 8 else 1, **cols)
    built = [r for r, *_ in S.iter_rows(conn, _index([r[0] for r in rows], set()))]
    for r in built:
        r["id"] = -int(r["id"])
    try:
        store.upsert(built)
        cases = [
            Preferences(),
            Preferences(countries=["IN"]),
            Preferences(countries=["DE"], remote_ok=True),
            Preferences(countries=["IN"], seniority=["mid"], job_types=["full_time"]),
            Preferences(
                countries=["IN"], salary_floor=1_000_000, salary_currency="INR", dealbreakers=["gambling"]
            ),
        ]
        meta = JobMeta.load(conn)
        for prefs in cases:
            where, params = Q.filter_sql(prefs)
            got = {
                -int(r[0])
                for r in pg.execute(f"SELECT id FROM cjobs WHERE id < 0 AND {where}", params).fetchall()
            }
            want = {int(i) for i in meta.ids[meta.mask(prefs)]}
            assert got == want, prefs
    finally:
        store.delete([r["id"] for r in built])
        pg.close()


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch):
    monkeypatch.setattr(Turso, "sleep", staticmethod(lambda _s: None))


def test_turso_retries_dropped_connections_and_5xx():
    srv, calls = _FakeTursoServer(), {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:  # what Turso did 20,000 jobs into the first full load
            raise httpx.RemoteProtocolError(
                "Server disconnected without sending a response.", request=request
            )
        if calls["n"] == 2:
            return httpx.Response(503)
        return srv.handler(request)

    t = Turso("libsql://fictional-db.turso.io", "tok-fictional", transport=httpx.MockTransport(flaky))
    t.execute("INSERT OR REPLACE INTO jdesc (job_id, description_z) VALUES (?, ?)", 7, b"x")
    assert calls["n"] == 3 and 7 in srv.tables["jdesc"]


def test_turso_gives_up_after_its_retries():
    srv = _FakeTursoServer()
    srv.fail = True
    with pytest.raises(TursoError):
        srv.client().execute("SELECT 1")
    assert len(srv.requests) == RETRIES


def test_sync_stops_at_its_deadline_and_the_next_run_resumes(tmp_path):
    conn = _db(tmp_path)
    for i in (1, 2, 3):
        _add(conn, i, title=f"Fictional Role {i}")
    idx, store, srv = _index([1, 2, 3], set()), _FakeStore(), _FakeTursoServer()
    rep = S.sync(conn, idx, store, srv.client(), threads=1, deadline=time.monotonic() - 1)
    assert rep.stopped and rep.upserted == 0 and "last_sync" not in store.meta
    rep = S.sync(conn, idx, store, srv.client(), threads=1)
    assert not rep.stopped and rep.upserted == 3 and sorted(store.rows) == [1, 2, 3]
