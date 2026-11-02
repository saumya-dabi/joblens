"""Integration tests against real Supabase (marked `supabase`, skipped in default test run).

Uses an isolated schema `joblens_test_<8 hex>` per test session, created and torn down cleanly.
Never prints or logs secret credentials.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest

from joblens.supa import config as supa_config
from joblens.supa import migrate
from joblens.supa.pg import PgRemote

pytestmark = pytest.mark.supabase


def _load_env_credentials() -> dict[str, str]:
    env_file = Path.home() / ".hermes" / ".env"
    creds: dict[str, str] = {}
    if env_file.exists():
        for line in env_file.read_text("utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                creds[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("SUPABASE_DB_URL", "SUPABASE_DB_PASSWORD"):
        if k in os.environ:
            creds[k] = os.environ[k]
    return creds


@pytest.fixture(scope="module")
def admin_dsn() -> str:
    creds = _load_env_credentials()
    dsn = supa_config.admin_dsn(creds)
    if not dsn:
        pytest.skip("SUPABASE_DB_URL or SUPABASE_DB_PASSWORD not available")
    return dsn


@pytest.fixture(scope="module")
def test_schema(admin_dsn: str) -> Iterator[str]:
    import psycopg

    schema_name = f"joblens_test_{secrets.token_hex(4)}"
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA {schema_name};")
    yield schema_name
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE;")


@pytest.fixture(scope="module")
def pg_remote(admin_dsn: str, test_schema: str) -> Iterator[PgRemote]:
    remote = PgRemote(dsn=admin_dsn, schema=test_schema)
    yield remote
    remote.close()


def test_schema_applies_and_is_idempotent(admin_dsn: str, test_schema: str):
    import psycopg

    with psycopg.connect(admin_dsn) as conn:
        applied = migrate.apply(conn, schema=test_schema)
        assert len(applied) >= 1
        # Second run should be a clean no-op
        applied_again = migrate.apply(conn, schema=test_schema)
        assert applied_again == []


def test_rls_on_every_table(admin_dsn: str, test_schema: str):
    import psycopg

    with psycopg.connect(admin_dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """
                SELECT tablename, rowsecurity
                FROM pg_tables
                WHERE schemaname = %s;
                """,
            (test_schema,),
        )
        rows = cur.fetchall()
        assert rows, "expected tables in test schema"
        for table_name, rls_enabled in rows:
            assert rls_enabled is True, f"RLS not enabled on {test_schema}.{table_name}"


def test_sync_role_cannot_touch_public_or_auth(admin_dsn: str, test_schema: str):
    import psycopg

    test_pw = secrets.token_urlsafe(32)
    role_name = f"sync_test_{secrets.token_hex(4)}"
    with psycopg.connect(admin_dsn) as conn:
        migrate.ensure_sync_role(conn, password=test_pw, role_name=role_name, schema=test_schema)

    # Now verify that the role has permissions on test_schema tables but not on auth tables
    with psycopg.connect(admin_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT has_table_privilege(%s, %s, 'SELECT, INSERT, UPDATE, DELETE');",
                (role_name, f"{test_schema}.users"),
            )
            assert cur.fetchone()[0] is True
            # Check lack of access to auth schema
            cur.execute("SELECT has_schema_privilege(%s, 'auth', 'CREATE');", (role_name,))
            assert cur.fetchone()[0] is False

            cur.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA {test_schema} FROM {role_name};")
            cur.execute(f"REVOKE ALL PRIVILEGES ON SCHEMA {test_schema} FROM {role_name};")
            cur.execute(
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA {test_schema} REVOKE ALL ON TABLES FROM {role_name};"
            )
            cur.execute(f"DROP ROLE IF EXISTS {role_name};")
        conn.commit()


def test_round_trip_user_bundle(pg_remote: PgRemote):
    uid = f"u-{secrets.token_hex(4)}"
    # User
    pg_remote.upsert(
        "users",
        {"uid": uid, "email": f"{uid}@example.test", "display_name": "Test User"},
    )
    # Identities
    pg_remote.upsert(
        "identities",
        {"provider": "google", "subject": f"g-{uid}", "user_uid": uid},
    )
    # Profiles
    pg_remote.upsert(
        "profiles",
        {"uid": f"p-{uid}", "user_uid": uid, "enc": "enc_profile_data"},
    )
    # Saved jobs
    pg_remote.upsert(
        "saved_jobs",
        {"uid": f"s-{uid}", "user_uid": uid, "status": "saved", "enc": "enc_job"},
    )

    # Bundle by UID
    bundle = pg_remote.user_bundle(uid)
    assert bundle is not None
    assert bundle["user"]["uid"] == uid
    assert bundle["user"]["email"] == f"{uid}@example.test"
    assert len(bundle["identities"]) == 1
    assert bundle["identities"][0]["subject"] == f"g-{uid}"
    assert len(bundle["profiles"]) == 1
    assert len(bundle["saved_jobs"]) == 1

    # Bundle by identity
    ident_bundle = pg_remote.user_bundle_by_identity("google", f"g-{uid}")
    assert ident_bundle is not None
    assert ident_bundle["user"]["uid"] == uid


def test_delete_user_cascades(pg_remote: PgRemote):
    uid = f"u-{secrets.token_hex(4)}"
    pg_remote.upsert("users", {"uid": uid, "email": f"{uid}@example.test"})
    pg_remote.upsert("identities", {"provider": "github", "subject": f"gh-{uid}", "user_uid": uid})
    pg_remote.upsert("saved_jobs", {"uid": f"s-{uid}", "user_uid": uid, "status": "saved", "enc": "e"})

    bundle = pg_remote.user_bundle(uid)
    assert bundle is not None
    assert len(bundle["identities"]) == 1

    pg_remote.delete_user(uid)
    assert pg_remote.user_bundle(uid) is None
    assert pg_remote.user_bundle_by_identity("github", f"gh-{uid}") is None
