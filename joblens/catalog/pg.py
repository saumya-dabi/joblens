"""Catalog Postgres connection (Supabase catalog project) and the `cjobs` store.

CATALOG_DB_URL is the pooler URL exactly as the dashboard shows it, with the literal `[YOUR-PASSWORD]`;
CATALOG_DB_PASSWORD fills it in. Neither is logged.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:
    import psycopg

SCHEMA = Path(__file__).with_name("schema.sql")
PLACEHOLDER = "[YOUR-PASSWORD]"

# Column order for writes: raw (as in SQLite jobs) then derived.
RAW_COLS = (
    "id", "title", "company_name", "location_raw", "city", "region", "country_code", "workplace",
    "employment_type", "seniority", "salary_min", "salary_max", "salary_currency", "salary_period", "apply_url",
    "canonical_url", "posted_at", "first_seen_at", "applicant_count",
)  # fmt: skip
DERIVED_COLS = (
    "fresh_at", "sal_top", "sal_cur", "remote_regions", "city_norm", "sources", "title_bits",
    "content_hash",
)  # fmt: skip
WRITE_COLS = RAW_COLS + DERIVED_COLS


def dsn_from_env(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    url = (env.get("CATALOG_DB_URL") or "").strip()
    pw = (env.get("CATALOG_DB_PASSWORD") or "").strip()
    if not url or not pw or PLACEHOLDER not in url:
        return None
    return url.replace(PLACEHOLDER, quote(pw, safe=""))


def connect(dsn: str | None = None) -> psycopg.Connection:
    import psycopg  # lazily: only the catalog paths need it

    dsn = dsn or dsn_from_env()
    if not dsn:
        raise RuntimeError("CATALOG_DB_URL / CATALOG_DB_PASSWORD not set")
    # prepare_threshold=None: Supabase's pooler (PgBouncer, transaction mode) cannot hold prepared statements
    return psycopg.connect(dsn, prepare_threshold=None, connect_timeout=15, autocommit=True)


class PgStore:
    """The writes sync needs, behind a small interface (tests use a fake)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def migrate(self) -> None:
        self.conn.execute(SCHEMA.read_text())

    def hashes(self) -> dict[int, str]:
        return {int(i): h for i, h in self.conn.execute("SELECT id, content_hash FROM cjobs")}

    def upsert(self, rows: Sequence[Mapping[str, Any]], batch: int = 1000) -> int:
        from psycopg.types.json import Jsonb

        cols = ", ".join(WRITE_COLS)
        marks = ", ".join("%s::bit(384)" if c == "title_bits" else "%s" for c in WRITE_COLS)
        sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in WRITE_COLS if c != "id")
        sql = f"INSERT INTO cjobs ({cols}) VALUES ({marks}) ON CONFLICT (id) DO UPDATE SET {sets}, synced_at = now()"
        n = 0
        for i in range(0, len(rows), batch):
            chunk = rows[i : i + batch]
            params = [tuple(Jsonb(r[c]) if c == "sources" else r[c] for c in WRITE_COLS) for r in chunk]
            with self.conn.transaction(), self.conn.cursor() as cur:
                cur.executemany(sql, params)
            n += len(chunk)
        return n

    def delete(self, ids: Iterable[int], batch: int = 5000) -> int:
        ids = list(ids)
        for i in range(0, len(ids), batch):
            self.conn.execute("DELETE FROM cjobs WHERE id = ANY(%s)", (ids[i : i + batch],))
        return len(ids)

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO catalog_meta (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (key, value),
        )

    def size_bytes(self) -> int:
        return int(self.conn.execute("SELECT pg_total_relation_size('cjobs')").fetchone()[0])
