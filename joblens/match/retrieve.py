"""Stage 1: hard filters + BM25 (FTS5) + dense retrieval, fused with reciprocal rank fusion (P4, DR-005).

Hard filters (a job must pass all of them; `violations()` is the row-wise reference and `filter_mask()` the
vectorised version used at query time; tests check they agree):

- visible: open and fresh within 45 days (the visible_jobs rule), or `max_age_days` when smaller;
- owner: public jobs, or private jobs of this user;
- geography: allowed countries = prefs.countries + prefs.work_authorization. When that list is non-empty a job
  passes if its country is allowed, or if prefs.remote_ok and it is remote with no country of its own and no
  region restriction that excludes every allowed country ("Remote - Europe" fails for a US-only user). Remote jobs
  that carry a country (e.g. remote, US) count as restricted to that country. remote_ok only widens the country
  filter; with no countries at all there is no geographic filter;
- job type: prefs.job_types, with unknown types passing;
- seniority: the preferred bands plus the adjacent band on each side; unknown passes;
- salary floor: only when the job states a salary in the same currency with a known period (annualised top of the
  range must reach the floor); otherwise the job passes;
- internships: a job with seniority "intern" or employment_type "internship" is excluded unless the user asked for
  the intern level or the internship job type (the seniority band below would otherwise let an intern job through
  for a junior user; evals/match/constraints.py counts that as a violation);
- dealbreakers: case-insensitive substrings of the title or company name exclude the job (snapshot mask), and the
  row-wise re-check also excludes a whole-word hit in the description (what the eval's constraint check uses).

Retrieval channels, fused with reciprocal rank fusion: BM25 (FTS5) top 300 (when the strict query finds fewer, a
relaxed query, any two of the target titles' words in the job title, fills the list after the strict hits; see
fts_relaxed_query), dense top 300 (ranked by dense_rank_scores: title cosine plus the description's
cosine relative to the typical close-title job, so jobs with and without a body vector compare fairly), a local dense
channel: the top 100 by dense similarity among the allowed jobs in the user's own cities (the snapshot keeps a
normalized city per job), so a nearby job with a differently worded title is not crowded out by the whole country,
and a local body channel: the top 50 local jobs by description similarity alone (jobs with a body vector), which
finds a nearby job whose description fits the resume although its title shares no words with the resume's.

The filterable columns of all visible jobs are kept in an in-process snapshot (JobMeta, 8-10 s to load for ~700k
visible jobs, so the API loads it at startup in the background (match.warmup); refreshed in the background every
few minutes) so filtering is a numpy mask instead of a scan of the jobs table, whose rows
overflow pages because of descriptions. Final candidates are re-read from SQL and re-checked with violations(), so
a stale snapshot can never surface a closed or non-matching job.

Latency (scorecard S5): the channels run concurrently without changing what they return. Dense retrieval runs in a
worker thread while BM25 runs in the request thread (DENSE_PARALLEL), and the relaxed BM25 query runs on its own
read-only connection alongside the strict one, interrupted when the strict query fills the list by itself
(BM25_RELAX_PARALLEL). SQLite and numpy release the GIL for their heavy parts.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import numpy as np

from joblens.ingest.freshness import VISIBLE_DAYS, visible_where
from joblens.match.score import (
    PERIOD_TO_YEAR,
    norm_city,
    norm_region,
    parse_ts,
    title_words,
    user_places,
)
from joblens.match.vectors import VectorIndex
from joblens.profile.models import SENIORITIES, Preferences, Profile

META_TTL_S = 300.0
RRF_K = 60
BM25_K = 300
DENSE_K = 300
LOCAL_K = 100
# Body (description-only) channels: global and in the user's own cities; 0 disables a channel. The global one is
# off: on the DEV half of the known-item eval it added more look-alike competitors than targets.
BODY_K = 0
LOCAL_BODY_K = 50
BM25_WEIGHTS = (8.0, 0.5, 0.0, 1.0)  # title, company_name, location_raw, description_text

_EU = [
    "AT",
    "BE",
    "BG",
    "HR",
    "CY",
    "CZ",
    "DK",
    "EE",
    "FI",
    "FR",
    "DE",
    "GR",
    "HU",
    "IE",
    "IT",
    "LV",
    "LT",
    "LU",
    "MT",
    "NL",
    "PL",
    "PT",
    "RO",
    "SK",
    "SI",
    "ES",
    "SE",
]
_EUROPE = [*_EU, "GB", "CH", "NO", "IS", "UA", "RS", "BA", "AL", "MK", "ME", "MD", "LI"]
_LATAM = [
    "MX",
    "BR",
    "AR",
    "CL",
    "CO",
    "PE",
    "UY",
    "EC",
    "BO",
    "PY",
    "VE",
    "CR",
    "PA",
    "GT",
    "SV",
    "HN",
    "NI",
    "DO",
    "CU",
    "PR",
]
_APAC = ["IN", "SG", "AU", "NZ", "JP", "KR", "CN", "HK", "TW", "MY", "ID", "PH", "TH", "VN", "PK", "BD", "LK"]
REGIONS: dict[str, set[str]] = {
    "europe": set(_EUROPE),
    "european union": set(_EU),
    "eu": set(_EU),
    "emea": {*_EUROPE, "AE", "SA", "IL", "EG", "ZA", "NG", "KE", "MA", "QA", "TR"},
    "latam": set(_LATAM),
    "latin america": set(_LATAM),
    "south america": set(_LATAM) - {"MX"},
    "apac": set(_APAC),
    "asia": set(_APAC) - {"AU", "NZ"},
    "north america": {"US", "CA", "MX"},
    "americas": {"US", "CA", *_LATAM},
    "usa": {"US"},
    "united states": {"US"},
    "us": {"US"},
    "uk": {"GB"},
    "united kingdom": {"GB"},
    "canada": {"CA"},
    "india": {"IN"},
    "germany": {"DE"},
}
_REGION_RX = re.compile(
    r"(?<![a-z])(" + "|".join(sorted(map(re.escape, REGIONS), key=len, reverse=True)) + r")(?![a-z])"
)


def remote_regions(location_raw: str | None) -> set[str] | None:
    """Countries a country-less remote job is restricted to, from region words in its location (None = anywhere)."""
    if not location_raw:
        return None
    hits = _REGION_RX.findall(location_raw.lower())
    if not hits:
        return None
    out: set[str] = set()
    for h in hits:
        out |= REGIONS[h]
    return out


# ---------------------------------------------------------------------------------------------------------------
# Hard filters
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class FeedOptions:
    """Extra per-request filters from the feed API (all optional)."""

    max_age_days: int | None = None
    remote_only: bool = False
    seniority: list[str] | None = None  # overrides prefs.seniority
    source: str | None = None


def allowed_countries(prefs: Preferences) -> set[str]:
    return {c.upper() for c in (*prefs.countries, *prefs.work_authorization)}


def allowed_seniority(targets: Iterable[str]) -> set[str] | None:
    bands = [SENIORITIES.index(s) for s in targets if s in SENIORITIES]
    if not bands:
        return None
    out = set()
    for b in bands:
        for d in (-1, 0, 1):
            if 0 <= b + d < len(SENIORITIES):
                out.add(SENIORITIES[b + d])
    return out


def annual_top(job: Mapping[str, Any]) -> float | None:
    vals = [v for v in (job.get("salary_min"), job.get("salary_max")) if v is not None]
    if not vals or max(vals) <= 0:
        return None
    mult = PERIOD_TO_YEAR.get((job.get("salary_period") or "").lower())
    return None if mult is None else float(max(vals)) * mult


def _dealbreaker_rx(prefs: Preferences) -> re.Pattern | None:
    words = [d.lower().strip() for d in prefs.dealbreakers if d.strip()]
    return re.compile("|".join(re.escape(w) for w in words)) if words else None


def _dealbreaker_word_rx(prefs: Preferences) -> re.Pattern | None:
    words = [d.strip() for d in prefs.dealbreakers if d.strip()]
    if not words:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.IGNORECASE)


def wants_internships(prefs: Preferences, options: FeedOptions | None = None) -> bool:
    sen = options.seniority if options is not None and options.seniority is not None else prefs.seniority
    return "intern" in sen or "internship" in prefs.job_types


def violations(
    job: Mapping[str, Any],
    prefs: Preferences,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
    options: FeedOptions | None = None,
) -> list[str]:
    """Row-wise reference implementation of every hard filter. Returns the names of the violated ones."""
    now = now or datetime.now(UTC)
    opts = options or FeedOptions()
    out: list[str] = []
    if job.get("closed_at"):
        out.append("closed")
    days = min(VISIBLE_DAYS, opts.max_age_days or VISIBLE_DAYS)
    fresh = parse_ts(job.get("posted_at") or job.get("first_seen_at"))
    if fresh is None or fresh < now - timedelta(days=days):
        out.append("stale")
    owner = job.get("owner_user_id")
    if owner is not None and owner != user_id:
        out.append("owner")
    cc = (job.get("country_code") or "").upper()
    remote = job.get("workplace") == "remote"
    allowed = allowed_countries(prefs)
    if allowed and cc not in allowed:
        ok = False
        if prefs.remote_ok and remote and not cc:
            reg = remote_regions(job.get("location_raw"))
            ok = reg is None or bool(reg & allowed)
        if not ok:
            out.append("country")
    if opts.remote_only and not remote:
        out.append("remote")
    et = job.get("employment_type") or "unknown"
    if prefs.job_types and et != "unknown" and et not in prefs.job_types:
        out.append("job_type")
    sen = allowed_seniority(opts.seniority if opts.seniority is not None else prefs.seniority)
    js = job.get("seniority") or "unknown"
    if sen is not None and js != "unknown" and js not in sen:
        out.append("seniority")
    if not wants_internships(prefs, opts) and (js == "intern" or et == "internship"):
        out.append("internship")
    if prefs.salary_floor and prefs.salary_currency:
        top = annual_top(job)
        same = (job.get("salary_currency") or "").upper() == prefs.salary_currency.upper()
        if top is not None and same and top < prefs.salary_floor:
            out.append("salary")
    rx = _dealbreaker_rx(prefs)
    if rx is not None and (
        rx.search((job.get("title") or "").lower()) or rx.search((job.get("company_name") or "").lower())
    ):
        out.append("dealbreaker")
    elif job.get("description_text"):
        wrx = _dealbreaker_word_rx(prefs)
        if wrx is not None and wrx.search(job["description_text"]):
            out.append("dealbreaker")
    return out


# ---------------------------------------------------------------------------------------------------------------
# Snapshot of filterable columns
# ---------------------------------------------------------------------------------------------------------------

META_COLS = (
    "id, country_code, workplace, employment_type, seniority, COALESCE(posted_at, first_seen_at) AS fresh_at,"
    " owner_user_id, salary_min, salary_max, salary_currency, salary_period, title, company_name, location_raw,"
    " city, region"
)


META_CHUNK = 50_000
_META_ARRAYS = (
    "ids", "country", "workplace", "emp", "seniority", "fresh", "owner", "sal_top", "sal_cur", "city", "region",
)  # fmt: skip


@dataclass
class JobMeta:
    ids: np.ndarray  # int64, sorted
    country: np.ndarray  # '<U2' ('' = unknown)
    workplace: np.ndarray
    emp: np.ndarray
    seniority: np.ndarray
    fresh: np.ndarray  # float64 epoch seconds
    owner: np.ndarray  # int64, -1 = public
    sal_top: np.ndarray  # float64 annualised top of range, NaN = unknown
    sal_cur: np.ndarray
    text: list[str]  # lowercase "title \x00 company" for dealbreakers
    region_idx: dict[
        int, set[str]
    ]  # row -> countries, for country-less remote jobs with a region restriction
    city: np.ndarray | None = None  # normalized city (score.norm_city), '' = unknown
    region: np.ndarray | None = None  # normalized state/province (score.norm_region), '' = unknown
    loaded_at: float = 0.0
    load_secs: float = 0.0
    _src_cache: dict[str, tuple[float, np.ndarray]] = field(default_factory=dict)

    @property
    def n(self) -> int:
        return int(self.ids.size)

    @classmethod
    def load(cls, conn: sqlite3.Connection, chunk: int = META_CHUNK) -> JobMeta:
        """Streamed in `chunk`-row batches: a fetchall of ~900k 16-column rows plus the per-column lists cost ~1 GB
        on top of the live snapshot, which pushed the API past its cgroup MemoryHigh on every refresh and froze the
        whole process for minutes (QA-05)."""
        t0 = time.perf_counter()
        w, p = visible_where()
        cur = conn.execute(f"SELECT {META_COLS} FROM jobs WHERE {w} ORDER BY id", p)
        parts: dict[str, list[np.ndarray]] = {k: [] for k in _META_ARRAYS}
        text: list[str] = []
        region_idx: dict[int, set[str]] = {}
        # norm_city / norm_region / remote_regions are pure and their inputs repeat a lot (~700k rows, a few tens of
        # thousands of distinct places): memoized per load, which cuts the load by a few seconds (scorecard S5:
        # the snapshot is the largest part of the first feed after a restart, and the 5-minute refresh holds the
        # GIL while it runs).
        city_memo: dict[str | None, str] = {}
        region_memo: dict[tuple[str | None, str | None], str] = {}
        remote_memo: dict[str | None, set[str] | None] = {}

        def city_of(raw: str | None) -> str:
            v = city_memo.get(raw)
            if v is None:
                v = city_memo[raw] = norm_city(raw)[:40]
            return v

        def region_of(raw: str | None, cc: str | None) -> str:
            v = region_memo.get((raw, cc))
            if v is None:
                v = region_memo[(raw, cc)] = norm_region(raw, cc)[:40]
            return v

        def regions_of(loc: str | None) -> set[str] | None:
            if loc not in remote_memo:
                remote_memo[loc] = remote_regions(loc)
            return remote_memo[loc]

        def sal_top(r: tuple) -> float:
            if r[7] is None and r[8] is None:
                return np.nan
            return annual_top({"salary_min": r[7], "salary_max": r[8], "salary_period": r[10]}) or np.nan

        base = 0
        while True:
            rows = cur.fetchmany(chunk)
            if not rows and base:
                break
            n = len(rows)
            parts["ids"].append(np.fromiter((r[0] for r in rows), dtype=np.int64, count=n))
            parts["country"].append(np.array([(r[1] or "").upper() for r in rows], dtype="<U2"))
            parts["workplace"].append(np.array([r[2] or "unknown" for r in rows], dtype="<U8"))
            parts["emp"].append(np.array([r[3] or "unknown" for r in rows], dtype="<U12"))
            parts["seniority"].append(np.array([r[4] or "unknown" for r in rows], dtype="<U10"))
            parts["fresh"].append(np.array([_epoch(r[5]) for r in rows], dtype=np.float64))
            parts["owner"].append(np.array([-1 if r[6] is None else int(r[6]) for r in rows], dtype=np.int64))
            parts["sal_top"].append(np.array([sal_top(r) for r in rows], dtype=np.float64))
            parts["sal_cur"].append(np.array([(r[9] or "").upper()[:3] for r in rows], dtype="<U3"))
            text.extend(f"{(r[11] or '').lower()}\x00{(r[12] or '').lower()}" for r in rows)
            for i, r in enumerate(rows):
                if r[2] == "remote" and not r[1]:
                    reg = regions_of(r[13])
                    if reg is not None:
                        region_idx[base + i] = reg
            parts["city"].append(np.array([city_of(r[14]) for r in rows], dtype="<U40"))
            parts["region"].append(np.array([region_of(r[15], r[1]) for r in rows], dtype="<U40"))
            if not rows:
                break
            base += n
            del rows
        cols = {k: (np.concatenate(v) if len(v) > 1 else v[0]) for k, v in parts.items()}
        parts.clear()
        ids, country, workplace, emp = cols["ids"], cols["country"], cols["workplace"], cols["emp"]
        seniority, fresh, owner, sal_top = cols["seniority"], cols["fresh"], cols["owner"], cols["sal_top"]
        sal_cur, city, region = cols["sal_cur"], cols["city"], cols["region"]
        return cls(
            ids, country, workplace, emp, seniority, fresh, owner, sal_top, sal_cur, text, region_idx,
            city=city, region=region, loaded_at=time.monotonic(), load_secs=time.perf_counter() - t0,
        )  # fmt: skip

    def local_mask(self, cities: Iterable[str]) -> np.ndarray | None:
        """Jobs whose normalized city is one of `cities` (None when there are no cities or no city column)."""
        cs = sorted({c for c in cities if c})
        if not cs or self.city is None:
            return None
        return np.isin(self.city, cs) & (self.workplace != "remote")

    def source_ids(self, conn: sqlite3.Connection, source: str, ttl: float = META_TTL_S) -> np.ndarray:
        hit = self._src_cache.get(source)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        rows = conn.execute(
            "SELECT DISTINCT job_id FROM job_sources WHERE source_id = ? AND gone_at IS NULL", (source,)
        ).fetchall()
        arr = np.unique(np.array([r[0] for r in rows], dtype=np.int64))
        self._src_cache[source] = (time.monotonic(), arr)
        return arr

    def mask(
        self,
        prefs: Preferences,
        *,
        user_id: int | None = None,
        now: datetime | None = None,
        options: FeedOptions | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> np.ndarray:
        """Boolean mask over `ids` of the jobs passing every hard filter (vectorised `violations`)."""
        now = now or datetime.now(UTC)
        opts = options or FeedOptions()
        days = min(VISIBLE_DAYS, opts.max_age_days or VISIBLE_DAYS)
        m = self.fresh >= (now - timedelta(days=days)).timestamp()
        m &= (self.owner == -1) | (self.owner == (-2 if user_id is None else user_id))
        remote = self.workplace == "remote"
        allowed = allowed_countries(prefs)
        if allowed:
            geo = np.isin(self.country, sorted(allowed))
            if prefs.remote_ok:
                any_remote = remote & (self.country == "")
                for i, reg in self.region_idx.items():
                    if any_remote[i] and not (reg & allowed):
                        any_remote[i] = False
                geo |= any_remote
            m &= geo
        if opts.remote_only:
            m &= remote
        if prefs.job_types:
            m &= (self.emp == "unknown") | np.isin(self.emp, list(prefs.job_types))
        sen = allowed_seniority(opts.seniority if opts.seniority is not None else prefs.seniority)
        if sen is not None:
            m &= (self.seniority == "unknown") | np.isin(self.seniority, sorted(sen))
        if not wants_internships(prefs, opts):
            m &= (self.seniority != "intern") & (self.emp != "internship")
        if prefs.salary_floor and prefs.salary_currency:
            comparable = (self.sal_cur == prefs.salary_currency.upper()) & ~np.isnan(self.sal_top)
            with np.errstate(invalid="ignore"):
                m &= ~comparable | (self.sal_top >= prefs.salary_floor)
        rx = _dealbreaker_rx(prefs)
        if rx is not None:
            idx = np.flatnonzero(m)
            bad = [i for i in idx.tolist() if rx.search(self.text[i])]
            m[bad] = False
        if opts.source and conn is not None:
            m &= np.isin(self.ids, self.source_ids(conn, opts.source))
        return m

    def contains(self, ids: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """For each id: is it in the snapshot and allowed by `mask`?"""
        ids = np.asarray(ids, dtype=np.int64)
        if not self.ids.size or not ids.size:
            return np.zeros(ids.size, dtype=bool)
        pos = np.minimum(np.searchsorted(self.ids, ids), self.ids.size - 1)
        return (self.ids[pos] == ids) & mask[pos]


def _epoch(s: str | None) -> float:
    dt = parse_ts(s)
    return dt.timestamp() if dt else 0.0


def db_file(conn: sqlite3.Connection) -> str:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or ""
    return ""


_META: dict[str, JobMeta] = {}
_META_LOCK = threading.Lock()
_REFRESHING: set[str] = set()


def get_meta(conn: sqlite3.Connection, ttl: float = META_TTL_S) -> JobMeta:
    """Per-database snapshot. First load is synchronous; later refreshes run in a background thread on their own
    read-only connection while the stale snapshot keeps serving (final candidates are re-checked in SQL)."""
    path = db_file(conn)
    key = path or f"mem:{id(conn)}"
    cur = _META.get(key)
    if cur is None:
        with _META_LOCK:
            cur = _META.get(key)
            if cur is None:
                cur = JobMeta.load(conn)
                _META[key] = cur
        return cur
    if time.monotonic() - cur.loaded_at > ttl and key not in _REFRESHING:
        if not path:
            _META[key] = cur = JobMeta.load(conn)
            return cur
        _REFRESHING.add(key)

        def refresh() -> None:
            try:
                from joblens.db import connect_readonly

                rc = connect_readonly(path, busy_timeout_ms=30_000)
                try:
                    _META[key] = JobMeta.load(rc)
                finally:
                    rc.close()
            except Exception:  # keep serving the old snapshot
                pass
            finally:
                _REFRESHING.discard(key)

        threading.Thread(target=refresh, name="joblens-meta-refresh", daemon=True).start()
    return cur


def clear_meta_cache() -> None:
    _META.clear()


# ---------------------------------------------------------------------------------------------------------------
# BM25 (FTS5)
# ---------------------------------------------------------------------------------------------------------------

_FTS_TOKEN = re.compile(r"\w+", re.UNICODE)


def _fts_phrase(tokens: list[str]) -> str:
    return " ".join('"' + t.replace('"', '""') + '"' for t in tokens)


def fts_query(
    profile: Profile, prefs: Preferences, *, max_titles: int = 5, max_skills: int = 12
) -> str | None:
    """FTS5 query. Each target title becomes a NEAR group on the title column (seniority words dropped, so "Senior
    Backend Engineer" also finds "Backend Engineer II"; a trailing "Associate"/"Lead" is kept as the role noun, see
    score.title_words). Skills only count in jobs that mention a target title's
    words somewhere: `T1 OR T2 OR ((T1any OR T2any) AND (skill1 OR skill2 ...))`. That keeps common skills
    ("Excel") from matching most of the index, which made BM25 slow and noisy. Without titles the skills alone are
    OR'd. Every token is double-quoted, so FTS5 operators or punctuation in user text can't break the syntax."""
    title_clauses: list[str] = []
    any_clauses: list[str] = []
    titles = list(prefs.target_titles) or list(profile.titles[:3])
    seen: set[str] = set()
    for t in titles[:max_titles]:
        toks = [x for w in title_words(t) for x in _FTS_TOKEN.findall(w) if len(x) > 1][:6]
        if not toks:
            continue
        key = " ".join(toks)
        if key in seen:
            continue
        seen.add(key)
        if len(toks) == 1:
            title_clauses.append(f"title : {_fts_phrase(toks)}")
            any_clauses.append(_fts_phrase(toks))
        else:
            near = f"NEAR({_fts_phrase(toks)}, {max(3, len(toks) + 1)})"
            title_clauses.append(f"title : {near}")
            any_clauses.append(near)
    skills: list[str] = []
    for s in profile.skills[:max_skills]:
        toks = _FTS_TOKEN.findall(s.lower())
        if not toks or (len(toks) == 1 and len(toks[0]) < 2):
            continue
        phrase = '"' + " ".join(toks).replace('"', '""') + '"'
        if phrase not in skills:
            skills.append(phrase)
    if not title_clauses:
        return " OR ".join(skills) if skills else None
    if not skills:
        return " OR ".join(title_clauses)
    return " OR ".join(title_clauses) + f" OR (({' OR '.join(any_clauses)}) AND ({' OR '.join(skills)}))"


# Relaxed BM25 fill: when the strict query (fts_query) finds fewer than k allowed jobs, a second query asks for
# any two of the target titles' words in a job title, and its hits fill the BM25 list after the strict
# ones. The strict NEAR groups need every word of one title, so a reworded title ("Mathematics Teacher" for
# "Secondary Mathematics Teacher", "Client Account Manager" for "Account Director" + "Client Partner") is missed.
BM25_RELAX = True
RELAX_MAX_WORDS = 8


def fts_relaxed_query(profile: Profile, prefs: Preferences, *, max_titles: int = 5) -> str | None:
    """`title : ("a" AND "b") OR ...` over every pair of the target titles' words (title_words, seniority words
    dropped; at most RELAX_MAX_WORDS distinct words, first titles first). None with fewer than two words."""
    titles = list(prefs.target_titles) or list(profile.titles[:3])
    words: list[str] = []
    for t in titles[:max_titles]:
        for w in title_words(t):
            for x in _FTS_TOKEN.findall(w):
                if len(x) > 1 and x not in words:
                    words.append(x)
    words = words[:RELAX_MAX_WORDS]
    if len(words) < 2:
        return None
    return " OR ".join(
        f"title : ({_fts_phrase([a])} AND {_fts_phrase([b])})"
        for i, a in enumerate(words)
        for b in words[i + 1 :]
    )


def bm25_search(
    conn: sqlite3.Connection,
    query: str | None,
    meta: JobMeta,
    mask: np.ndarray,
    k: int = BM25_K,
    *,
    exclude: set[int] | None = None,
    need_new: int | None = None,
) -> list[int]:
    """Top-k job ids by BM25 among jobs allowed by `mask` (over-fetch, filter, widen once if too few survive).

    With `exclude` and `need_new` (the relaxed fill) the widening pass is skipped once the first `k` allowed hits
    already hold `need_new` ids outside `exclude`: the caller keeps only those, and the wider pass returns the same
    prefix in the same order, so its answer would be the same."""
    try:
        return _bm25_search(conn, query, meta, mask, k, exclude=exclude, need_new=need_new)
    except sqlite3.OperationalError:
        return []


def _bm25_search(
    conn: sqlite3.Connection,
    query: str | None,
    meta: JobMeta,
    mask: np.ndarray,
    k: int,
    *,
    exclude: set[int] | None = None,
    need_new: int | None = None,
) -> list[int]:
    """bm25_search without the error guard (sqlite3.OperationalError propagates, e.g. on interrupt())."""
    if not query:
        return []
    w = ", ".join(str(x) for x in BM25_WEIGHTS)
    sql = f"SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? ORDER BY bm25(jobs_fts, {w}) LIMIT ?"
    frac = max(float(mask.mean()) if mask.size else 1.0, 1e-4)
    first = int(min(100_000, max(3000, 2 * k / frac)))  # expect ~k allowed hits after filtering
    out: list[int] = []
    for limit in dict.fromkeys((first, 100_000)):
        rows = conn.execute(sql, (query, limit)).fetchall()
        ids = np.array([r[0] for r in rows], dtype=np.int64)
        ok = meta.contains(ids, mask)
        out = ids[ok][:k].tolist()
        if len(out) >= k or len(rows) < limit:
            break
        if need_new is not None and sum(1 for j in out if j not in (exclude or ())) >= need_new:
            break
    return out


# The relaxed query runs speculatively, on its own read-only connection in a worker thread, at the same time as
# the strict one (SQLite releases the GIL while it steps). When the strict query fills BM25_K by itself, the
# relaxed one is interrupted; otherwise its hits are used exactly as if it had run after the strict query.
BM25_RELAX_PARALLEL = True


class _RelaxedSearch:
    """The relaxed BM25 query running in a daemon thread on its own read-only connection to `path`."""

    def __init__(self, path: str, query: str, meta: JobMeta, mask: np.ndarray, k: int):
        self.result: list[int] | None = None  # None = failed or cancelled: the caller runs it itself
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._cancelled = False
        self._done = threading.Event()
        self._args = (path, query, meta, mask, k)
        threading.Thread(target=self._run, name="joblens-bm25-relaxed", daemon=True).start()

    def _run(self) -> None:
        path, query, meta, mask, k = self._args
        try:
            from joblens.db import connect_readonly, use_libsql

            if use_libsql(path):
                conn = connect_readonly(path)
            else:
                uri = f"file:{quote(path)}?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=30, check_same_thread=False)
            with self._lock:
                self._conn = conn
                cancelled = self._cancelled
            try:
                if not cancelled:
                    self.result = _bm25_search(conn, query, meta, mask, k)
            finally:
                with self._lock:
                    self._conn = None
                conn.close()
        except Exception:  # interrupted, cancelled or failed: result stays None
            self.result = None
        finally:
            self._done.set()

    def cancel(self) -> None:
        """Stop the query (sqlite3 interrupt); the thread exits on its own."""
        with self._lock:
            self._cancelled = True
            if self._conn is not None:
                self._conn.interrupt()

    def wait(self, timeout: float | None = None) -> list[int] | None:
        self._done.wait(timeout)
        return self.result


def bm25_ids(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    meta: JobMeta,
    mask: np.ndarray,
    k: int = BM25_K,
    timing: dict[str, float] | None = None,
) -> list[int]:
    """The BM25 channel: the strict query's top k, filled up to k by the relaxed query's hits when it is short
    (BM25_RELAX). The relaxed query runs in parallel with the strict one when the database is a file
    (BM25_RELAX_PARALLEL); either way the list is the same."""
    timing = timing if timing is not None else {}
    strict_q = fts_query(profile, prefs)
    relaxed_q = fts_relaxed_query(profile, prefs) if BM25_RELAX else None
    # own connection only for a file database outside a transaction (it must see what `conn` sees)
    path = db_file(conn) if relaxed_q and BM25_RELAX_PARALLEL and not conn.in_transaction else ""
    spec = _RelaxedSearch(path, relaxed_q, meta, mask, k) if path and relaxed_q else None
    t = time.perf_counter()
    try:
        bm = bm25_search(conn, strict_q, meta, mask, k=k)
    except BaseException:
        if spec is not None:
            spec.cancel()
        raise
    timing["bm25_strict_ms"] = _ms(t)
    if len(bm) >= k or not relaxed_q:
        if spec is not None:
            spec.cancel()
        return bm
    t = time.perf_counter()
    seen = set(bm)
    need = k - len(bm)
    extra = spec.wait() if spec is not None else None
    if extra is None:  # sequential (in-memory database, flag off) or the speculative run failed
        extra = bm25_search(conn, relaxed_q, meta, mask, k=k, exclude=seen, need_new=need)
    timing["bm25_relaxed_wait_ms"] = _ms(t)
    return bm + [j for j in extra if j not in seen][:need]


# ---------------------------------------------------------------------------------------------------------------
# Dense
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class DenseResult:
    ids: list[int]
    title_sim: dict[int, float]
    body_sim: dict[int, float]
    dense: dict[int, float]
    local_ids: list[int] = field(default_factory=list)
    body_ids: list[int] = field(default_factory=list)
    local_body_ids: list[int] = field(default_factory=list)


def _top(scores: np.ndarray, cand: np.ndarray, k: int) -> np.ndarray:
    if k <= 0 or not cand.size:
        return np.zeros(0, dtype=np.int64)
    part = cand[np.argpartition(-scores[cand], k - 1)[:k]] if cand.size > k else cand
    return part[np.argsort(-scores[part], kind="stable")]


# Dense ranking score: "title" (title cosine alone), "fused" (VectorIndex.dense: 0.7*title + 0.3*body, title alone
# without a body vector) or "centered" (title + BODY_TILT * (body - the mean body cosine of the top `k` allowed jobs
# by title that have a body vector), title alone without one).
DENSE_MODE = "centered"
BODY_TILT = 0.3 / 0.7  # the body's share of 0.7*title + 0.3*body, relative to the title


def dense_rank_scores(
    tsim: np.ndarray, bsim: np.ndarray, fused: np.ndarray, allowed: np.ndarray, k: int = DENSE_K
) -> np.ndarray:
    """The score the dense channels rank by. The body cosine of a resume against a description runs lower than
    a title cosine (about 0.70-0.80 vs 0.85-1.0 for close titles with bge-small), so the fused score pushes every
    job WITH a body vector below the title-only jobs: with many exact-title jobs that have no body vector yet,
    the top `k` held no job with a description vector at all. "centered" keeps the order among jobs with a body
    vector (title + body/0.7*0.3 is the same order as the fused score) and among jobs without one, but compares
    the two groups fairly: a description that fits better than the typical close-title job's lifts the job, a
    worse one lowers it, a missing one is neutral."""
    if DENSE_MODE == "fused":
        return fused
    if DENSE_MODE == "title":
        return tsim
    has = ~np.isnan(bsim)
    ref_rows = _top(tsim, np.flatnonzero(allowed & has), k)
    if not ref_rows.size:
        return tsim
    ref = float(bsim[ref_rows].mean())
    return np.where(has, tsim + BODY_TILT * (np.nan_to_num(bsim, nan=ref) - ref), tsim).astype(np.float32)


def dense_search(
    index: VectorIndex,
    title_q: np.ndarray,
    body_q: np.ndarray | None,
    meta: JobMeta,
    mask: np.ndarray,
    k: int = DENSE_K,
    extra_ids: Iterable[int] = (),
    local: np.ndarray | None = None,
    local_k: int = LOCAL_K,
    body_k: int = BODY_K,
    local_body_k: int = LOCAL_BODY_K,
) -> DenseResult:
    """Top-k allowed jobs by dense_rank_scores (title similarity, with the description similarity as a centered
    tilt). The allowed mask is applied BEFORE the top-k, so
    restrictive filters never empty the result. With `local` (a mask of the user's cities) it also returns the
    top `local_k` allowed local jobs. The body channels return the top `body_k` allowed jobs (and the top
    `local_body_k` local ones) by description similarity alone, among the jobs that have a body vector: they
    find a job whose description fits the resume although its title is worded differently ("Business Recruiter"
    for a "Talent Acquisition Specialist"). Also returns the similarities of `extra_ids` (BM25 candidates);
    `extra_ids` is consumed last, so retrieve() passes a lazy iterable that waits for the BM25 hits."""
    if not index.n_jobs:
        return DenseResult([], {}, {}, {})
    tsim, bsim, fused = index.dense(title_q, body_q)
    allowed = meta.contains(index.job_ids, mask)
    fused = dense_rank_scores(tsim, bsim, fused, allowed, k)
    top = _top(fused, np.flatnonzero(allowed), k)
    lallowed = meta.contains(index.job_ids, mask & local) if local is not None else None
    ltop = _top(fused, np.flatnonzero(lallowed), local_k) if lallowed is not None else np.zeros(0, np.int64)
    btop = lbtop = np.zeros(0, dtype=np.int64)
    if body_q is not None and (body_k > 0 or local_body_k > 0):
        has_body = ~np.isnan(bsim)
        bscore = np.nan_to_num(bsim, nan=-1.0)
        btop = _top(bscore, np.flatnonzero(allowed & has_body), body_k)
        if lallowed is not None:
            lbtop = _top(bscore, np.flatnonzero(lallowed & has_body), local_body_k)
    pos_extra = index.positions(np.fromiter(extra_ids, dtype=np.int64))
    rows = np.unique(np.concatenate([top, ltop, btop, lbtop, pos_extra[pos_extra >= 0]]))
    jid = index.job_ids
    return DenseResult(
        ids=[int(jid[i]) for i in top],
        title_sim={int(jid[i]): float(tsim[i]) for i in rows},
        body_sim={int(jid[i]): float(bsim[i]) for i in rows if not np.isnan(bsim[i])},
        dense={int(jid[i]): float(fused[i]) for i in rows},
        local_ids=[int(jid[i]) for i in ltop],
        body_ids=[int(jid[i]) for i in btop],
        local_body_ids=[int(jid[i]) for i in lbtop],
    )


# ---------------------------------------------------------------------------------------------------------------
# Fusion
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class Candidate:
    job_id: int
    bm25_rank: int | None
    dense_rank: int | None
    rrf: float
    title_sim: float | None = None
    body_sim: float | None = None
    dense: float | None = None
    local_rank: int | None = None
    body_rank: int | None = None

    def retrieval(self) -> dict[str, Any]:
        return {
            "bm25_rank": self.bm25_rank,
            "dense_rank": self.dense_rank,
            "local_rank": self.local_rank,
            "body_rank": self.body_rank,
            "rrf": round(self.rrf, 6),
            "dense": None if self.dense is None else round(self.dense, 4),
        }


def rrf_fuse(
    bm25_ids: list[int],
    dense_ids: list[int],
    k: int = RRF_K,
    local_ids: list[int] | None = None,
    body_ids: list[int] | None = None,
) -> list[Candidate]:
    """Reciprocal rank fusion: rrf = sum 1/(k + rank) over the lists a job appears in (ranks start at 1).
    `body_ids` is the body channel, best first (global and local body lists already merged)."""
    c: dict[int, Candidate] = {}
    for r, j in enumerate(bm25_ids, 1):
        c[j] = Candidate(j, r, None, 1.0 / (k + r))
    for r, j in enumerate(dense_ids, 1):
        if j in c:
            c[j].dense_rank = r
            c[j].rrf += 1.0 / (k + r)
        else:
            c[j] = Candidate(j, None, r, 1.0 / (k + r))
    for r, j in enumerate(local_ids or [], 1):
        if j not in c:
            c[j] = Candidate(j, None, None, 0.0)
        c[j].local_rank = r
        c[j].rrf += 1.0 / (k + r)
    for r, j in enumerate(body_ids or [], 1):
        if j not in c:
            c[j] = Candidate(j, None, None, 0.0)
        c[j].body_rank = r
        c[j].rrf += 1.0 / (k + r)
    return sorted(c.values(), key=lambda x: -x.rrf)


def merge_ranked(*lists: list[int]) -> list[int]:
    """Interleave ranked id lists (1st of each, then 2nd of each, ...) without duplicates."""
    out: dict[int, None] = {}
    for i in range(max((len(x) for x in lists), default=0)):
        for x in lists:
            if i < len(x):
                out.setdefault(x[i], None)
    return list(out)


# Dense retrieval runs in a worker thread while BM25 runs in the request thread (numpy and SQLite both release the
# GIL for their heavy parts); the stage costs max(BM25, dense) instead of the sum. Results are identical: the dense
# thread gets the BM25 ids (whose similarities it reports) through a lazy iterable it consumes last.
DENSE_PARALLEL = True


class _DenseJob:
    """dense_search(...) in a daemon thread; give_bm25() hands over the BM25 ids, result() joins."""

    def __init__(self, index, title_q, body_q, meta: JobMeta, mask: np.ndarray, kw: dict[str, Any]):
        self._bm: list[int] = []
        self._ready = threading.Event()
        self._done = threading.Event()
        self._res: DenseResult | None = None
        self._exc: BaseException | None = None
        self._wait_s = 0.0
        self.own_ms = 0.0
        args = (index, title_q, body_q, meta, mask, kw)
        threading.Thread(target=self._run, args=args, name="joblens-dense", daemon=True).start()

    def _bm25_ids(self) -> Iterable[int]:
        t = time.perf_counter()
        self._ready.wait()
        self._wait_s += time.perf_counter() - t
        yield from self._bm

    def _run(self, index, title_q, body_q, meta, mask, kw) -> None:
        t = time.perf_counter()
        try:
            # module-level lookup, so tests can monkeypatch dense_search
            self._res = dense_search(index, title_q, body_q, meta, mask, extra_ids=self._bm25_ids(), **kw)
        except BaseException as exc:  # re-raised in the request thread by result()
            self._exc = exc
        finally:
            self.own_ms = round((time.perf_counter() - t - self._wait_s) * 1000, 1)
            self._done.set()

    def give_bm25(self, ids: list[int]) -> None:
        self._bm = list(ids)
        self._ready.set()

    def result(self) -> DenseResult:
        self._done.wait()
        if self._exc is not None:
            raise self._exc
        assert self._res is not None
        return self._res


_RETRIEVALS = [0]  # retrieve() calls in this process (approximate; match.warmup reads it)


def retrieval_count() -> int:
    """How many retrievals this process has started (match.warmup skips its own ranking once a real feed has)."""
    return _RETRIEVALS[0]


def retrieve(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    *,
    index: VectorIndex,
    title_q: np.ndarray | None,
    body_q: np.ndarray | None,
    user_id: int | None = None,
    now: datetime | None = None,
    options: FeedOptions | None = None,
    timing: dict[str, float] | None = None,
) -> list[Candidate]:
    """Stage 1. Returns fused candidates (all hard filters applied via the snapshot)."""
    timing = timing if timing is not None else {}
    _RETRIEVALS[0] += 1
    t = time.perf_counter()
    meta = get_meta(conn)
    mask = meta.mask(prefs, user_id=user_id, now=now, options=options, conn=conn)
    timing["filter_ms"] = _ms(t)
    timing["allowed"] = int(mask.sum())
    t = time.perf_counter()
    local = meta.local_mask(user_places(profile, prefs)[0])
    dense_kw: dict[str, Any] = dict(
        k=DENSE_K, local=local, local_k=LOCAL_K, body_k=BODY_K, local_body_k=LOCAL_BODY_K
    )
    dense_job = (
        _DenseJob(index, title_q, body_q, meta, mask, dense_kw)
        if title_q is not None and DENSE_PARALLEL
        else None
    )
    bm: list[int] = []
    try:
        bm = bm25_ids(conn, profile, prefs, meta, mask, k=BM25_K, timing=timing)
    finally:
        if dense_job is not None:
            dense_job.give_bm25(bm)  # always release the dense thread (also when BM25 raised)
    timing["bm25_ms"] = _ms(t)
    t = time.perf_counter()
    if dense_job is not None:
        dr = dense_job.result()
        timing["dense_ms"] = dense_job.own_ms  # its own work; it ran while BM25 did
        timing["dense_wait_ms"] = _ms(t)
    elif title_q is not None:
        dr = dense_search(index, title_q, body_q, meta, mask, extra_ids=bm, **dense_kw)
        timing["dense_ms"] = _ms(t)
    else:
        dr = DenseResult([], {}, {}, {})
        timing["dense_ms"] = _ms(t)
    cands = rrf_fuse(
        bm, dr.ids, local_ids=dr.local_ids, body_ids=merge_ranked(dr.local_body_ids, dr.body_ids)
    )
    for c in cands:
        c.title_sim = dr.title_sim.get(c.job_id)
        c.body_sim = dr.body_sim.get(c.job_id)
        c.dense = dr.dense.get(c.job_id)
    return cands


def fetch_jobs(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict[str, Any]]:
    """Current rows for the candidates (open jobs only)."""
    if not ids:
        return {}
    sql = (
        "SELECT id, title, company_name, location_raw, city, region, country_code, workplace, employment_type,"
        " seniority, salary_min, salary_max, salary_currency, salary_period, description_text, apply_url,"
        " canonical_url, posted_at, first_seen_at, closed_at, applicant_count, owner_user_id FROM jobs"
        " WHERE id IN (SELECT value FROM json_each(?)) AND closed_at IS NULL"
    )
    cur = conn.execute(sql, (json.dumps(ids),))
    names = [d[0] for d in cur.description]
    return {int(r[0]): dict(zip(names, r, strict=True)) for r in cur.fetchall()}


def _ms(t: float) -> float:
    return round((time.perf_counter() - t) * 1000, 1)
