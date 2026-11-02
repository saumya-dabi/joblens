"""PostgreSQL / Supabase implementation of the `Remote` protocol (joblens.supa.remote).

Connects via psycopg 3 with a connect timeout (10 s) and statement timeout (15 s) by default (the sign-in path passes
shorter ones, audit SA-7), prepare_threshold=None (required for Supabase PgBouncer transaction pooling), and zero
secret values logged on error.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
from psycopg import sql

from joblens.supa.remote import TABLE_KEYS, RemoteError

_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _validate_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


class PgRemote:
    """PostgreSQL / Supabase remote store."""

    def __init__(
        self,
        dsn: str,
        schema: str = "joblens",
        *,
        connect_timeout: int = 10,
        statement_timeout_s: int = 15,
    ) -> None:
        self.schema = _validate_ident(schema)
        self._dsn = dsn
        self.connect_timeout = int(connect_timeout)  # seconds; psycopg's own default is 130
        self.statement_timeout_s = int(statement_timeout_s)
        self._conn: psycopg.Connection | None = None
        self._in_transaction = False

    def _get_conn(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            try:
                self._conn = psycopg.connect(
                    self._dsn,
                    prepare_threshold=None,
                    autocommit=False,
                    connect_timeout=self.connect_timeout,
                )
                with self._conn.cursor() as cur:
                    cur.execute(f"SET statement_timeout = {self.statement_timeout_s * 1000};")
                self._conn.commit()
            except Exception as e:
                raise RemoteError(f"connect failed: {type(e).__name__}") from None
        return self._conn

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
            self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[PgRemote]:
        conn = self._get_conn()
        if self._in_transaction:
            yield self
            return
        self._in_transaction = True
        try:
            with conn.transaction():
                yield self
        except psycopg.Error as e:
            raise RemoteError(f"transaction failed: {type(e).__name__}") from None
        finally:
            self._in_transaction = False

    def _upsert_query(self, table: str, all_cols: list[str]) -> sql.Composed:
        key_cols = list(TABLE_KEYS[table])
        non_key_cols = [c for c in all_cols if c not in key_cols]
        table_ident = sql.Identifier(self.schema, table)
        col_idents = sql.SQL(", ").join(sql.Identifier(c) for c in all_cols)
        placeholders = sql.SQL(", ").join([sql.Placeholder()] * len(all_cols))
        key_idents = sql.SQL(", ").join(sql.Identifier(c) for c in key_cols)
        if non_key_cols:
            set_clauses = sql.SQL(", ").join(
                sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c)) for c in non_key_cols
            )
            return sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO UPDATE SET {};").format(
                table_ident, col_idents, placeholders, key_idents, set_clauses
            )
        return sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO NOTHING;").format(
            table_ident, col_idents, placeholders, key_idents
        )

    @staticmethod
    def _check_row(table: str, row: dict) -> None:
        cols = TABLE_KEYS.get(table)
        if cols is None:
            raise ValueError(f"unknown remote table: {table}")
        missing = [c for c in cols if row.get(c) is None]
        if missing:
            raise ValueError(f"{table}: missing key column(s) {', '.join(missing)}")

    def upsert(self, table: str, row: dict) -> None:
        self._check_row(table, row)
        all_cols = list(row.keys())
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(self._upsert_query(table, all_cols), [row[c] for c in all_cols])
            if not self._in_transaction:
                conn.commit()
        except psycopg.Error as e:
            if not self._in_transaction:
                conn.rollback()
            raise RemoteError(f"{table} upsert: {type(e).__name__}") from None

    def upsert_many(self, table: str, rows: list[dict]) -> None:
        """Upsert `rows` with one executemany per column set (audit SA-21; psycopg pipelines it: ~1 round trip)."""
        if not rows:
            return
        groups: dict[tuple[str, ...], list[dict]] = {}
        for row in rows:
            self._check_row(table, row)
            groups.setdefault(tuple(row.keys()), []).append(row)
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                for cols, group in groups.items():
                    cur.executemany(
                        self._upsert_query(table, list(cols)), [[r[c] for c in cols] for r in group]
                    )
            if not self._in_transaction:
                conn.commit()
        except psycopg.Error as e:
            if not self._in_transaction:
                conn.rollback()
            raise RemoteError(f"{table} upsert: {type(e).__name__}") from None

    def delete(self, table: str, key: dict) -> None:
        cols = TABLE_KEYS.get(table)
        if cols is None:
            raise ValueError(f"unknown remote table: {table}")
        missing = [c for c in cols if key.get(c) is None]
        if missing:
            raise ValueError(f"{table}: missing key column(s) {', '.join(missing)}")

        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                where_clauses = [sql.SQL("{} = %s").format(sql.Identifier(c)) for c in cols]
                query = sql.SQL("DELETE FROM {} WHERE {};").format(
                    sql.Identifier(self.schema, table),
                    sql.SQL(" AND ").join(where_clauses),
                )
                values = [key[c] for c in cols]
                cur.execute(query, values)
            if not self._in_transaction:
                conn.commit()
        except psycopg.Error as e:
            if not self._in_transaction:
                conn.rollback()
            raise RemoteError(f"{table} delete: {type(e).__name__}") from None

    def delete_user(self, user_uid: str) -> None:
        self.delete("users", {"uid": user_uid})

    def all_user_uids(self) -> list[str]:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                query = sql.SQL("SELECT uid FROM {} ORDER BY uid;").format(
                    sql.Identifier(self.schema, "users")
                )
                cur.execute(query)
                return [row[0] for row in cur.fetchall()]
        except psycopg.Error as e:
            raise RemoteError(f"all_user_uids: {type(e).__name__}") from None

    def heartbeat(self) -> None:
        self.upsert("heartbeat", {"id": 1, "at": datetime.now(UTC)})

    def _fetch_all(self, what: str, query: sql.Composable, params: tuple = ()) -> list[tuple]:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(query, params)
                rows = cur.fetchall()
            if not self._in_transaction:
                conn.commit()  # end the read transaction (autocommit is off)
            return rows
        except psycopg.Error as e:
            if not self._in_transaction:
                conn.rollback()
            raise RemoteError(f"{what}: {type(e).__name__}") from None

    def user_uids_by_email(self, email: str) -> list[str]:
        """Uids of the remote users whose plaintext email matches (case-insensitive); `restore --email` (SA-19)."""
        query = sql.SQL("SELECT uid FROM {} WHERE lower(email) = lower(%s) ORDER BY uid;").format(
            sql.Identifier(self.schema, "users")
        )
        return [r[0] for r in self._fetch_all("user_uids_by_email", query, (email.strip(),))]

    def get_key_canary(self) -> str | None:
        """The sealed key canary (schema migration 0003), or None when it was never written."""
        query = sql.SQL("SELECT enc FROM {} WHERE id = 1;").format(sql.Identifier(self.schema, "key_canary"))
        rows = self._fetch_all("key_canary", query)
        return str(rows[0][0]) if rows else None

    def put_key_canary(self, token: str) -> None:
        """Write the canary once: INSERT ... ON CONFLICT DO NOTHING, never an update (joblens_sync has no UPDATE)."""
        conn = self._get_conn()
        query = sql.SQL("INSERT INTO {} (id, enc) VALUES (1, %s) ON CONFLICT (id) DO NOTHING;").format(
            sql.Identifier(self.schema, "key_canary")
        )
        try:
            with conn.cursor() as cur:
                cur.execute(query, (token,))
            if not self._in_transaction:
                conn.commit()
        except psycopg.Error as e:
            if not self._in_transaction:
                conn.rollback()
            raise RemoteError(f"key_canary: {type(e).__name__}") from None

    def sample_sealed(self, table: str, n: int) -> list[str]:
        """Up to `n` random non-null `enc` tokens of a sealed table (`supa migrate`, before writing an absent canary)."""
        from joblens.supa.canary import SEALED_TABLES

        if table not in SEALED_TABLES:
            raise ValueError(f"not a sealed table: {table}")
        query = sql.SQL("SELECT enc FROM {} WHERE enc IS NOT NULL ORDER BY random() LIMIT %s;").format(
            sql.Identifier(self.schema, table)
        )
        return [str(r[0]) for r in self._fetch_all(f"{table} sample", query, (n,))]

    def user_bundle(self, user_uid: str) -> dict | None:
        """Fetch everything for one user in ONE round trip (JSON aggregation)."""
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                query = sql.SQL(
                    """
                    SELECT json_build_object(
                        'user', row_to_json(u.*),
                        'identities', coalesce((SELECT json_agg(i.*) FROM {identities} i WHERE i.user_uid = u.uid), '[]'::json),
                        'identity_unlinks', coalesce((SELECT json_agg(iu.*) FROM {identity_unlinks} iu WHERE iu.user_uid = u.uid), '[]'::json),
                        'profiles', coalesce((SELECT json_agg(p.*) FROM {profiles} p WHERE p.user_uid = u.uid), '[]'::json),
                        'saved_jobs', coalesce((SELECT json_agg(s.*) FROM {saved_jobs} s WHERE s.user_uid = u.uid), '[]'::json),
                        'user_jobs', coalesce((SELECT json_agg(uj.*) FROM {user_jobs} uj WHERE uj.user_uid = u.uid), '[]'::json),
                        'fit_reports', coalesce((SELECT json_agg(fr.*) FROM {fit_reports} fr WHERE fr.user_uid = u.uid), '[]'::json)
                    )
                    FROM {users} u
                    WHERE u.uid = %s;
                    """
                ).format(
                    users=sql.Identifier(self.schema, "users"),
                    identities=sql.Identifier(self.schema, "identities"),
                    identity_unlinks=sql.Identifier(self.schema, "identity_unlinks"),
                    profiles=sql.Identifier(self.schema, "profiles"),
                    saved_jobs=sql.Identifier(self.schema, "saved_jobs"),
                    user_jobs=sql.Identifier(self.schema, "user_jobs"),
                    fit_reports=sql.Identifier(self.schema, "fit_reports"),
                )
                cur.execute(query, (user_uid,))
                row = cur.fetchone()
                if not row or not row[0]:
                    return None
                return row[0]
        except psycopg.Error as e:
            raise RemoteError(f"user_bundle: {type(e).__name__}") from None

    def user_bundle_by_identity(self, provider: str, subject: str) -> dict | None:
        """Fetch everything for one user by external identity in ONE round trip."""
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                query = sql.SQL(
                    """
                    SELECT json_build_object(
                        'user', row_to_json(u.*),
                        'identities', coalesce((SELECT json_agg(i.*) FROM {identities} i WHERE i.user_uid = u.uid), '[]'::json),
                        'identity_unlinks', coalesce((SELECT json_agg(iu.*) FROM {identity_unlinks} iu WHERE iu.user_uid = u.uid), '[]'::json),
                        'profiles', coalesce((SELECT json_agg(p.*) FROM {profiles} p WHERE p.user_uid = u.uid), '[]'::json),
                        'saved_jobs', coalesce((SELECT json_agg(s.*) FROM {saved_jobs} s WHERE s.user_uid = u.uid), '[]'::json),
                        'user_jobs', coalesce((SELECT json_agg(uj.*) FROM {user_jobs} uj WHERE uj.user_uid = u.uid), '[]'::json),
                        'fit_reports', coalesce((SELECT json_agg(fr.*) FROM {fit_reports} fr WHERE fr.user_uid = u.uid), '[]'::json)
                    )
                    FROM {identities} idn
                    JOIN {users} u ON u.uid = idn.user_uid
                    WHERE idn.provider = %s AND idn.subject = %s;
                    """
                ).format(
                    users=sql.Identifier(self.schema, "users"),
                    identities=sql.Identifier(self.schema, "identities"),
                    identity_unlinks=sql.Identifier(self.schema, "identity_unlinks"),
                    profiles=sql.Identifier(self.schema, "profiles"),
                    saved_jobs=sql.Identifier(self.schema, "saved_jobs"),
                    user_jobs=sql.Identifier(self.schema, "user_jobs"),
                    fit_reports=sql.Identifier(self.schema, "fit_reports"),
                )
                cur.execute(query, (provider, subject))
                row = cur.fetchone()
                if not row or not row[0]:
                    return None
                return row[0]
        except psycopg.Error as e:
            raise RemoteError(f"user_bundle_by_identity: {type(e).__name__}") from None
